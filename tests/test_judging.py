"""Per-condition judging: verdicts and the notes that qualify them.

The judging layer turns per-capture analyses into rows, pass counts and a
verdict. A value that is arithmetically correct but easy to misread has to
carry its explanation with it, or a reader discounts the row — and then the
report.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from pdn_test.analysis.transient import analyse_input_sag, analyse_step
from pdn_test.config import TestConfig as PdnConfig
from pdn_test.config import load_config
from pdn_test.instruments import build_station
from pdn_test.provenance import Provenance
from pdn_test.reporting.html_report import render_report
from pdn_test.results import CaptureWaveforms, RunResult
from pdn_test.sequence.load_transient import _Event, _judge_condition
from pdn_test.sequence.runner import TestRunner as PdnRunner

FS = 10e6  # 10 MS/s, matching the 500 us / 5000-point captures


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


def _runner(config: PdnConfig) -> PdnRunner:
    station = build_station(config, simulate=True, board_name="golden", serial="T-1", seed=1)
    return PdnRunner(config, station, RunResult(provenance=_provenance()))


def _capture(nominal_v: float, deviation_v: float, rising: bool, band_pct: float) -> _Event:
    """One synthetic capture with a rectangular deviation of known depth."""
    t = -100e-6 + np.arange(int(round(500e-6 * FS))) / FS
    stepped = (t >= 0.0) & (t < 50e-6)
    sign = -1.0 if rising else 1.0

    v_rail = np.full_like(t, nominal_v)
    v_rail[stepped] += sign * deviation_v
    v_input = np.full_like(t, 3.610)
    v_input[stepped] += sign * 0.020  # well inside the 85 mV dropout headroom
    i_load = np.where(t < 0.0, 0.2, 2.0) if rising else np.where(t < 0.0, 2.0, 0.2)

    return _Event(
        waveforms=CaptureWaveforms(
            t=t,
            v_rail=v_rail,
            v_input=v_input,
            i_load_a=i_load,
            v_pgood=np.full_like(t, 3.3),
            rising=rising,
            passed=True,
        ),
        step=analyse_step(t, v_rail, nominal_v, rising=rising, band_pct=band_pct),
        sag=analyse_input_sag(t, v_input, rising=rising),
        di_dt_a_per_s=3.5e5,
        pgood_ok=True,
    )


class TestZeroRecoveryIsExplained:
    """A deviation that never reaches the band edge recovers in zero seconds.

    That is a genuine PASS — the rail never left regulation — but a bare
    0.00000e+00 next to "10/10 PASS" reads like a default value or a
    measurement that failed to run, so the row has to say why it is zero.
    """

    @pytest.fixture()
    def judged(self, config_dir: Path) -> PdnRunner:
        config = load_config(config_dir)
        rail = config.rails.rails["3V3"]
        band_pct = config.rails.recovery.band_pct
        # 20 mV against a +/-1% band on 3.285 V = 32.85 mV: inside it.
        assert 0.020 < band_pct / 100.0 * rail.nominal_v
        runner = _runner(config)
        _judge_condition(
            runner,
            rail,
            5.0,
            "50-100%",
            0.2,
            2.0,
            [_capture(rail.nominal_v, 0.020, True, band_pct) for _ in range(10)],
            [_capture(rail.nominal_v, 0.020, False, band_pct) for _ in range(10)],
        )
        return runner

    def test_recovery_is_zero_and_passes(self, judged: PdnRunner) -> None:
        rows = [r for r in judged.result.rows if r.test.startswith("recovery")]
        assert len(rows) == 20
        assert all(r.value == 0.0 for r in rows)
        assert all(r.passed is True for r in rows)

    def test_every_zero_capture_says_why(self, judged: PdnRunner) -> None:
        rows = [r for r in judged.result.rows if r.test.startswith("recovery")]
        assert all("zero by definition" in r.note for r in rows)
        assert all("1% band" in r.note for r in rows)

    def test_summary_row_passes_and_carries_the_note(self, judged: PdnRunner) -> None:
        summaries = [s for s in judged.result.summaries if s.metric.startswith("recovery")]
        assert {s.metric for s in summaries} == {"recovery_rise", "recovery_fall"}
        for s in summaries:
            assert s.verdict == "PASS"
            assert (s.n_pass, s.n_judged) == (10, 10)
            assert s.stats.maximum == 0.0
            assert s.note  # a bare 0 s PASS is never reported unqualified

    def test_the_note_reaches_the_report(self, judged: PdnRunner) -> None:
        page = render_report(judged.result)
        assert "recovery is zero by definition" in page

    def test_a_real_recovery_is_not_annotated(self, config_dir: Path) -> None:
        """The note is evidence about this capture, not boilerplate."""
        config = load_config(config_dir)
        rail = config.rails.rails["3V3"]
        band_pct = config.rails.recovery.band_pct
        runner = _runner(config)
        # 100 mV: comfortably outside the 32.85 mV band, so recovery is real.
        _judge_condition(
            runner,
            rail,
            5.0,
            "10-90%",
            0.2,
            2.0,
            [_capture(rail.nominal_v, 0.100, True, band_pct) for _ in range(10)],
            [_capture(rail.nominal_v, 0.100, False, band_pct) for _ in range(10)],
        )
        rows = [r for r in runner.result.rows if r.test.startswith("recovery")]
        assert all(r.value == pytest.approx(50e-6, abs=5e-6) for r in rows)
        assert all(r.note == "" for r in rows)
        summaries = [s for s in runner.result.summaries if s.metric.startswith("recovery")]
        assert all(s.note == "" for s in summaries)
