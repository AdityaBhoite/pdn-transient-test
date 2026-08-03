"""The T9 load-transient test sequence.

Per rail (probes and load are re-cabled once per rail, with the load input
forced off first), per line voltage (4.75 / 5.00 / 5.25 V):

1. DC setpoint check via the DMM at the rail's static check load.
2. Ripple via the scope — captured **twice, always**: full bandwidth and
   20 MHz-limited. The 20 MHz convention was established for sub-1 MHz
   converters; two of these rails switch at 4 MHz, where a 20 MHz limit
   keeps only the fifth harmonic. Both numbers are recorded; the pass/fail
   limit applies to the 20 MHz value, the full-bandwidth value is
   informational but mandatory.
3. Load-transient conditions (50->100% and 10->90% of the configured step
   maximum): the reflected-current budget is re-checked immediately before
   each condition; 10 load-increase and 10 load-decrease events are
   captured with the dual rail+input measurement, analysed per capture, and
   judged against guard-banded limits.

Type A (repeatability) convention: DC and ripple judge the *mean* of their
repeats, so their Type A term is std/sqrt(n); transient metrics judge *each
capture individually* (the acceptance criterion is 10/10 captures passing),
so their Type A term is the single-observation std of the repeats.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from ..analysis.statistics import summarize
from ..analysis.transient import (
    SagAnalysis,
    StepAnalysis,
    analyse_input_sag,
    analyse_step,
    find_edge_time,
    measure_di_dt,
    pgood_deasserted,
)
from ..analysis.uncertainty import UncertaintyResult, check_limits
from ..config import RailConfig
from ..exceptions import SafetyLimitExceeded
from ..results import CaptureWaveforms, ConditionSummary, MeasurementRow, PlotRef

if TYPE_CHECKING:
    from .runner import TestRunner

_LOG = logging.getLogger("pdn_test.sequence.load_transient")

_PGOOD_SCALE_V_PER_DIV = 1.0
_PGOOD_OFFSET_V = 1.5


@dataclass(frozen=True)
class _Event:
    """One captured step event, waveforms plus per-capture analysis."""

    waveforms: CaptureWaveforms
    step: StepAnalysis
    sag: SagAnalysis
    di_dt_a_per_s: float
    pgood_ok: bool


def _type_a_of_mean(values: list[float]) -> float | None:
    """Std of the mean (std/sqrt(n)) for judging an averaged reading."""
    stats = summarize(values)
    if math.isnan(stats.std):
        return None
    return stats.std / math.sqrt(stats.n)


def _type_a_single(values: list[float]) -> float | None:
    """Robust single-observation repeatability for judging individual captures.

    Uses 1.4826 * MAD (the normal-consistent median absolute deviation)
    rather than the classical standard deviation. The repeats can contain
    genuine DUT variation — the failure mode this test hunts is
    *intermittent*, so a bimodal set of captures is expected on a bad
    board. A classical std would fold that DUT variation into the
    measurement budget and guard-band away most of the acceptance window;
    the MAD reflects the repeatability of the majority mode, which is the
    measurement-noise figure the budget actually needs.
    """
    arr = np.asarray(values, dtype=np.float64)
    arr = arr[~np.isnan(arr)]
    if len(arr) < 2:
        return None
    mad = float(np.median(np.abs(arr - np.median(arr))))
    robust = 1.4826 * mad
    if robust > 0.0:
        return robust
    stats = summarize(list(arr))
    return None if math.isnan(stats.std) or stats.std == 0.0 else stats.std


def run_full_sequence(runner: TestRunner) -> None:
    """Execute the whole test plan on the runner's station.

    Raises:
        SafetyLimitExceeded: If even the static fixture loads exceed the
            +3V6 budget (a configuration problem worth stopping for).
        PdnTestError: On instrument or acquisition failures.
    """
    cfg = runner.config
    station = runner.station
    supply = cfg.rails.supply
    psu_ch = cfg.instruments.psu.channel
    statics = {name: rail.static_load_a for name, rail in cfg.rails.rails.items()}

    static_total = runner.budget.reflected_current(statics)
    if static_total > runner.budget.limit_a:
        raise SafetyLimitExceeded(
            f"fixture static loads alone reflect {static_total:.3f} A into +3V6, "
            f"over the {runner.budget.limit_a:.3f} A budget - fix rails.yaml"
        )

    for instrument in station.all_instruments():
        instrument.reset()

    # Source current limit is programmed before the output is enabled.
    station.psu.configure_channel(psu_ch, supply.nominal_v, supply.current_limit_a)
    station.psu.channel_output(psu_ch, True)
    station.psu.master_output(True)
    time.sleep(cfg.instruments.psu.settle_s)

    model = runner.uncertainty
    runner.result.uncertainty_examples = [
        ("DMM DC voltage (3.3 V reading, 10 V range)", model.dmm_dc_voltage(3.3)),
        ("Scope deviation (160 mV reading at 50 mV/div)", model.scope_voltage(0.160, 0.050)),
        ("Scope recovery time (200 us reading)", model.scope_time(200e-6)),
    ]

    for rail_name, rail in cfg.rails.rails.items():
        # Never re-cable a live load.
        station.eload.input_off()
        station.select_rail(rail_name)
        station.eload.set_function_current()

        for line_v in supply.line_levels_v:
            _LOG.info("=== rail %s, line %.2f V ===", rail_name, line_v)
            station.psu.set_voltage(psu_ch, line_v)
            time.sleep(cfg.instruments.psu.settle_s)

            _run_dc_check(runner, rail, line_v, statics)
            _run_ripple_check(runner, rail, line_v)

            for frac_lo, frac_hi in rail.transient.steps:
                try:
                    _run_transient_condition(runner, rail, line_v, frac_lo, frac_hi, statics)
                except SafetyLimitExceeded as exc:
                    runner.record_refusal(str(exc))

        station.eload.input_off()
        for instrument in station.all_instruments():
            instrument.check_errors()


def _run_dc_check(
    runner: TestRunner, rail: RailConfig, line_v: float, statics: dict[str, float]
) -> None:
    """DC setpoint check: DMM mean of n readings against nominal +/- tolerance."""
    cfg = runner.config
    station = runner.station
    dc = rail.dc_check

    runner.budget.check(rail.name, dc.load_a, statics)
    runner.check_device_rating(rail, dc.load_a)

    station.eload.set_level(dc.load_a)
    station.eload.input_on()
    time.sleep(cfg.instruments.eload.settle_s)

    station.dmm.configure_dc_voltage(range_v=dc.dmm_range_v, nplc=dc.nplc)
    readings = [station.dmm.read() for _ in range(dc.n_readings)]
    stats = summarize(readings)

    unc = runner.uncertainty.dmm_dc_voltage(stats.mean, type_a_std=_type_a_of_mean(readings))
    check = check_limits(
        stats.mean, "V", unc, spec_low=rail.lower_limit_v, spec_high=rail.upper_limit_v
    )
    runner.result.rows.append(
        MeasurementRow.from_check(
            rail.name,
            line_v,
            "dc_voltage",
            "",
            None,
            check,
            note=f"mean of {dc.n_readings} readings at {dc.load_a:g} A, "
            f"std {stats.std * 1e6:.1f} uV",
        )
    )
    _LOG.info(
        "DC %s @ %.2f V line: %.5f V [%s]",
        rail.name,
        line_v,
        stats.mean,
        "PASS" if check.passed else "FAIL",
    )


def _run_ripple_check(runner: TestRunner, rail: RailConfig, line_v: float) -> None:
    """Ripple Vpp, always captured at full bandwidth AND 20 MHz-limited."""
    cfg = runner.config
    station = runner.station
    scope = station.scope
    ch_rail = cfg.instruments.scope.channels["rail"]
    ripple = rail.ripple

    scope.configure_channel(ch_rail, ripple.v_per_div, 0.0, coupling="AC")
    scope.set_timebase(ripple.timebase_s_per_div, 0.0)
    scope.set_edge_trigger(ch_rail, 0.0, rising=True)
    scope.set_acquire_type("NORMal")

    for bw_limited, test_name in ((False, "ripple_full_bw"), (True, "ripple_20mhz")):
        scope.set_bw_limit(ch_rail, bw_limited)
        readings = []
        for _ in range(ripple.n_readings):
            scope.digitize(ch_rail)
            readings.append(scope.measure_vpp(ch_rail))
        stats = summarize(readings)
        unc = runner.uncertainty.scope_voltage(
            stats.mean, ripple.v_per_div, type_a_std=_type_a_of_mean(readings)
        )
        if bw_limited:
            # The judged number, per the 20 MHz ripple-measurement convention.
            check = check_limits(stats.mean, "V", unc, spec_high=ripple.limit_mvpp * 1e-3)
            runner.result.rows.append(
                MeasurementRow.from_check(
                    rail.name,
                    line_v,
                    test_name,
                    "",
                    None,
                    check,
                    note=f"mean of {ripple.n_readings} captures; 20 MHz limit per convention",
                )
            )
        else:
            # Mandatory companion number: at 4 MHz switching the 20 MHz
            # filter hides real HF content, so full bandwidth is always
            # recorded alongside (informational, no limit defined).
            runner.result.rows.append(
                MeasurementRow.info(
                    rail.name,
                    line_v,
                    test_name,
                    "",
                    None,
                    stats.mean,
                    "V",
                    note=f"informational; U(k=2)={unc.expanded * 1e3:.2f} mV; "
                    f"mean of {ripple.n_readings} captures",
                )
            )


def _run_transient_condition(
    runner: TestRunner,
    rail: RailConfig,
    line_v: float,
    frac_lo: float,
    frac_hi: float,
    statics: dict[str, float],
) -> None:
    """One transient condition: budget check, 2x10 captures, judgement."""
    cfg = runner.config
    station = runner.station
    acq = cfg.rails.acquisition
    i_low = frac_lo * rail.transient.max_step_a
    i_high = frac_hi * rail.transient.max_step_a
    step_label = f"{frac_lo * 100:.0f}-{frac_hi * 100:.0f}%"

    # Interlocks BEFORE any stimulus change reaches an instrument.
    runner.check_device_rating(rail, i_high)
    reflected = runner.budget.check(rail.name, i_high, statics)
    _LOG.info(
        "transient %s %s @ %.2f V line: %.2f -> %.2f A (reflected %.2f A of %.2f A budget)",
        rail.name,
        step_label,
        line_v,
        i_low,
        i_high,
        reflected,
        runner.budget.limit_a,
    )

    _setup_scope_for_transient(runner, rail, i_low, i_high)
    eload = station.eload
    eload.set_level(i_low)
    eload.set_slew_max()  # measured di/dt is recorded from CH3, never this setting
    eload.configure_transient(i_low, i_high, acq.rep_rate_hz, acq.duty)
    eload.input_on()
    eload.transient_on()
    time.sleep(cfg.instruments.eload.settle_s)

    try:
        rising = [
            _capture_event(runner, rail, i_low, i_high, rising=True) for _ in range(acq.n_captures)
        ]
        falling = [
            _capture_event(runner, rail, i_low, i_high, rising=False) for _ in range(acq.n_captures)
        ]
    finally:
        eload.transient_off()
        eload.set_level(0.0)

    _judge_condition(runner, rail, line_v, step_label, i_low, i_high, rising, falling)
    _archive_condition(runner, rail, line_v, step_label, i_low, i_high, rising, falling)


def _setup_scope_for_transient(
    runner: TestRunner, rail: RailConfig, i_low: float, i_high: float
) -> None:
    """Annexure channel plan: CH1 rail AC, CH2 input AC, CH3 current, CH4 PGood."""
    cfg = runner.config
    scope = runner.station.scope
    chans = cfg.instruments.scope.channels
    gain = cfg.instruments.scope.current_monitor_v_per_a
    acq = cfg.rails.acquisition

    scope.configure_channel(chans["rail"], rail.transient.rail_v_per_div, 0.0, coupling="AC")
    scope.configure_channel(chans["vin"], rail.transient.vin_v_per_div, 0.0, coupling="AC")
    scope.configure_channel(
        chans["current"],
        max(gain * (i_high - i_low) / 4.0, 0.05),
        gain * (i_low + i_high) / 2.0,
        coupling="DC",
    )
    scope.configure_channel(chans["pgood"], _PGOOD_SCALE_V_PER_DIV, _PGOOD_OFFSET_V, coupling="DC")
    scope.set_timebase(acq.timebase_s_per_div, acq.timebase_position_s)
    scope.set_acquire_type("NORMal")


def _capture_event(
    runner: TestRunner, rail: RailConfig, i_low: float, i_high: float, rising: bool
) -> _Event:
    """Trigger on the commanded edge, digitize all four channels, analyse."""
    cfg = runner.config
    scope = runner.station.scope
    chans = cfg.instruments.scope.channels
    gain = cfg.instruments.scope.current_monitor_v_per_a

    scope.set_edge_trigger(chans["current"], gain * (i_low + i_high) / 2.0, rising=rising)
    scope.digitize(chans["rail"], chans["vin"], chans["current"], chans["pgood"])

    w_rail = scope.get_waveform(chans["rail"])
    w_vin = scope.get_waveform(chans["vin"])
    w_cur = scope.get_waveform(chans["current"])
    w_pg = scope.get_waveform(chans["pgood"])

    i_a = w_cur.v / gain
    edge = find_edge_time(w_cur.t, i_a, i_low, i_high)
    di_dt = measure_di_dt(w_cur.t, i_a, i_low, i_high)

    step = analyse_step(
        w_rail.t,
        w_rail.v,
        rail.nominal_v,
        rising=rising,
        band_pct=cfg.rails.recovery.band_pct,
        edge_time_s=edge,
        v_min_representable=w_rail.v_min_representable,
        v_max_representable=w_rail.v_max_representable,
    )
    sag = analyse_input_sag(
        w_vin.t,
        w_vin.v,
        rising=rising,
        edge_time_s=edge,
        v_min_representable=w_vin.v_min_representable,
        v_max_representable=w_vin.v_max_representable,
    )
    return _Event(
        waveforms=CaptureWaveforms(
            t=w_rail.t,
            v_rail=w_rail.v,
            v_input=w_vin.v,
            i_load_a=i_a,
            v_pgood=w_pg.v,
            rising=rising,
            passed=True,  # provisional; _judge_condition rebuilds the list
        ),
        step=step,
        sag=sag,
        di_dt_a_per_s=di_dt,
        pgood_ok=not pgood_deasserted(w_pg.v),
    )


def _judge_condition(
    runner: TestRunner,
    rail: RailConfig,
    line_v: float,
    step_label: str,
    i_low: float,
    i_high: float,
    rising: list[_Event],
    falling: list[_Event],
) -> None:
    """Judge every capture against guard-banded limits; build summaries."""
    model = runner.uncertainty
    rows = runner.result.rows
    band_limit_v = rail.tolerance_pct / 100.0 * rail.nominal_v
    recovery_limit_s = runner.config.rails.recovery.limit_s
    sag_limit_v = (
        None
        if rail.transient.input_sag_limit_mv is None
        else rail.transient.input_sag_limit_mv * 1e-3
    )
    # Rail-side and input-side verdicts are tracked separately so the
    # condition figure can colour each panel by its own metric (on SN017 the
    # rail failure is intermittent while the sag fails every capture).
    rail_ok: dict[int, bool] = {id(e): True for e in rising + falling}
    input_ok: dict[int, bool] = {id(e): True for e in rising + falling}

    def judge(
        events: list[_Event],
        metric: str,
        values: list[float],
        unit: str,
        unc_builder,
        spec_low: float | None,
        spec_high: float | None,
        note_fn=None,
        fail_target: dict[int, bool] | None = None,
        summary_note: str = "",
    ) -> tuple[int, int]:
        """One metric across a capture list -> rows; returns (n_pass, n)."""
        target = rail_ok if fail_target is None else fail_target
        type_a = _type_a_single([v for v in values if not math.isnan(v)])
        n_pass = 0
        n_judged = 0
        for index, (event, value) in enumerate(zip(events, values, strict=True)):
            note = "" if note_fn is None else note_fn(event)
            if math.isnan(value):
                rows.append(
                    MeasurementRow.info(
                        rail.name, line_v, metric, step_label, index, value, unit, note=note
                    )
                )
                continue
            check = check_limits(
                value, unit, unc_builder(value, type_a), spec_low=spec_low, spec_high=spec_high
            )
            rows.append(
                MeasurementRow.from_check(
                    rail.name, line_v, metric, step_label, index, check, note=note
                )
            )
            n_judged += 1
            if check.passed:
                n_pass += 1
            else:
                target[id(event)] = False
        # Consistency criterion: every judged capture must pass. A metric
        # with nothing judgeable (e.g. no measurable ring anywhere) is INFO.
        if n_judged == 0:
            summary_verdict = "INFO"
        elif n_pass == n_judged:
            summary_verdict = "PASS"
        else:
            summary_verdict = "FAIL"
        runner.result.summaries.append(
            ConditionSummary(
                rail=rail.name,
                line_v=line_v,
                step=step_label,
                metric=metric,
                unit=unit,
                stats=summarize(values),
                n_total=len(events),
                n_pass=n_pass,
                n_judged=n_judged,
                verdict=summary_verdict,
                note=summary_note,
            )
        )
        return n_pass, n_judged

    def scope_v_unc(v_per_div: float):
        return lambda value, type_a: model.scope_voltage(value, v_per_div, type_a)

    def scope_t_unc(value: float, type_a: float | None) -> UncertaintyResult:
        return model.scope_time(value, type_a)

    def no_guard_band_unc(value: float, type_a: float | None) -> UncertaintyResult:
        # The ringing window (+/-20% of the golden reference) is a
        # *signature* band, deliberately wide enough to absorb the
        # capture-to-capture variance of the estimator; guard-banding it by
        # the Type A sigma as well would double-count that variance and can
        # consume the whole window. Timebase accuracy (~ppm) is negligible.
        return UncertaintyResult((), model.k)

    def clip_note(event: _Event) -> str:
        if event.step.clipped:
            return "CLIPPED capture: value is a lower bound (8-bit range exceeded)"
        return ""

    # Rail deviation: <= tolerance% of nominal, per capture.
    judge(
        rising,
        "undershoot",
        [e.step.peak_deviation_v for e in rising],
        "V",
        scope_v_unc(rail.transient.rail_v_per_div),
        None,
        band_limit_v,
        note_fn=clip_note,
    )
    judge(
        falling,
        "overshoot",
        [e.step.peak_deviation_v for e in falling],
        "V",
        scope_v_unc(rail.transient.rail_v_per_div),
        None,
        band_limit_v,
        note_fn=clip_note,
    )

    # Recovery to the +/-1% band, both edges.
    #
    # A capture whose peak deviation never reaches the band edge recovers in
    # exactly zero seconds — arithmetically correct (the rail was never out of
    # regulation) and a genuine PASS, but a bare 0.00000e+00 alongside
    # "10/10 PASS" reads like a default value or a measurement that failed to
    # run. Both the per-capture row and the summary row say so explicitly; the
    # verdict is untouched.
    band_note = (
        f"did not exit the +/-{runner.config.rails.recovery.band_pct:g}% band; "
        "recovery is zero by definition"
    )

    def recovery_note(event: _Event) -> str:
        return band_note if event.step.recovery_time_s == 0.0 else ""

    def all_zero_note(values: list[float]) -> str:
        measured = [v for v in values if not math.isnan(v)]
        return band_note if measured and all(v == 0.0 for v in measured) else ""

    recovery_rise = [e.step.recovery_time_s for e in rising]
    recovery_fall = [e.step.recovery_time_s for e in falling]
    judge(
        rising,
        "recovery_rise",
        recovery_rise,
        "s",
        lambda v, ta: scope_t_unc(v, ta),
        None,
        recovery_limit_s,
        note_fn=recovery_note,
        summary_note=all_zero_note(recovery_rise),
    )
    judge(
        falling,
        "recovery_fall",
        recovery_fall,
        "s",
        lambda v, ta: scope_t_unc(v, ta),
        None,
        recovery_limit_s,
        note_fn=recovery_note,
        summary_note=all_zero_note(recovery_fall),
    )

    # Input-node sag on the load increase (F5 diagnostic). Judged only where
    # the config defines a dropout-margin limit (the 3V3 step); recorded
    # everywhere.
    sag_values = [e.sag.sag_v for e in rising]
    if sag_limit_v is not None:
        judge(
            rising,
            "input_sag",
            sag_values,
            "V",
            scope_v_unc(rail.transient.vin_v_per_div),
            None,
            sag_limit_v,
            # Formatted from config, never a literal: the limit this row is
            # judged against is rail.transient.input_sag_limit_mv, so a hardcoded
            # figure here would keep asserting the old number after the config
            # changed.
            note_fn=lambda e: (
                f"vs {rail.transient.input_sag_limit_mv:g} mV dropout headroom (F5)"
            ),
            fail_target=input_ok,
        )
    else:
        for index, value in enumerate(sag_values):
            rows.append(
                MeasurementRow.info(
                    rail.name,
                    line_v,
                    "input_sag",
                    step_label,
                    index,
                    value,
                    "V",
                    note="informational (no dropout concern on this rail)",
                )
            )
        runner.result.summaries.append(
            ConditionSummary(
                rail=rail.name,
                line_v=line_v,
                step=step_label,
                metric="input_sag",
                unit="V",
                stats=summarize(sag_values),
                n_total=len(rising),
                n_pass=None,
                verdict="INFO",
            )
        )

    # Ringing frequency within +/-tol of the golden reference.
    ring_low = rail.ringing_ref_hz * (1.0 - rail.ringing_tol_pct / 100.0)
    ring_high = rail.ringing_ref_hz * (1.0 + rail.ringing_tol_pct / 100.0)
    judge(
        rising,
        "ringing_freq",
        [e.step.ringing_freq_hz for e in rising],
        "Hz",
        no_guard_band_unc,
        ring_low,
        ring_high,
        note_fn=lambda e: "" if not math.isnan(e.step.ringing_freq_hz) else "no measurable ring",
    )

    # PGood must never deassert during the event (either edge).
    judge(
        rising + falling,
        "pgood",
        [1.0 if e.pgood_ok else 0.0 for e in rising + falling],
        "bool",
        lambda v, ta: UncertaintyResult((), model.k),
        0.5,
        None,
    )

    # Achieved di/dt: informational, but mandatory to record (T9 step 5).
    di_dt_values = [e.di_dt_a_per_s / 1e6 for e in rising + falling]
    for index, value in enumerate(di_dt_values):
        rows.append(
            MeasurementRow.info(
                rail.name,
                line_v,
                "di_dt_achieved",
                step_label,
                index,
                value,
                "A/us",
                note="measured from CH3; limited by the load's own rise time, "
                "well below the programmed MAX",
            )
        )
    runner.result.summaries.append(
        ConditionSummary(
            rail=rail.name,
            line_v=line_v,
            step=step_label,
            metric="di_dt_achieved",
            unit="A/us",
            stats=summarize(di_dt_values),
            n_total=len(di_dt_values),
            n_pass=None,
            verdict="INFO",
        )
    )

    # Rebuild the per-capture verdicts on the stored waveforms for plotting.
    for events in (rising, falling):
        for i, event in enumerate(events):
            events[i] = _Event(
                waveforms=CaptureWaveforms(
                    t=event.waveforms.t,
                    v_rail=event.waveforms.v_rail,
                    v_input=event.waveforms.v_input,
                    i_load_a=event.waveforms.i_load_a,
                    v_pgood=event.waveforms.v_pgood,
                    rising=event.waveforms.rising,
                    passed=rail_ok[id(event)],
                    input_passed=input_ok[id(event)],
                ),
                step=event.step,
                sag=event.sag,
                di_dt_a_per_s=event.di_dt_a_per_s,
                pgood_ok=event.pgood_ok,
            )


def _archive_condition(
    runner: TestRunner,
    rail: RailConfig,
    line_v: float,
    step_label: str,
    i_low: float,
    i_high: float,
    rising: list[_Event],
    falling: list[_Event],
) -> None:
    """Write the .npz waveform archive and the condition plot."""
    if runner.output_dir is None:
        return
    stem = f"{rail.name}_{line_v:.2f}V_{step_label.replace('%', 'pct')}"

    waveform_dir = runner.output_dir / "waveforms"
    waveform_dir.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        waveform_dir / f"{stem}.npz",
        t=rising[0].waveforms.t.astype(np.float64),
        rising_v_rail=np.stack([e.waveforms.v_rail for e in rising]).astype(np.float32),
        rising_v_input=np.stack([e.waveforms.v_input for e in rising]).astype(np.float32),
        rising_i_load=np.stack([e.waveforms.i_load_a for e in rising]).astype(np.float32),
        rising_v_pgood=np.stack([e.waveforms.v_pgood for e in rising]).astype(np.float32),
        falling_v_rail=np.stack([e.waveforms.v_rail for e in falling]).astype(np.float32),
        falling_v_input=np.stack([e.waveforms.v_input for e in falling]).astype(np.float32),
        falling_i_load=np.stack([e.waveforms.i_load_a for e in falling]).astype(np.float32),
        falling_v_pgood=np.stack([e.waveforms.v_pgood for e in falling]).astype(np.float32),
        di_dt_a_per_s=np.array([e.di_dt_a_per_s for e in rising + falling]),
        i_low_a=i_low,
        i_high_a=i_high,
        line_v=line_v,
        rail=rail.name,
        board=runner.result.provenance.board_model,
        board_serial=runner.result.provenance.board_serial,
    )

    # Guard-banded limit positions for the figure, from the same budget the
    # judgement used (Type A of this condition's own captures included).
    model = runner.uncertainty
    us_values = [e.step.peak_deviation_v for e in rising]
    us_unc = model.scope_voltage(
        max(us_values), rail.transient.rail_v_per_div, _type_a_single(us_values)
    )
    deviation_guard = rail.tolerance_pct / 100.0 * rail.nominal_v - us_unc.expanded
    sag_guard = None
    if rail.transient.input_sag_limit_mv is not None:
        sag_values = [e.sag.sag_v for e in rising]
        sag_unc = model.scope_voltage(
            max(sag_values), rail.transient.vin_v_per_div, _type_a_single(sag_values)
        )
        sag_guard = rail.transient.input_sag_limit_mv * 1e-3 - sag_unc.expanded

    from ..reporting.plots import plot_transient_condition  # heavy import kept local

    plot_dir = runner.output_dir / "plots"
    path = plot_transient_condition(
        plot_dir / f"{stem}.png",
        f"{rail.name} at {line_v:.2f} V line, step {step_label} ({i_low:.2f} -> {i_high:.2f} A)",
        [e.waveforms for e in rising],
        deviation_guard_limit_v=deviation_guard,
        sag_guard_limit_v=sag_guard,
    )
    n_rail = sum(1 for e in rising if e.waveforms.passed)
    n_input = sum(1 for e in rising if e.waveforms.input_passed)
    runner.result.plots.append(
        PlotRef(
            rail=rail.name,
            line_v=line_v,
            step=step_label,
            path=path,
            caption=f"{rail.name} {step_label} at {line_v:.2f} V line, load-increase captures: "
            f"{n_rail}/{len(rising)} pass rail metrics, "
            f"{n_input}/{len(rising)} pass input sag "
            f"(panels: rail deviation, input node, load current)",
        )
    )
