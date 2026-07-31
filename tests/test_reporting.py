"""Reporting layer: CSV schema, JSON provenance, HTML content, plot output."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import numpy as np
import pytest

from pdn_test.analysis.statistics import summarize
from pdn_test.analysis.uncertainty import UncertaintyModel, check_limits
from pdn_test.config import load_uncertainty
from pdn_test.provenance import Provenance
from pdn_test.reporting.csv_logger import write_measurements, write_run_info, write_summary
from pdn_test.reporting.html_report import render_report
from pdn_test.reporting.plots import plot_transient_condition
from pdn_test.results import (
    CaptureWaveforms,
    ConditionSummary,
    MeasurementRow,
    PlotRef,
    RunResult,
)


def _provenance() -> Provenance:
    return Provenance(
        run_id="20260731T120000Z",
        timestamp_utc="2026-07-31T12:00:00+00:00",
        git_commit="abc123",
        config_hashes={"rails.yaml": "deadbeef"},
        operator="test",
        board_model="golden",
        board_serial="SIM-001",
        simulated=True,
        package_version="0.1.0",
        python_version="3.14.0",
        hostname="bench-pc",
    )


@pytest.fixture()
def result(config_dir: Path) -> RunResult:
    model = UncertaintyModel(load_uncertainty(config_dir / "uncertainty.yaml"))
    unc = model.scope_voltage(reading_v=0.055, v_per_div=0.05)
    passing = check_limits(0.055, "V", unc, spec_high=0.16425)
    failing = check_limits(0.170, "V", unc, spec_high=0.16425)
    res = RunResult(provenance=_provenance())
    res.rows.append(MeasurementRow.from_check("3V3", 5.0, "undershoot", "10-90%", 0, passing))
    res.rows.append(MeasurementRow.from_check("3V3", 5.0, "undershoot", "10-90%", 1, failing))
    res.rows.append(MeasurementRow.info("3V3", 5.0, "di_dt", "10-90%", 0, 3.5e5, "A/s"))
    res.summaries.append(
        ConditionSummary(
            rail="3V3",
            line_v=5.0,
            step="10-90%",
            metric="undershoot",
            unit="V",
            stats=summarize([0.055, 0.170]),
            n_total=2,
            n_pass=1,
            n_judged=2,
            verdict="FAIL",
        )
    )
    # Ringing measurable on 4 of 10 captures, all 4 in tolerance: a PASS, but
    # it must never be presented as a clean 10-capture sweep.
    res.summaries.append(
        ConditionSummary(
            rail="3V3",
            line_v=5.0,
            step="10-90%",
            metric="ringing_freq",
            unit="Hz",
            stats=summarize([1.2e5] * 4 + [math.nan] * 6),
            n_total=10,
            n_pass=4,
            n_judged=4,
            verdict="PASS",
        )
    )
    res.notes.append("requested 3.0 A exceeds the 2.0 A rating of TPSM82822 (warning only)")
    res.uncertainty_examples.append(("scope undershoot @ 50 mV/div", unc))
    return res


class TestCsv:
    def test_measurements_csv_round_trip(self, result: RunResult, tmp_path: Path) -> None:
        path = tmp_path / "measurements.csv"
        write_measurements(path, result)
        text = path.read_text(encoding="utf-8")
        assert "# git_commit: abc123" in text
        assert "# config_sha256[rails.yaml]: deadbeef" in text
        body = [line for line in text.splitlines() if not line.startswith("#")]
        rows = list(csv.DictReader(body))
        assert len(rows) == 3
        assert rows[0]["pass_guardbanded"] == "true"
        assert rows[1]["pass_guardbanded"] == "false"
        assert rows[1]["pass_raw_spec"] == "false"
        assert rows[2]["pass_guardbanded"] == ""  # informational
        assert float(rows[0]["guard_high"]) < 0.16425  # guard band tightened inward
        assert float(rows[0]["expanded_uncertainty"]) > 0.0

    def test_summary_csv_carries_statistics(self, result: RunResult, tmp_path: Path) -> None:
        path = tmp_path / "summary.csv"
        write_summary(path, result)
        body = [line for line in path.read_text().splitlines() if not line.startswith("#")]
        rows = list(csv.DictReader(body))
        assert rows[0]["metric"] == "undershoot"
        assert rows[0]["n_pass"] == "1"
        assert rows[0]["verdict"] == "FAIL"
        assert float(rows[0]["mean"]) == pytest.approx((0.055 + 0.170) / 2)

    def test_summary_csv_separates_judged_from_total(
        self, result: RunResult, tmp_path: Path
    ) -> None:
        path = tmp_path / "summary.csv"
        write_summary(path, result)
        body = [line for line in path.read_text().splitlines() if not line.startswith("#")]
        ring = next(r for r in csv.DictReader(body) if r["metric"] == "ringing_freq")
        assert (ring["n_pass"], ring["n_judged"], ring["n_total"]) == ("4", "4", "10")
        assert ring["verdict"] == "PASS"

    def test_run_info_json(self, result: RunResult, tmp_path: Path) -> None:
        path = tmp_path / "run_info.json"
        write_run_info(path, result)
        payload = json.loads(path.read_text())
        assert payload["overall_pass"] is False
        assert payload["rows_failed"] == 1
        assert payload["provenance"]["simulated"] is True
        assert payload["notes"]


class TestHtml:
    def test_report_contains_the_load_bearing_content(self, result: RunResult) -> None:
        page = render_report(result)
        assert "SIMULATED RUN" in page
        assert "OVERALL FAIL" in page
        assert "abc123" in page  # git commit
        assert "guard" in page.lower()
        assert "expanded U" in page
        assert "exceeds the 2.0 A rating" in page

    def test_passing_run_reports_pass(self, result: RunResult) -> None:
        result.rows = [r for r in result.rows if r.passed is not False]
        page = render_report(result)
        assert "OVERALL PASS" in page

    def test_partially_measurable_metric_is_not_shown_as_a_clean_sweep(
        self, result: RunResult
    ) -> None:
        page = render_report(result)
        # The pass count is quoted against the captures actually judged...
        assert "4/4" in page
        # ...and the shortfall against n_total is stated, not hidden.
        assert "6 of 10 captures not measurable" in page
        assert "4/10" not in page


class TestPlots:
    def test_condition_plot_written(self, tmp_path: Path, result: RunResult) -> None:
        t = -100e-6 + np.arange(2000) * (500e-6 / 2000)
        rng = np.random.default_rng(1)

        def capture(passed: bool) -> CaptureWaveforms:
            dip = np.where((t >= 0) & (t < 40e-6), -0.08 if passed else -0.18, 0.0)
            return CaptureWaveforms(
                t=t,
                v_rail=3.285 + dip + rng.normal(0, 1e-3, len(t)),
                v_input=3.61 + dip * 1.5,
                i_load_a=np.where(t < 0, 0.2, 1.8),
                v_pgood=np.full_like(t, 3.3),
                rising=True,
                passed=passed,
            )

        path = plot_transient_condition(
            tmp_path / "cond.png",
            "3V3 5.00 V 10-90%",
            [capture(True), capture(True), capture(False)],
            deviation_guard_limit_v=0.154,
            sag_guard_limit_v=0.085,
        )
        assert path.exists() and path.stat().st_size > 10_000

    def test_plot_requires_rising_captures(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="rising"):
            plot_transient_condition(tmp_path / "x.png", "t", [], None, None)


class TestRunResult:
    def test_overall_pass_ignores_informational_rows(self) -> None:
        res = RunResult(provenance=_provenance())
        res.rows.append(MeasurementRow.info("3V3", 5.0, "di_dt", "", 0, math.nan, "A/s"))
        assert res.overall_pass

    def test_plotref_is_carried(self, tmp_path: Path) -> None:
        ref = PlotRef("3V3", 5.0, "10-90%", tmp_path / "p.png", "caption")
        assert ref.step == "10-90%"
