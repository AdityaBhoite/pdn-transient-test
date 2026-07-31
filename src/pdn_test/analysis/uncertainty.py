"""Measurement uncertainty budgets and guard-banded limits.

Method (GUM-style, deliberately simple):

* Each instrument accuracy spec ``+/-a`` is treated as a rectangular
  distribution, so its standard uncertainty is ``a / sqrt(3)`` (GUM 4.3.7 —
  the standard assumption when the manufacturer gives no coverage
  information).
* Quantisation contributes ``LSB / sqrt(12)``.
* Repeatability enters as a Type A component: the sample standard deviation
  of the repeats, computed at run time and passed in by the sequence.
* Components combine in quadrature into the combined standard uncertainty
  ``u_c``; the expanded uncertainty is ``U = k * u_c`` with k from
  uncertainty.yaml (k = 2 for ~95% coverage assuming a roughly normal
  combined distribution).

Guard-banding: a measured value passes an upper spec limit only if it is
below ``limit - U`` (and mirrored for lower limits). This makes a PASS
defensible — the probability that the true value violates the spec despite a
passing measurement is controlled — at the cost of a wider marginal band
that fails values a naive comparison would pass.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..config import UncertaintyConfig

_SQRT3 = math.sqrt(3.0)
_SQRT12 = math.sqrt(12.0)


@dataclass(frozen=True)
class UncertaintyComponent:
    """One budget line: a standard uncertainty with its pedigree."""

    name: str
    u: float
    distribution: str
    note: str = ""


@dataclass(frozen=True)
class UncertaintyResult:
    """Combined and expanded uncertainty of one measurement."""

    components: tuple[UncertaintyComponent, ...]
    k: float

    @property
    def u_c(self) -> float:
        """Combined standard uncertainty (root sum of squares)."""
        return math.sqrt(sum(c.u**2 for c in self.components))

    @property
    def expanded(self) -> float:
        """Expanded uncertainty U = k * u_c."""
        return self.k * self.u_c


@dataclass(frozen=True)
class LimitCheck:
    """A measured value judged against guard-banded spec limits.

    ``passed`` uses the guard-banded limits; ``passed_raw`` is the naive
    comparison against the spec alone, carried so reports can show exactly
    where guard-banding changed a verdict.
    """

    value: float
    unit: str
    spec_low: float | None
    spec_high: float | None
    expanded_uncertainty: float
    guard_low: float | None = field(init=False, default=None)
    guard_high: float | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "guard_low",
            None if self.spec_low is None else self.spec_low + self.expanded_uncertainty,
        )
        object.__setattr__(
            self,
            "guard_high",
            None if self.spec_high is None else self.spec_high - self.expanded_uncertainty,
        )

    @property
    def passed(self) -> bool:
        """Verdict against the guard-banded limits."""
        ok = True
        if self.guard_low is not None:
            ok = ok and self.value >= self.guard_low
        if self.guard_high is not None:
            ok = ok and self.value <= self.guard_high
        return ok

    @property
    def passed_raw(self) -> bool:
        """Verdict against the raw spec limits (informational)."""
        ok = True
        if self.spec_low is not None:
            ok = ok and self.value >= self.spec_low
        if self.spec_high is not None:
            ok = ok and self.value <= self.spec_high
        return ok


class UncertaintyModel:
    """Builds per-measurement uncertainty results from the YAML budget."""

    def __init__(self, config: UncertaintyConfig) -> None:
        """Bind to a parsed uncertainty.yaml."""
        self._cfg = config
        self.k = config.coverage_factor_k

    def dmm_dc_voltage(
        self, reading_v: float, type_a_std: float | None = None
    ) -> UncertaintyResult:
        """Budget for a DMM DC voltage reading.

        Args:
            reading_v: The measured value (the ppm-of-reading term scales
                with it).
            type_a_std: Sample standard deviation of the repeats, if any.
        """
        cfg = self._cfg.dmm_dc_voltage
        a = abs(reading_v) * cfg.ppm_of_reading * 1e-6 + cfg.range_v * cfg.ppm_of_range * 1e-6
        components = [
            UncertaintyComponent(
                "dmm_accuracy",
                a / _SQRT3,
                "rectangular",
                f"{cfg.ppm_of_reading:g} ppm rdg + {cfg.ppm_of_range:g} ppm of "
                f"{cfg.range_v:g} V range",
            )
        ]
        if type_a_std is not None:
            components.append(
                UncertaintyComponent(
                    "repeatability", type_a_std, "normal", "Type A, std of repeats"
                )
            )
        return UncertaintyResult(tuple(components), self.k)

    def scope_voltage(
        self, reading_v: float, v_per_div: float, type_a_std: float | None = None
    ) -> UncertaintyResult:
        """Budget for a scope-derived voltage (deviation, sag, ripple).

        Args:
            reading_v: Measured value (probe tolerance scales with it).
            v_per_div: Vertical scale in use — gain error and quantisation
                both scale with full scale (8 divisions).
            type_a_std: Sample standard deviation of the repeats, if any.
        """
        cfg = self._cfg.scope_voltage
        full_scale = 8.0 * v_per_div
        gain_a = cfg.gain_pct_of_full_scale / 100.0 * full_scale
        lsb = full_scale / (2**cfg.adc_bits)
        probe_a = cfg.probe_pct_of_reading / 100.0 * abs(reading_v)
        components = [
            UncertaintyComponent(
                "vertical_gain",
                gain_a / _SQRT3,
                "rectangular",
                f"{cfg.gain_pct_of_full_scale:g}% of {full_scale * 1e3:g} mV full scale",
            ),
            UncertaintyComponent(
                "quantisation",
                lsb / _SQRT12,
                "uniform",
                f"8-bit LSB = {lsb * 1e3:.3g} mV",
            ),
            UncertaintyComponent(
                "probe_attenuation",
                probe_a / _SQRT3,
                "rectangular",
                f"{cfg.probe_pct_of_reading:g}% of reading",
            ),
        ]
        if type_a_std is not None:
            components.append(
                UncertaintyComponent(
                    "repeatability", type_a_std, "normal", "Type A, std of repeats"
                )
            )
        return UncertaintyResult(tuple(components), self.k)

    def scope_time(self, reading_s: float, type_a_std: float | None = None) -> UncertaintyResult:
        """Budget for a scope-derived time interval (recovery time)."""
        cfg = self._cfg.scope_time
        a = abs(reading_s) * cfg.timebase_ppm * 1e-6
        components = [
            UncertaintyComponent(
                "timebase", a / _SQRT3, "rectangular", f"{cfg.timebase_ppm:g} ppm of reading"
            )
        ]
        if type_a_std is not None:
            components.append(
                UncertaintyComponent(
                    "repeatability", type_a_std, "normal", "Type A, std of repeats"
                )
            )
        return UncertaintyResult(tuple(components), self.k)


def check_limits(
    value: float,
    unit: str,
    uncertainty: UncertaintyResult,
    spec_low: float | None = None,
    spec_high: float | None = None,
) -> LimitCheck:
    """Judge a value against spec limits using guard-banding.

    Args:
        value: Measured value.
        unit: Unit string carried into the CSV.
        uncertainty: The measurement's uncertainty result.
        spec_low: Lower spec limit, or None for one-sided checks.
        spec_high: Upper spec limit, or None for one-sided checks.

    Returns:
        The verdict, carrying every number the results row needs.
    """
    return LimitCheck(
        value=value,
        unit=unit,
        spec_low=spec_low,
        spec_high=spec_high,
        expanded_uncertainty=uncertainty.expanded,
    )
