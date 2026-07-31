"""Typed loaders for the YAML configuration files.

Everything the sequence needs is parsed into frozen dataclasses here, with
validation up front, so a bad config fails loudly at start-up with a message
naming the file and key — never halfway through a run with a live load.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .exceptions import ConfigError

# ---------------------------------------------------------------------------
# rails.yaml
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SupplyConfig:
    """+5V_Reg input supply parameters."""

    nominal_v: float
    line_levels_v: tuple[float, ...]
    current_limit_a: float


@dataclass(frozen=True)
class BudgetConfig:
    """Reflected-current budget into the +3V6 intermediate rail."""

    reflected_limit_a: float
    reflection_coefficients: dict[str, float]


@dataclass(frozen=True)
class RecoveryConfig:
    """Recovery-time band and limit (see rails.yaml for the rationale)."""

    band_pct: float
    limit_s: float


@dataclass(frozen=True)
class AcquisitionConfig:
    """Transient stimulus repetition and scope timebase settings."""

    rep_rate_hz: float
    duty: float
    n_captures: int
    timebase_s_per_div: float
    timebase_position_s: float


@dataclass(frozen=True)
class DcCheckConfig:
    """Static DC setpoint check via the DMM."""

    load_a: float
    dmm_range_v: float
    nplc: float
    n_readings: int


@dataclass(frozen=True)
class RippleConfig:
    """Ripple capture settings; limit applies to the 20 MHz-limited value."""

    limit_mvpp: float
    v_per_div: float
    timebase_s_per_div: float
    n_readings: int


@dataclass(frozen=True)
class TransientStepConfig:
    """Per-rail transient step plan."""

    max_step_a: float
    steps: tuple[tuple[float, float], ...]
    rail_v_per_div: float
    vin_v_per_div: float
    input_sag_limit_mv: float | None


@dataclass(frozen=True)
class RailConfig:
    """One rail of the PDN and its full per-rail test plan."""

    name: str
    nominal_v: float
    tolerance_pct: float
    device: str
    device_rating_a: float
    switching_freq_hz: float | None
    static_load_a: float
    dc_check: DcCheckConfig
    ripple: RippleConfig
    transient: TransientStepConfig
    ringing_ref_hz: float
    ringing_tol_pct: float

    @property
    def lower_limit_v(self) -> float:
        """Lower DC spec limit (nominal minus tolerance)."""
        return self.nominal_v * (1.0 - self.tolerance_pct / 100.0)

    @property
    def upper_limit_v(self) -> float:
        """Upper DC spec limit (nominal plus tolerance)."""
        return self.nominal_v * (1.0 + self.tolerance_pct / 100.0)


@dataclass(frozen=True)
class RailsConfig:
    """Parsed content of rails.yaml."""

    supply: SupplyConfig
    budget: BudgetConfig
    recovery: RecoveryConfig
    acquisition: AcquisitionConfig
    rails: dict[str, RailConfig]


# ---------------------------------------------------------------------------
# instruments.yaml
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VisaConfig:
    """pyvisa backend selection."""

    backend: str


@dataclass(frozen=True)
class PsuConfig:
    """Keithley 2230-30-1 addressing and bench constants."""

    model: str
    resource: str
    timeout_ms: int
    channel: int
    settle_s: float


@dataclass(frozen=True)
class EloadConfig:
    """Keithley 2380 addressing and bench constants."""

    model: str
    resource: str
    timeout_ms: int
    settle_s: float


@dataclass(frozen=True)
class ScopeConfig:
    """Keysight DSOX6004A addressing, channel map, and transducer gain."""

    model: str
    resource: str
    timeout_ms: int
    channels: dict[str, int]
    current_monitor_v_per_a: float


@dataclass(frozen=True)
class DmmConfig:
    """Keithley DMM6500 addressing."""

    model: str
    resource: str
    timeout_ms: int


@dataclass(frozen=True)
class InstrumentsConfig:
    """Parsed content of instruments.yaml."""

    visa: VisaConfig
    psu: PsuConfig
    eload: EloadConfig
    scope: ScopeConfig
    dmm: DmmConfig


# ---------------------------------------------------------------------------
# uncertainty.yaml
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DmmDcBudget:
    """DMM DC voltage accuracy inputs (ppm of reading + ppm of range)."""

    ppm_of_reading: float
    ppm_of_range: float
    range_v: float


@dataclass(frozen=True)
class ScopeVoltageBudget:
    """Scope vertical accuracy inputs (gain, quantisation, probe)."""

    gain_pct_of_full_scale: float
    adc_bits: int
    probe_pct_of_reading: float


@dataclass(frozen=True)
class ScopeTimeBudget:
    """Scope timebase accuracy input."""

    timebase_ppm: float


@dataclass(frozen=True)
class UncertaintyConfig:
    """Parsed content of uncertainty.yaml."""

    coverage_factor_k: float
    dmm_dc_voltage: DmmDcBudget
    scope_voltage: ScopeVoltageBudget
    scope_time: ScopeTimeBudget


# ---------------------------------------------------------------------------
# Aggregate
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TestConfig:
    """All three configuration files, plus their paths for provenance hashing."""

    rails: RailsConfig
    instruments: InstrumentsConfig
    uncertainty: UncertaintyConfig
    paths: tuple[Path, ...] = field(default_factory=tuple)


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


def _load_yaml(path: Path) -> dict[str, Any]:
    """Read a YAML file into a mapping, wrapping I/O and parse errors.

    Args:
        path: File to read.

    Returns:
        The top-level mapping.

    Raises:
        ConfigError: If the file is unreadable, invalid YAML, or not a mapping.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read config file {path}: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be a mapping, got {type(data).__name__}")
    return data


def _require(mapping: Mapping[str, Any], key: str, context: str) -> Any:
    """Fetch a required key, raising ConfigError with a locating message."""
    if not isinstance(mapping, Mapping):
        raise ConfigError(f"{context}: expected a mapping, got {type(mapping).__name__}")
    if key not in mapping:
        raise ConfigError(f"{context}: missing required key '{key}'")
    return mapping[key]


def _as_float(
    value: Any, context: str, *, positive: bool = False, non_negative: bool = False
) -> float:
    """Coerce a scalar to float with optional sign checks."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{context}: expected a number, got {value!r}")
    result = float(value)
    if positive and result <= 0.0:
        raise ConfigError(f"{context}: must be > 0, got {result}")
    if non_negative and result < 0.0:
        raise ConfigError(f"{context}: must be >= 0, got {result}")
    return result


def _as_int(value: Any, context: str, *, minimum: int | None = None) -> int:
    """Coerce a scalar to int with an optional lower bound."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{context}: expected an integer, got {value!r}")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{context}: must be >= {minimum}, got {value}")
    return value


def _as_str(value: Any, context: str) -> str:
    """Coerce to a non-empty string."""
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{context}: expected a non-empty string, got {value!r}")
    return value


# ---------------------------------------------------------------------------
# rails.yaml loader
# ---------------------------------------------------------------------------


def _parse_steps(raw: Any, context: str) -> tuple[tuple[float, float], ...]:
    """Parse [[lo, hi], ...] step fraction pairs, each 0 <= lo < hi <= 1."""
    if not isinstance(raw, list) or not raw:
        raise ConfigError(f"{context}: expected a non-empty list of [low, high] pairs")
    steps: list[tuple[float, float]] = []
    for i, pair in enumerate(raw):
        pair_ctx = f"{context}[{i}]"
        if not isinstance(pair, list) or len(pair) != 2:
            raise ConfigError(f"{pair_ctx}: expected [low_fraction, high_fraction]")
        lo = _as_float(pair[0], f"{pair_ctx} low", non_negative=True)
        hi = _as_float(pair[1], f"{pair_ctx} high", positive=True)
        if not lo < hi <= 1.0:
            raise ConfigError(f"{pair_ctx}: need 0 <= low < high <= 1, got [{lo}, {hi}]")
        steps.append((lo, hi))
    return tuple(steps)


def _parse_rail(name: str, raw: Mapping[str, Any], context: str) -> RailConfig:
    """Parse one entry of the rails mapping."""
    dc_raw = _require(raw, "dc_check", context)
    dc_ctx = f"{context}.dc_check"
    dc = DcCheckConfig(
        load_a=_as_float(_require(dc_raw, "load_a", dc_ctx), f"{dc_ctx}.load_a", non_negative=True),
        dmm_range_v=_as_float(
            _require(dc_raw, "dmm_range_v", dc_ctx), f"{dc_ctx}.dmm_range_v", positive=True
        ),
        nplc=_as_float(_require(dc_raw, "nplc", dc_ctx), f"{dc_ctx}.nplc", positive=True),
        n_readings=_as_int(
            _require(dc_raw, "n_readings", dc_ctx), f"{dc_ctx}.n_readings", minimum=2
        ),
    )

    rip_raw = _require(raw, "ripple", context)
    rip_ctx = f"{context}.ripple"
    ripple = RippleConfig(
        limit_mvpp=_as_float(
            _require(rip_raw, "limit_mvpp", rip_ctx), f"{rip_ctx}.limit_mvpp", positive=True
        ),
        v_per_div=_as_float(
            _require(rip_raw, "v_per_div", rip_ctx), f"{rip_ctx}.v_per_div", positive=True
        ),
        timebase_s_per_div=_as_float(
            _require(rip_raw, "timebase_s_per_div", rip_ctx),
            f"{rip_ctx}.timebase_s_per_div",
            positive=True,
        ),
        n_readings=_as_int(
            _require(rip_raw, "n_readings", rip_ctx), f"{rip_ctx}.n_readings", minimum=2
        ),
    )

    tr_raw = _require(raw, "transient", context)
    tr_ctx = f"{context}.transient"
    sag_raw = _require(tr_raw, "input_sag_limit_mv", tr_ctx)
    sag_limit = (
        None
        if sag_raw is None
        else _as_float(sag_raw, f"{tr_ctx}.input_sag_limit_mv", positive=True)
    )
    transient = TransientStepConfig(
        max_step_a=_as_float(
            _require(tr_raw, "max_step_a", tr_ctx), f"{tr_ctx}.max_step_a", positive=True
        ),
        steps=_parse_steps(_require(tr_raw, "steps", tr_ctx), f"{tr_ctx}.steps"),
        rail_v_per_div=_as_float(
            _require(tr_raw, "rail_v_per_div", tr_ctx), f"{tr_ctx}.rail_v_per_div", positive=True
        ),
        vin_v_per_div=_as_float(
            _require(tr_raw, "vin_v_per_div", tr_ctx), f"{tr_ctx}.vin_v_per_div", positive=True
        ),
        input_sag_limit_mv=sag_limit,
    )

    freq_raw = _require(raw, "switching_freq_hz", context)
    switching = (
        None
        if freq_raw is None
        else _as_float(freq_raw, f"{context}.switching_freq_hz", positive=True)
    )

    return RailConfig(
        name=name,
        nominal_v=_as_float(
            _require(raw, "nominal_v", context), f"{context}.nominal_v", positive=True
        ),
        tolerance_pct=_as_float(
            _require(raw, "tolerance_pct", context), f"{context}.tolerance_pct", positive=True
        ),
        device=_as_str(_require(raw, "device", context), f"{context}.device"),
        device_rating_a=_as_float(
            _require(raw, "device_rating_a", context), f"{context}.device_rating_a", positive=True
        ),
        switching_freq_hz=switching,
        static_load_a=_as_float(
            _require(raw, "static_load_a", context), f"{context}.static_load_a", non_negative=True
        ),
        dc_check=dc,
        ripple=ripple,
        transient=transient,
        ringing_ref_hz=_as_float(
            _require(raw, "ringing_ref_hz", context), f"{context}.ringing_ref_hz", positive=True
        ),
        ringing_tol_pct=_as_float(
            _require(raw, "ringing_tol_pct", context), f"{context}.ringing_tol_pct", positive=True
        ),
    )


def load_rails(path: Path) -> RailsConfig:
    """Load and validate rails.yaml.

    Args:
        path: Path to rails.yaml.

    Returns:
        The parsed configuration.

    Raises:
        ConfigError: On any structural or value problem, with a message that
            names the offending file and key.
    """
    data = _load_yaml(path)
    ctx = str(path)

    sup_raw = _require(data, "supply", ctx)
    levels_raw = _require(sup_raw, "line_levels_v", f"{ctx}.supply")
    if not isinstance(levels_raw, list) or not levels_raw:
        raise ConfigError(f"{ctx}.supply.line_levels_v: expected a non-empty list")
    supply = SupplyConfig(
        nominal_v=_as_float(
            _require(sup_raw, "nominal_v", f"{ctx}.supply"),
            f"{ctx}.supply.nominal_v",
            positive=True,
        ),
        line_levels_v=tuple(
            _as_float(v, f"{ctx}.supply.line_levels_v[{i}]", positive=True)
            for i, v in enumerate(levels_raw)
        ),
        current_limit_a=_as_float(
            _require(sup_raw, "current_limit_a", f"{ctx}.supply"),
            f"{ctx}.supply.current_limit_a",
            positive=True,
        ),
    )

    bud_raw = _require(data, "budget", ctx)
    coeff_raw = _require(bud_raw, "reflection_coefficients", f"{ctx}.budget")
    if not isinstance(coeff_raw, Mapping):
        raise ConfigError(f"{ctx}.budget.reflection_coefficients: expected a mapping")
    budget = BudgetConfig(
        reflected_limit_a=_as_float(
            _require(bud_raw, "reflected_limit_a", f"{ctx}.budget"),
            f"{ctx}.budget.reflected_limit_a",
            positive=True,
        ),
        reflection_coefficients={
            str(k): _as_float(v, f"{ctx}.budget.reflection_coefficients['{k}']", positive=True)
            for k, v in coeff_raw.items()
        },
    )

    rec_raw = _require(data, "recovery", ctx)
    recovery = RecoveryConfig(
        band_pct=_as_float(
            _require(rec_raw, "band_pct", f"{ctx}.recovery"),
            f"{ctx}.recovery.band_pct",
            positive=True,
        ),
        limit_s=_as_float(
            _require(rec_raw, "limit_s", f"{ctx}.recovery"),
            f"{ctx}.recovery.limit_s",
            positive=True,
        ),
    )

    acq_raw = _require(data, "acquisition", ctx)
    acq_ctx = f"{ctx}.acquisition"
    duty = _as_float(_require(acq_raw, "duty", acq_ctx), f"{acq_ctx}.duty", positive=True)
    if duty >= 1.0:
        raise ConfigError(f"{acq_ctx}.duty: must be < 1, got {duty}")
    acquisition = AcquisitionConfig(
        rep_rate_hz=_as_float(
            _require(acq_raw, "rep_rate_hz", acq_ctx), f"{acq_ctx}.rep_rate_hz", positive=True
        ),
        duty=duty,
        n_captures=_as_int(
            _require(acq_raw, "n_captures", acq_ctx), f"{acq_ctx}.n_captures", minimum=1
        ),
        timebase_s_per_div=_as_float(
            _require(acq_raw, "timebase_s_per_div", acq_ctx),
            f"{acq_ctx}.timebase_s_per_div",
            positive=True,
        ),
        timebase_position_s=_as_float(
            _require(acq_raw, "timebase_position_s", acq_ctx), f"{acq_ctx}.timebase_position_s"
        ),
    )

    rails_raw = _require(data, "rails", ctx)
    if not isinstance(rails_raw, Mapping) or not rails_raw:
        raise ConfigError(f"{ctx}.rails: expected a non-empty mapping of rail definitions")
    rails = {
        str(name): _parse_rail(str(name), raw, f"{ctx}.rails['{name}']")
        for name, raw in rails_raw.items()
    }

    missing = sorted(set(rails) - set(budget.reflection_coefficients))
    if missing:
        raise ConfigError(
            f"{ctx}.budget.reflection_coefficients: missing coefficient(s) for rail(s) {missing}; "
            "the reflected-current budget cannot be evaluated without them"
        )

    return RailsConfig(
        supply=supply, budget=budget, recovery=recovery, acquisition=acquisition, rails=rails
    )


# ---------------------------------------------------------------------------
# instruments.yaml loader
# ---------------------------------------------------------------------------


def load_instruments(path: Path) -> InstrumentsConfig:
    """Load and validate instruments.yaml."""
    data = _load_yaml(path)
    ctx = str(path)

    visa_raw = _require(data, "visa", ctx)
    backend = _require(visa_raw, "backend", f"{ctx}.visa")
    if not isinstance(backend, str):
        raise ConfigError(f"{ctx}.visa.backend: expected a string (may be empty)")

    psu_raw = _require(data, "psu", ctx)
    psu = PsuConfig(
        model=_as_str(_require(psu_raw, "model", f"{ctx}.psu"), f"{ctx}.psu.model"),
        resource=_as_str(_require(psu_raw, "resource", f"{ctx}.psu"), f"{ctx}.psu.resource"),
        timeout_ms=_as_int(
            _require(psu_raw, "timeout_ms", f"{ctx}.psu"), f"{ctx}.psu.timeout_ms", minimum=1
        ),
        channel=_as_int(
            _require(psu_raw, "channel", f"{ctx}.psu"), f"{ctx}.psu.channel", minimum=1
        ),
        settle_s=_as_float(
            _require(psu_raw, "settle_s", f"{ctx}.psu"), f"{ctx}.psu.settle_s", non_negative=True
        ),
    )
    if psu.channel > 3:
        raise ConfigError(f"{ctx}.psu.channel: the 2230-30-1 has channels 1-3, got {psu.channel}")

    el_raw = _require(data, "eload", ctx)
    eload = EloadConfig(
        model=_as_str(_require(el_raw, "model", f"{ctx}.eload"), f"{ctx}.eload.model"),
        resource=_as_str(_require(el_raw, "resource", f"{ctx}.eload"), f"{ctx}.eload.resource"),
        timeout_ms=_as_int(
            _require(el_raw, "timeout_ms", f"{ctx}.eload"), f"{ctx}.eload.timeout_ms", minimum=1
        ),
        settle_s=_as_float(
            _require(el_raw, "settle_s", f"{ctx}.eload"), f"{ctx}.eload.settle_s", non_negative=True
        ),
    )

    sc_raw = _require(data, "scope", ctx)
    ch_raw = _require(sc_raw, "channels", f"{ctx}.scope")
    required_roles = {"rail", "vin", "current", "pgood"}
    if not isinstance(ch_raw, Mapping) or set(ch_raw) != required_roles:
        raise ConfigError(
            f"{ctx}.scope.channels: expected exactly the keys {sorted(required_roles)}"
        )
    channels = {
        str(role): _as_int(num, f"{ctx}.scope.channels.{role}", minimum=1)
        for role, num in ch_raw.items()
    }
    if len(set(channels.values())) != len(channels):
        raise ConfigError(f"{ctx}.scope.channels: channel numbers must be unique, got {channels}")
    if max(channels.values()) > 4:
        raise ConfigError(f"{ctx}.scope.channels: the DSOX6004A has 4 channels, got {channels}")
    scope = ScopeConfig(
        model=_as_str(_require(sc_raw, "model", f"{ctx}.scope"), f"{ctx}.scope.model"),
        resource=_as_str(_require(sc_raw, "resource", f"{ctx}.scope"), f"{ctx}.scope.resource"),
        timeout_ms=_as_int(
            _require(sc_raw, "timeout_ms", f"{ctx}.scope"), f"{ctx}.scope.timeout_ms", minimum=1
        ),
        channels=channels,
        current_monitor_v_per_a=_as_float(
            _require(sc_raw, "current_monitor_v_per_a", f"{ctx}.scope"),
            f"{ctx}.scope.current_monitor_v_per_a",
            positive=True,
        ),
    )

    dmm_raw = _require(data, "dmm", ctx)
    dmm = DmmConfig(
        model=_as_str(_require(dmm_raw, "model", f"{ctx}.dmm"), f"{ctx}.dmm.model"),
        resource=_as_str(_require(dmm_raw, "resource", f"{ctx}.dmm"), f"{ctx}.dmm.resource"),
        timeout_ms=_as_int(
            _require(dmm_raw, "timeout_ms", f"{ctx}.dmm"), f"{ctx}.dmm.timeout_ms", minimum=1
        ),
    )

    return InstrumentsConfig(
        visa=VisaConfig(backend=backend), psu=psu, eload=eload, scope=scope, dmm=dmm
    )


# ---------------------------------------------------------------------------
# uncertainty.yaml loader
# ---------------------------------------------------------------------------


def load_uncertainty(path: Path) -> UncertaintyConfig:
    """Load and validate uncertainty.yaml."""
    data = _load_yaml(path)
    ctx = str(path)

    dmm_raw = _require(data, "dmm_dc_voltage", ctx)
    dmm_ctx = f"{ctx}.dmm_dc_voltage"
    dmm = DmmDcBudget(
        ppm_of_reading=_as_float(
            _require(dmm_raw, "ppm_of_reading", dmm_ctx), f"{dmm_ctx}.ppm_of_reading", positive=True
        ),
        ppm_of_range=_as_float(
            _require(dmm_raw, "ppm_of_range", dmm_ctx), f"{dmm_ctx}.ppm_of_range", positive=True
        ),
        range_v=_as_float(
            _require(dmm_raw, "range_v", dmm_ctx), f"{dmm_ctx}.range_v", positive=True
        ),
    )

    sv_raw = _require(data, "scope_voltage", ctx)
    sv_ctx = f"{ctx}.scope_voltage"
    scope_v = ScopeVoltageBudget(
        gain_pct_of_full_scale=_as_float(
            _require(sv_raw, "gain_pct_of_full_scale", sv_ctx),
            f"{sv_ctx}.gain_pct_of_full_scale",
            positive=True,
        ),
        adc_bits=_as_int(_require(sv_raw, "adc_bits", sv_ctx), f"{sv_ctx}.adc_bits", minimum=6),
        probe_pct_of_reading=_as_float(
            _require(sv_raw, "probe_pct_of_reading", sv_ctx),
            f"{sv_ctx}.probe_pct_of_reading",
            non_negative=True,
        ),
    )

    st_raw = _require(data, "scope_time", ctx)
    scope_t = ScopeTimeBudget(
        timebase_ppm=_as_float(
            _require(st_raw, "timebase_ppm", f"{ctx}.scope_time"),
            f"{ctx}.scope_time.timebase_ppm",
            positive=True,
        )
    )

    return UncertaintyConfig(
        coverage_factor_k=_as_float(
            _require(data, "coverage_factor_k", ctx), f"{ctx}.coverage_factor_k", positive=True
        ),
        dmm_dc_voltage=dmm,
        scope_voltage=scope_v,
        scope_time=scope_t,
    )


def load_config(config_dir: Path) -> TestConfig:
    """Load all three configuration files from a directory.

    Args:
        config_dir: Directory containing rails.yaml, instruments.yaml and
            uncertainty.yaml.

    Returns:
        The aggregate configuration, with file paths recorded for provenance.

    Raises:
        ConfigError: If any file is missing or invalid.
    """
    paths = (
        config_dir / "rails.yaml",
        config_dir / "instruments.yaml",
        config_dir / "uncertainty.yaml",
    )
    return TestConfig(
        rails=load_rails(paths[0]),
        instruments=load_instruments(paths[1]),
        uncertainty=load_uncertainty(paths[2]),
        paths=paths,
    )
