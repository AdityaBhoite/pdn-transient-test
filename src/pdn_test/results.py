"""Result containers shared by the sequence and the reporting layer."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .analysis.statistics import SummaryStats
from .analysis.uncertainty import LimitCheck, UncertaintyResult
from .provenance import Provenance


@dataclass(frozen=True)
class MeasurementRow:
    """One row of measurements.csv.

    Every judged row carries the full decision context: the raw spec limits,
    the guard-banded limits actually used, the expanded uncertainty that
    separates them, and both verdicts. Informational rows (no limit defined)
    carry ``passed=None``.
    """

    rail: str
    line_v: float
    test: str
    step: str
    capture: int | None
    value: float
    unit: str
    spec_low: float | None = None
    spec_high: float | None = None
    guard_low: float | None = None
    guard_high: float | None = None
    expanded_uncertainty: float | None = None
    passed: bool | None = None
    passed_raw: bool | None = None
    note: str = ""

    @classmethod
    def from_check(
        cls,
        rail: str,
        line_v: float,
        test: str,
        step: str,
        capture: int | None,
        check: LimitCheck,
        note: str = "",
    ) -> MeasurementRow:
        """Build a judged row from a guard-banded limit check."""
        return cls(
            rail=rail,
            line_v=line_v,
            test=test,
            step=step,
            capture=capture,
            value=check.value,
            unit=check.unit,
            spec_low=check.spec_low,
            spec_high=check.spec_high,
            guard_low=check.guard_low,
            guard_high=check.guard_high,
            expanded_uncertainty=check.expanded_uncertainty,
            passed=check.passed,
            passed_raw=check.passed_raw,
            note=note,
        )

    @classmethod
    def info(
        cls,
        rail: str,
        line_v: float,
        test: str,
        step: str,
        capture: int | None,
        value: float,
        unit: str,
        note: str = "",
    ) -> MeasurementRow:
        """Build an informational (unjudged) row."""
        return cls(
            rail=rail,
            line_v=line_v,
            test=test,
            step=step,
            capture=capture,
            value=value,
            unit=unit,
            note=note,
        )


@dataclass(frozen=True)
class ConditionSummary:
    """One metric summarised across the repeats of one condition.

    ``n_judged`` is deliberately distinct from ``n_total``: a metric can be
    unmeasurable on some captures (ringing on an overdamped or
    dropout-limited response, for instance) and those captures are recorded
    as informational rather than silently counted as passes. The verdict
    compares ``n_pass`` against ``n_judged``; the gap to ``n_total`` is
    reported separately so a PASS on a partially-measurable metric is never
    mistaken for a clean sweep.

    ``note`` qualifies the whole row for a reader: a value that is correct
    but would otherwise be misread (a recovery time of exactly zero, say)
    says here why it is what it is. It never changes the verdict.
    """

    rail: str
    line_v: float
    step: str
    metric: str
    unit: str
    stats: SummaryStats
    n_total: int
    n_pass: int | None  # None for informational metrics
    verdict: str  # "PASS" | "FAIL" | "INFO"
    n_judged: int | None = None  # None for informational metrics
    note: str = ""

    @property
    def unmeasurable(self) -> int:
        """Captures on which this metric could not be measured at all."""
        if self.n_judged is None:
            return 0
        return self.n_total - self.n_judged


@dataclass(frozen=True)
class CaptureWaveforms:
    """Waveforms of one capture, kept for plotting and the .npz archive.

    ``passed`` covers the rail-side metrics (deviation, recovery, ringing,
    PGood); ``input_passed`` covers the input-node sag criterion. They are
    kept separate so the condition figure can colour each panel by its own
    verdict — on a board like SN017 the rail failure is intermittent while
    the input sag fails every capture, and that contrast is the diagnosis.
    """

    t: np.ndarray
    v_rail: np.ndarray
    v_input: np.ndarray
    i_load_a: np.ndarray
    v_pgood: np.ndarray
    rising: bool
    passed: bool
    input_passed: bool = True


@dataclass(frozen=True)
class PlotRef:
    """A generated figure and where it belongs in the report."""

    rail: str
    line_v: float
    step: str
    path: Path
    caption: str


@dataclass
class RunResult:
    """Everything one run produced, in memory, before it is written out."""

    provenance: Provenance
    rows: list[MeasurementRow] = field(default_factory=list)
    summaries: list[ConditionSummary] = field(default_factory=list)
    plots: list[PlotRef] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    uncertainty_examples: list[tuple[str, UncertaintyResult]] = field(default_factory=list)

    @property
    def overall_pass(self) -> bool:
        """True when no judged row failed its guard-banded limits."""
        return not any(row.passed is False for row in self.rows)

    def counts(self) -> tuple[int, int, int]:
        """(passed, failed, informational) row counts."""
        passed = sum(1 for r in self.rows if r.passed is True)
        failed = sum(1 for r in self.rows if r.passed is False)
        info = sum(1 for r in self.rows if r.passed is None)
        return passed, failed, info
