"""CSV and JSON serialisation of run results.

measurements.csv is long-format: one row per (condition, capture, metric),
each carrying its own limits, expanded uncertainty and verdicts, so a single
row is self-contained evidence. Provenance appears both as ``#``-prefixed
header comments (human reading the file) and in run_info.json (machines).
"""

from __future__ import annotations

import csv
import json
import logging
from pathlib import Path

from ..results import RunResult

_LOG = logging.getLogger("pdn_test.reporting.csv")

_MEASUREMENT_COLUMNS = [
    "rail",
    "line_v",
    "test",
    "step",
    "capture",
    "value",
    "unit",
    "spec_low",
    "spec_high",
    "guard_low",
    "guard_high",
    "expanded_uncertainty",
    "pass_guardbanded",
    "pass_raw_spec",
    "note",
]

_SUMMARY_COLUMNS = [
    "rail",
    "line_v",
    "step",
    "metric",
    "unit",
    "n",
    "mean",
    "std",
    "min",
    "max",
    "n_pass",
    "n_judged",
    "n_total",
    "verdict",
]


def _fmt(value: object) -> str:
    """Render a cell: empty for None, %.8g for floats, str otherwise."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.8g}"
    return str(value)


def _provenance_comments(result: RunResult) -> list[str]:
    prov = result.provenance
    lines = [
        f"# run_id: {prov.run_id}",
        f"# timestamp_utc: {prov.timestamp_utc}",
        f"# git_commit: {prov.git_commit}",
        f"# operator: {prov.operator}",
        f"# board_model: {prov.board_model}",
        f"# board_serial: {prov.board_serial}",
        f"# simulated: {prov.simulated}",
        f"# package_version: {prov.package_version}",
    ]
    lines += [f"# config_sha256[{name}]: {digest}" for name, digest in prov.config_hashes.items()]
    return lines


def write_measurements(path: Path, result: RunResult) -> None:
    """Write measurements.csv (long format, provenance in header comments)."""
    with path.open("w", newline="", encoding="utf-8") as handle:
        for line in _provenance_comments(result):
            handle.write(line + "\n")
        writer = csv.writer(handle)
        writer.writerow(_MEASUREMENT_COLUMNS)
        for row in result.rows:
            writer.writerow(
                [
                    row.rail,
                    _fmt(row.line_v),
                    row.test,
                    row.step,
                    _fmt(row.capture),
                    _fmt(row.value),
                    row.unit,
                    _fmt(row.spec_low),
                    _fmt(row.spec_high),
                    _fmt(row.guard_low),
                    _fmt(row.guard_high),
                    _fmt(row.expanded_uncertainty),
                    _fmt(row.passed),
                    _fmt(row.passed_raw),
                    row.note,
                ]
            )
    _LOG.info("wrote %d measurement rows to %s", len(result.rows), path)


def write_summary(path: Path, result: RunResult) -> None:
    """Write summary.csv: per-condition statistics across the repeats."""
    with path.open("w", newline="", encoding="utf-8") as handle:
        for line in _provenance_comments(result):
            handle.write(line + "\n")
        writer = csv.writer(handle)
        writer.writerow(_SUMMARY_COLUMNS)
        for s in result.summaries:
            writer.writerow(
                [
                    s.rail,
                    _fmt(s.line_v),
                    s.step,
                    s.metric,
                    s.unit,
                    s.stats.n,
                    _fmt(s.stats.mean),
                    _fmt(s.stats.std),
                    _fmt(s.stats.minimum),
                    _fmt(s.stats.maximum),
                    _fmt(s.n_pass),
                    _fmt(s.n_judged),
                    s.n_total,
                    s.verdict,
                ]
            )
    _LOG.info("wrote %d summary rows to %s", len(result.summaries), path)


def write_run_info(path: Path, result: RunResult) -> None:
    """Write run_info.json: provenance plus the run verdict, for machines."""
    passed, failed, info = result.counts()
    payload = {
        "provenance": result.provenance.as_dict(),
        "overall_pass": result.overall_pass,
        "rows_passed": passed,
        "rows_failed": failed,
        "rows_informational": info,
        "notes": result.notes,
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    _LOG.info("wrote %s", path)
