"""Safety interlocks: budget maths, refusals, warnings, safe shutdown.

The end-to-end cases run the real sequence against the simulated bench with
a trimmed test plan (one line level, fewer repeats) so they stay fast.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

# Aliased so pytest does not try to collect the Test*-named classes.
from pdn_test.config import TestConfig as PdnConfig
from pdn_test.config import load_config
from pdn_test.exceptions import AcquisitionError, SafetyLimitExceeded
from pdn_test.instruments import build_station
from pdn_test.instruments.scope_dsox6004a import ScopeDsox6004a
from pdn_test.provenance import Provenance
from pdn_test.results import RunResult
from pdn_test.sequence.runner import SafetyBudget
from pdn_test.sequence.runner import TestRunner as PdnRunner

STATICS = {"3V6": 0.0, "1V8": 0.30, "3V3": 0.40, "2V5": 0.15}


def _provenance() -> Provenance:
    return Provenance(
        run_id="test",
        timestamp_utc="2026-07-31T00:00:00+00:00",
        git_commit="test",
        config_hashes={},
        operator="pytest",
        board_model="golden",
        board_serial="T-1",
        simulated=True,
        package_version="0.1.0",
        python_version="3.14",
        hostname="ci",
    )


def _trimmed_config(config_dir: Path, tmp_path: Path, mutate=None) -> PdnConfig:
    """Shipped config with one line level and few repeats, optionally mutated."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    rails = yaml.safe_load((config_dir / "rails.yaml").read_text(encoding="utf-8"))
    rails["supply"]["line_levels_v"] = [5.0]
    rails["acquisition"]["n_captures"] = 2
    for rail in rails["rails"].values():
        rail["dc_check"]["n_readings"] = 2
        rail["ripple"]["n_readings"] = 2
        rail["transient"]["steps"] = [[0.10, 0.90]]
    if mutate is not None:
        mutate(rails)
    (tmp_path / "rails.yaml").write_text(yaml.safe_dump(rails), encoding="utf-8")
    for name in ("instruments.yaml", "uncertainty.yaml"):
        (tmp_path / name).write_text((config_dir / name).read_text(encoding="utf-8"))
    return load_config(tmp_path)


def _make_runner(config: PdnConfig, output_dir: Path | None = None) -> PdnRunner:
    station = build_station(config, simulate=True, board_name="golden", serial="T-1", seed=1234)
    return PdnRunner(config, station, RunResult(provenance=_provenance()), output_dir=output_dir)


class TestSafetyBudget:
    def test_reflected_current_matches_hand_calculation(self, config_dir: Path) -> None:
        budget = SafetyBudget(load_config(config_dir))
        # 0.15 + 0.556*0.30 + 1.014*0.40 = 0.7224 A
        assert budget.reflected_current({"2V5": 0.15, "1V8": 0.30, "3V3": 0.40}) == pytest.approx(
            0.7224, abs=1e-4
        )

    def test_annexure_maxima_are_refused(self, config_dir: Path) -> None:
        budget = SafetyBudget(load_config(config_dir))
        # The annexure's simultaneous maxima: 1.5 + 0.556*3 + 1.014*3 = 6.21 A.
        with pytest.raises(SafetyLimitExceeded, match="6.21"):
            budget.check("3V6", 1.5, {"1V8": 3.0, "3V3": 3.0, "2V5": 0.0})

    def test_refusal_message_names_the_contributions(self, config_dir: Path) -> None:
        budget = SafetyBudget(load_config(config_dir))
        with pytest.raises(SafetyLimitExceeded, match=r"1\.014"):
            budget.check("3V3", 3.0, STATICS)

    def test_step_inside_budget_passes_and_reports_total(self, config_dir: Path) -> None:
        budget = SafetyBudget(load_config(config_dir))
        total = budget.check("3V3", 2.0, STATICS)
        # 0.15 + 0.556*0.30 + 1.014*2.0 = 2.345 A <= 2.5 A
        assert total == pytest.approx(2.345, abs=1e-3)


class TestEndToEndSimulatedRun:
    def test_golden_run_passes_and_shuts_down_in_order(
        self, config_dir: Path, tmp_path: Path
    ) -> None:
        config = _trimmed_config(config_dir, tmp_path / "cfg")
        runner = _make_runner(config, output_dir=tmp_path / "out")
        result = runner.run()

        assert result.overall_pass, [r for r in result.rows if r.passed is False]
        assert any(r.test == "dc_voltage" for r in result.rows)
        assert any(r.test == "ripple_full_bw" for r in result.rows)
        assert any(r.test == "ripple_20mhz" for r in result.rows)
        assert any(r.test == "undershoot" for r in result.rows)
        assert any(r.test == "input_sag" for r in result.rows)
        assert any(r.test == "di_dt_achieved" for r in result.rows)
        # 1V8 is stepped to 2.7 A on a 2.0 A device: warned, not clamped.
        assert any("exceeds the 2.00 A rating" in n for n in result.notes)
        assert (tmp_path / "out" / "waveforms").exists()
        assert (tmp_path / "out" / "plots").exists()

        # Safety ordering: the final load-off precedes the source-off.
        events = runner.station.bench.event_log
        last_input_off = max(i for i, e in enumerate(events) if e == "eload:input:off")
        master_off = max(i for i, e in enumerate(events) if e == "psu:master_output:off")
        assert last_input_off < master_off
        assert runner.station.bench.eload_input is False
        assert runner.station.bench.psu_master_output is False

    def test_achieved_di_dt_is_cable_limited_not_programmed(
        self, config_dir: Path, tmp_path: Path
    ) -> None:
        config = _trimmed_config(config_dir, tmp_path)
        runner = _make_runner(config)
        result = runner.run()
        di_dt_rows = [r for r in result.rows if r.test == "di_dt_achieved"]
        assert di_dt_rows
        # Programmed slew is MAX (2.5 A/us); the harness limits it to ~0.35.
        assert all(0.1 < r.value < 0.6 for r in di_dt_rows)

    def test_over_budget_step_is_refused_but_run_continues(
        self, config_dir: Path, tmp_path: Path
    ) -> None:
        def mutate(rails: dict) -> None:
            # The annexure's literal 3.0 A on +3V3: 0.32 + 1.014*2.7 = 3.05 A
            # reflected on the 10->90% step - over the 2.5 A budget.
            rails["rails"]["3V3"]["transient"]["max_step_a"] = 3.0

        config = _trimmed_config(config_dir, tmp_path, mutate)
        runner = _make_runner(config)
        result = runner.run()

        assert any(n.startswith("REFUSED") and "3V3" in n for n in result.notes)
        assert not any(r.test == "undershoot" and r.rail == "3V3" for r in result.rows)
        # Every other rail still ran to completion.
        assert any(r.test == "undershoot" and r.rail == "1V8" for r in result.rows)
        # The refused stimulus never reached the load: no transient-on event
        # between the 3V3 connect and the next rail connect.
        events = runner.station.bench.event_log
        i_3v3 = events.index("operator:connect:3V3")
        i_next = events.index("operator:connect:2V5")
        assert "eload:transient:on" not in events[i_3v3:i_next]

    def test_crash_mid_sequence_still_reaches_safe_state(
        self, config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = _trimmed_config(config_dir, tmp_path)
        runner = _make_runner(config)

        original = ScopeDsox6004a.digitize
        calls = {"n": 0}

        def flaky(self: ScopeDsox6004a, *channels: int) -> None:
            calls["n"] += 1
            if calls["n"] >= 6:
                raise AcquisitionError("injected: scope stopped responding")
            original(self, *channels)

        monkeypatch.setattr(ScopeDsox6004a, "digitize", flaky)
        with pytest.raises(AcquisitionError, match="injected"):
            runner.run()

        bench = runner.station.bench
        assert bench.eload_input is False
        assert bench.psu_master_output is False
        events = bench.event_log
        last_input_off = max(i for i, e in enumerate(events) if e == "eload:input:off")
        master_off = max(i for i, e in enumerate(events) if e == "psu:master_output:off")
        assert last_input_off < master_off


class TestRatingWarning:
    def test_warning_is_logged_and_recorded_once(
        self, config_dir: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        config = load_config(config_dir)
        runner = _make_runner(config)
        rail = config.rails.rails["1V8"]
        with caplog.at_level("WARNING"):
            runner.check_device_rating(rail, 3.0)
            runner.check_device_rating(rail, 3.0)  # deduplicated
        assert sum("exceeds the 2.00 A rating" in r.message for r in caplog.records) == 1
        assert len([n for n in runner.result.notes if "NOT clamping" in n]) == 1

    def test_no_warning_at_or_below_rating(self, config_dir: Path) -> None:
        config = load_config(config_dir)
        runner = _make_runner(config)
        runner.check_device_rating(config.rails.rails["1V8"], 2.0)
        assert not runner.result.notes
