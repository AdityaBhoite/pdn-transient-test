"""Load-transient metrics: undershoot, overshoot, recovery, ringing, sag.

Definitions (these are deliberate and documented — do not change one without
changing the acceptance criteria that depend on it):

Baseline
    Mean of the last 20% (by sample count) of the pre-step window. The early
    pre-step samples are discarded because they may still carry the tail of
    the previous transient at the 100 Hz repetition rate.

Undershoot
    ``baseline - min(post-step samples)`` during a load-increase step,
    reported both in volts and as a percentage of nominal.

Overshoot
    ``max(post-step samples) - baseline`` during a load-decrease step, same
    two forms.

Recovery time
    Time from the step edge to the **last** sample outside a band centred on
    the post-step steady-state value. Last, not first: a waveform that
    re-enters the band and leaves again has not recovered. The band is
    +/-1% *of nominal* (band_pct in rails.yaml), centred on the measured
    steady state. Why 1% and not the rail's 5% tolerance: the DC error
    budget (setpoint accuracy, load and line regulation) already consumes
    around 2.5% of the 5%, so recovering merely to within 5% would conflate
    the transient budget with the DC budget; a 1% band keeps them separable.

Steady state
    Mean of the last 20% of the post-step window.

All peak/recovery detection runs on a lightly smoothed copy of the waveform
(default ~1.5 us moving average) so that switching ripple and band-limited
noise do not masquerade as deviations; reported voltages therefore estimate
the envelope of the regulation error, not the ripple extremes. Ripple gets
its own dedicated measurement.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ..exceptions import AcquisitionError

_BASELINE_FRACTION = 0.2
_STEADY_FRACTION = 0.2
_DEFAULT_SMOOTH_S = 1.5e-6


@dataclass(frozen=True)
class StepAnalysis:
    """Metrics of one load-step capture on the rail under test.

    Attributes:
        kind: "undershoot" (load increase) or "overshoot" (load decrease).
        baseline_v: Pre-step reference level.
        steady_state_v: Post-step settled level.
        peak_deviation_v: Undershoot or overshoot magnitude (always >= 0).
        peak_deviation_pct_nominal: The same as a percentage of nominal.
        recovery_time_s: Edge to the last sample outside the recovery band.
        ringing_freq_hz: Estimated ring frequency; NaN if no usable ring.
        ringing_zeta: Estimated damping ratio; NaN if no usable ring.
        clipped: True if the capture touched the scope's 8-bit range limits,
            in which case peak_deviation_v is a lower bound, not a value.
    """

    kind: str
    baseline_v: float
    steady_state_v: float
    peak_deviation_v: float
    peak_deviation_pct_nominal: float
    recovery_time_s: float
    ringing_freq_hz: float
    ringing_zeta: float
    clipped: bool


@dataclass(frozen=True)
class SagAnalysis:
    """Input-node dip during the step (the F5 diagnostic on CH2)."""

    baseline_v: float
    sag_v: float
    clipped: bool


def moving_average(v: np.ndarray, n: int) -> np.ndarray:
    """Length-preserving moving average with correct edge normalisation."""
    if n <= 1:
        return v.astype(np.float64, copy=True)
    kernel = np.ones(n)
    return np.convolve(v, kernel, mode="same") / np.convolve(np.ones_like(v), kernel, mode="same")


def _smooth_samples(t: np.ndarray, smooth_s: float) -> int:
    dt = float(t[1] - t[0])
    return max(1, int(round(smooth_s / dt)))


def _tail_mean(v: np.ndarray, fraction: float) -> float:
    """Mean of the trailing ``fraction`` of an array."""
    count = max(1, int(round(len(v) * fraction)))
    return float(np.mean(v[-count:]))


def _trim_edge_leakage(pre: np.ndarray, smooth_n: int) -> np.ndarray:
    """Drop the last smoothing-window of the pre-step segment.

    The moving average leaks the first post-edge samples into the final
    pre-edge samples; a deep step would otherwise bias the baseline.
    """
    if len(pre) > 3 * smooth_n:
        return pre[:-smooth_n]
    return pre


def is_clipped(v: np.ndarray, v_min: float | None, v_max: float | None) -> bool:
    """True if any sample sits at (or beyond) the representable extremes.

    Args:
        v: Waveform in volts.
        v_min: Lowest representable voltage (ADC code 0), or None to skip.
        v_max: Highest representable voltage (ADC code 255), or None to skip.
    """
    lsb_guard = 0.0
    if v_min is not None and v_max is not None:
        lsb_guard = (v_max - v_min) / 512.0  # half an 8-bit LSB
    low = v_min is not None and bool(np.any(v <= v_min + lsb_guard))
    high = v_max is not None and bool(np.any(v >= v_max - lsb_guard))
    return low or high


def find_edge_time(t: np.ndarray, i_a: np.ndarray, i_low_a: float, i_high_a: float) -> float:
    """Interpolated time where the load current crosses its mid level.

    Args:
        t: Time axis.
        i_a: Load current in amps (CH3 divided by the monitor gain).
        i_low_a: Programmed low level.
        i_high_a: Programmed high level.

    Returns:
        Crossing time in seconds.

    Raises:
        AcquisitionError: If the current never crosses the mid level.
    """
    mid = 0.5 * (i_low_a + i_high_a)
    smoothed = moving_average(i_a, _smooth_samples(t, 0.5e-6))
    above = smoothed > mid
    changes = np.nonzero(np.diff(above))[0]
    if len(changes) == 0:
        raise AcquisitionError(
            f"load current never crosses its mid level ({mid:.3f} A): no step in this capture"
        )
    k = int(changes[0])
    frac = (mid - smoothed[k]) / (smoothed[k + 1] - smoothed[k])
    return float(t[k] + frac * (t[k + 1] - t[k]))


def measure_di_dt(t: np.ndarray, i_a: np.ndarray, i_low_a: float, i_high_a: float) -> float:
    """Achieved 10%-90% current slew of the step, in A/s.

    The annexure requires recording this *measured* value, never the
    programmed slew. The floor on achievable di/dt is the 2380 itself: its
    minimum rise time is around 20 us and its low current range caps the slew
    at 0.25 A/us, so the load's own dynamic response sets the edge rate.
    Harness inductance adds to that but is not the dominant term.

    Raises:
        AcquisitionError: If the 10% or 90% level is never crossed.
    """
    delta = i_high_a - i_low_a
    lo = i_low_a + 0.1 * delta
    hi = i_low_a + 0.9 * delta
    smoothed = moving_average(i_a, _smooth_samples(t, 0.2e-6))
    rising = float(np.mean(smoothed[: len(smoothed) // 10])) < (i_low_a + 0.5 * delta)

    def crossing(level: float, direction_up: bool) -> float:
        above = smoothed > level
        changes = np.nonzero(np.diff(above))[0]
        wanted = [k for k in changes if bool(above[k + 1]) == direction_up]
        if not wanted:
            raise AcquisitionError(f"load current never crosses {level:.3f} A")
        k = wanted[0]
        frac = (level - smoothed[k]) / (smoothed[k + 1] - smoothed[k])
        return float(t[k] + frac * (t[k + 1] - t[k]))

    t_lo = crossing(lo, rising)
    t_hi = crossing(hi, rising)
    if t_hi == t_lo:
        raise AcquisitionError("degenerate current edge: 10% and 90% at the same sample")
    return abs(0.8 * delta / (t_hi - t_lo))


def analyse_step(
    t: np.ndarray,
    v: np.ndarray,
    nominal_v: float,
    rising: bool,
    band_pct: float,
    edge_time_s: float = 0.0,
    smooth_s: float = _DEFAULT_SMOOTH_S,
    v_min_representable: float | None = None,
    v_max_representable: float | None = None,
) -> StepAnalysis:
    """Analyse the rail-under-test waveform of one step capture.

    See the module docstring for every definition used here.

    Args:
        t: Time axis in seconds.
        v: Rail voltage (AC-coupled captures are fine: all metrics are
            relative to baseline/steady-state, not absolute).
        nominal_v: Rail nominal, for percentage and band scaling.
        rising: True for a load increase (undershoot), False for a decrease.
        band_pct: Recovery band half-width as a percentage of nominal.
        edge_time_s: Step edge from :func:`find_edge_time`.
        smooth_s: Smoothing window for peak/recovery detection.
        v_min_representable: Scope range floor, for clip detection.
        v_max_representable: Scope range ceiling, for clip detection.

    Raises:
        AcquisitionError: If the capture has no usable pre/post windows.
    """
    pre_mask = t < edge_time_s
    post_mask = t >= edge_time_s
    if int(np.sum(pre_mask)) < 10 or int(np.sum(post_mask)) < 10:
        raise AcquisitionError(
            f"capture window does not bracket the step edge at {edge_time_s:.2e} s"
        )

    smooth_n = _smooth_samples(t, smooth_s)
    smoothed = moving_average(v, smooth_n)
    baseline = _tail_mean(_trim_edge_leakage(smoothed[pre_mask], smooth_n), _BASELINE_FRACTION)
    steady = _tail_mean(smoothed[post_mask], _STEADY_FRACTION)
    post = smoothed[post_mask]
    t_post = t[post_mask]

    if rising:
        kind = "undershoot"
        peak = baseline - float(np.min(post))
    else:
        kind = "overshoot"
        peak = float(np.max(post)) - baseline
    peak = max(peak, 0.0)

    band = band_pct / 100.0 * nominal_v
    outside = np.abs(post - steady) > band
    outside_idx = np.nonzero(outside)[0]
    recovery = 0.0 if len(outside_idx) == 0 else float(t_post[outside_idx[-1]] - edge_time_s)

    ring_freq, ring_zeta = _estimate_ringing(t_post - edge_time_s, post - steady)

    return StepAnalysis(
        kind=kind,
        baseline_v=baseline,
        steady_state_v=steady,
        peak_deviation_v=peak,
        peak_deviation_pct_nominal=100.0 * peak / nominal_v,
        recovery_time_s=recovery,
        ringing_freq_hz=ring_freq,
        ringing_zeta=ring_zeta,
        clipped=is_clipped(v, v_min_representable, v_max_representable),
    )


def analyse_input_sag(
    t: np.ndarray,
    v_input: np.ndarray,
    rising: bool,
    edge_time_s: float = 0.0,
    smooth_s: float = _DEFAULT_SMOOTH_S,
    v_min_representable: float | None = None,
    v_max_representable: float | None = None,
) -> SagAnalysis:
    """Peak dip of the input node (CH2) during the step.

    For a load decrease the input node bumps upward instead; the magnitude
    of that excursion is reported the same way so the CSV schema is uniform.
    """
    pre_mask = t < edge_time_s
    post_mask = t >= edge_time_s
    if int(np.sum(pre_mask)) < 10 or int(np.sum(post_mask)) < 10:
        raise AcquisitionError("input-sag capture does not bracket the step edge")
    smooth_n = _smooth_samples(t, smooth_s)
    smoothed = moving_average(v_input, smooth_n)
    baseline = _tail_mean(_trim_edge_leakage(smoothed[pre_mask], smooth_n), _BASELINE_FRACTION)
    post = smoothed[post_mask]
    sag = baseline - float(np.min(post)) if rising else float(np.max(post)) - baseline
    return SagAnalysis(
        baseline_v=baseline,
        sag_v=max(sag, 0.0),
        clipped=is_clipped(v_input, v_min_representable, v_max_representable),
    )


def pgood_deasserted(v_pgood: np.ndarray, logic_threshold_v: float = 1.5) -> bool:
    """True if PGood (CH4) dropped below the logic threshold at any sample."""
    return bool(np.min(v_pgood) < logic_threshold_v)


def _estimate_ringing(t_from_edge: np.ndarray, residual: np.ndarray) -> tuple[float, float]:
    """Ring frequency and damping ratio from the post-step residual.

    Method: a Schmitt-trigger state machine with hysteresis at the
    significance threshold — the state flips only when the residual exceeds
    the *opposite* threshold, so noise dithering around zero cannot
    double-count crossings (a plain sign-change detector reads 2x the true
    frequency on noisy data). Frequency comes from the mean interval between
    state flips (one flip per half period); damping from the logarithmic
    decrement of the per-lobe peak amplitudes,
    zeta = delta / sqrt(4 pi^2 + delta^2).

    Returns:
        (freq_hz, zeta), or NaNs where there is no usable ring — a heavily
        damped or noise-dominated response. NaN is the honest answer there;
        downstream statistics ignore NaNs. Frequency requires at least three
        flips (two full half-period intervals); zeta at least three lobes.
    """
    noise_floor = float(np.std(residual[-max(10, len(residual) // 5) :]))
    threshold = max(3.0 * noise_floor, 0.08 * float(np.max(np.abs(residual))))

    state = np.where(residual > threshold, 1, np.where(residual < -threshold, -1, 0))
    significant = np.nonzero(state)[0]
    if len(significant) < 4:
        return (math.nan, math.nan)
    states = state[significant]
    change_positions = np.nonzero(np.diff(states) != 0)[0]
    flips = significant[change_positions + 1]
    if len(flips) < 3:
        return (math.nan, math.nan)

    # The true zero crossing lies between the last sample of the old state
    # and the first sample of the new one; interpolate it so the threshold
    # delay (which grows as the ring decays) does not bias the frequency.
    prevs = significant[change_positions]
    r_prev = residual[prevs]
    r_flip = residual[flips]
    t_prev = t_from_edge[prevs]
    t_flip = t_from_edge[flips]
    flip_times = t_prev - r_prev * (t_flip - t_prev) / (r_flip - r_prev)

    # Keep only the leading run of consistent half-periods. Two distinct
    # corruptions end the usable ring: an isolated noise excursion long after
    # decay (a huge gap), and a lobe that dipped below the threshold so two
    # half-periods merged into one doubled gap. Both are >= ~2x the true
    # half-period, so anything beyond 1.6x the running median terminates the
    # ring; if fewer than two consistent intervals remain there is no
    # trustworthy frequency and NaN is the honest answer.
    gaps = np.diff(flip_times)
    accepted = [float(gaps[0])]
    for gap in gaps[1:]:
        if gap > 1.6 * float(np.median(accepted)):
            break
        accepted.append(float(gap))
    if len(accepted) < 2:
        return (math.nan, math.nan)
    flips = flips[: len(accepted) + 1]
    freq = 1.0 / (2.0 * float(np.mean(accepted)))

    # One lobe per inter-flip segment (plus the leading lobe).
    bounds = np.concatenate(([significant[0]], flips, [flips[-1]]))
    peaks = []
    for a, b in zip(bounds[:-1], bounds[1:], strict=True):
        if b > a:
            peaks.append(float(np.max(np.abs(residual[a:b]))))
    peaks_arr = np.array([p for p in peaks if p > 0.0])
    if len(peaks_arr) < 3:
        return (freq, math.nan)
    # ln(peak_k) declines by delta/2 per half period.
    slope = float(np.polyfit(np.arange(len(peaks_arr)), np.log(peaks_arr), 1)[0])
    delta = -2.0 * slope
    if delta <= 0.0:
        return (freq, math.nan)
    zeta = delta / math.sqrt(4.0 * math.pi**2 + delta**2)
    return (freq, zeta)
