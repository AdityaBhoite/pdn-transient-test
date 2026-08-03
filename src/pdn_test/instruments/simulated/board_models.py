"""Virtual DUT boards: the physics behind the simulated instruments.

Two boards are modelled:

``golden``
    All rails at nominal, transient response well inside limits, small
    run-to-run variation.

``sn017``
    Passes DC and ripple, but intermittently fails the +3V3 load transient.
    The mechanism is physical, not a scripted counter: the local input
    decoupling at the +3V3 converter's input pins is degraded, so the +3V6
    node *at that converter* sags hard when the load steps. The converter
    needs V_out + I * R_do(max) = 3.285 + 2.0 * 0.120 = 3.525 V of input —
    85 mV below the nominal 3.610 V. When the sag (which varies capture to
    capture) eats through that headroom, the output is ceiling-limited to
    V_in - I * R_do and the undershoot becomes excessive. Roughly 3 captures
    in 10 cross the limit at nominal line; low line is markedly worse, which
    is exactly failure mode F5's signature. The +3V6 sag measured on CH2
    exceeds its 85 mV criterion on essentially every step — the dual capture
    turns an intermittent symptom into a deterministic diagnosis.

What this does and does not establish
    The 137 mV/A input sag coefficient is a fitted parameter. It was chosen to
    reproduce the reported failure rate of roughly 3 captures in 10, on a model
    that was given a degraded input node as an input assumption. This run
    therefore demonstrates that a degraded input node reproduces the observed
    symptom, and that the CH2 measurement discriminates input starvation from
    poor converter response. It does not establish that the real SN-017's input
    node is degraded. That conclusion was an input to the simulation, not an
    output of it.

Deliberately not modelled (see README "Known limitations"): device
current-limit foldback, thermal drift, PGood start-up behaviour, and
switching-frequency jitter.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ...exceptions import ConfigError

# Nominal intermediate-rail voltage; the input node for 1V8/3V3/2V5.
_V3V6_NOMINAL = 3.610
# Reflection of downstream load current into +3V6: V_out / (V_in * eta),
# eta = 0.90 for the bucks; the 2V5 LDO passes current 1:1. These mirror the
# coefficients in config/rails.yaml because they describe the same physics.
_REFLECTION = {"3V6": 1.0, "2V5": 1.0, "1V8": 0.556, "3V3": 1.014}
# Minimum +5V_Reg input for the PDN to be considered up (U19 UVLO region).
_MIN_LINE_V = 4.0

_PGOOD_HIGH_V = 3.3
_PGOOD_THRESHOLD_FRAC = 0.92
_PGOOD_DEGLITCH_S = 12e-6


@dataclass(frozen=True)
class RailModel:
    """Physical parameters of one regulator output.

    Attributes:
        nominal_v: Target output voltage.
        load_reg_ohm: DC output impedance (droop per amp).
        line_reg_v_per_v: DC shift per volt of +5V_Reg deviation from 5.00 V.
        sw_freq_hz: Switching frequency; None for the LDO.
        ripple_floor_mvpp: Triangle ripple amplitude at zero load.
        ripple_mvpp_per_a: Ripple amplitude growth with load current.
        spike_mvpp: HF switching-spike amplitude (visible at full bandwidth
            and short sample intervals only).
        ring_freq_hz: Ringing frequency of the load-step response.
        ring_zeta: Damping ratio of that response.
        undershoot_mv_per_a: Peak load-step deviation per amp of step.
        input_sag_mv_per_a: Peak dip of this rail's *input node* per amp of
            reflected step current — the local input decoupling quality.
        input_sag_sigma_rel: Run-to-run relative sigma of the sag amplitude.
        dropout_r_ohm: Effective dropout resistance. The output cannot exceed
            V_in - I * R_do; None disables the ceiling (ample headroom).
    """

    nominal_v: float
    load_reg_ohm: float
    line_reg_v_per_v: float
    sw_freq_hz: float | None
    ripple_floor_mvpp: float
    ripple_mvpp_per_a: float
    spike_mvpp: float
    ring_freq_hz: float
    ring_zeta: float
    undershoot_mv_per_a: float
    input_sag_mv_per_a: float
    input_sag_sigma_rel: float
    dropout_r_ohm: float | None


@dataclass(frozen=True)
class TransientChannels:
    """One synthesised load-step event, aligned on a common time axis."""

    t: np.ndarray
    v_rail: np.ndarray
    v_input: np.ndarray
    i_load: np.ndarray
    v_pgood: np.ndarray


_GOLDEN_RAILS: dict[str, RailModel] = {
    "3V6": RailModel(
        nominal_v=3.610,
        load_reg_ohm=0.008,
        line_reg_v_per_v=0.004,
        sw_freq_hz=1.0e6,
        ripple_floor_mvpp=8.0,
        ripple_mvpp_per_a=6.0,
        spike_mvpp=12.0,
        ring_freq_hz=30e3,
        ring_zeta=0.35,
        undershoot_mv_per_a=60.0,
        input_sag_mv_per_a=8.0,  # +5V_Reg node, PSU-backed: stiff
        input_sag_sigma_rel=0.10,
        dropout_r_ohm=None,
    ),
    "1V8": RailModel(
        nominal_v=1.800,
        load_reg_ohm=0.005,
        line_reg_v_per_v=0.0005,
        sw_freq_hz=4.0e6,
        ripple_floor_mvpp=5.0,
        ripple_mvpp_per_a=4.0,
        spike_mvpp=15.0,
        ring_freq_hz=150e3,
        ring_zeta=0.30,
        undershoot_mv_per_a=25.0,
        input_sag_mv_per_a=18.0,
        input_sag_sigma_rel=0.10,
        dropout_r_ohm=None,  # 1.8 V from 3.6 V: duty headroom is ample
    ),
    "3V3": RailModel(
        nominal_v=3.285,
        load_reg_ohm=0.006,
        line_reg_v_per_v=0.0005,
        sw_freq_hz=4.0e6,
        ripple_floor_mvpp=5.0,
        ripple_mvpp_per_a=4.0,
        spike_mvpp=15.0,
        ring_freq_hz=120e3,
        ring_zeta=0.30,
        undershoot_mv_per_a=35.0,
        input_sag_mv_per_a=18.0,
        input_sag_sigma_rel=0.10,
        # F5: TPSM82822 near 100% duty behaves as V_out = V_in - I * R_do,
        # R_do = 120 mOhm maximum per the annexure.
        dropout_r_ohm=0.120,
    ),
    "2V5": RailModel(
        nominal_v=2.493,
        load_reg_ohm=0.010,
        line_reg_v_per_v=0.0005,
        sw_freq_hz=None,
        ripple_floor_mvpp=3.0,
        ripple_mvpp_per_a=1.0,
        spike_mvpp=0.0,
        ring_freq_hz=80e3,
        ring_zeta=0.50,
        undershoot_mv_per_a=50.0,
        input_sag_mv_per_a=18.0,
        input_sag_sigma_rel=0.10,
        dropout_r_ohm=0.200,  # TPS7A4501 ~0.3 V dropout at 1.5 A; never binds here
    ),
}

# sn017 differs from golden in two numbers, both on the +3V3 rail and both
# describing one defect: the local input decoupling at that converter's input
# pins is degraded.
#
#   input_sag_mv_per_a    18.0 -> 137.0  (7.6x)  how hard the input node sags
#                                                per amp of reflected step
#   input_sag_sigma_rel   0.10 -> 0.11           capture-to-capture spread of
#                                                that sag amplitude
#
# The sigma moved because the two were fitted together, not because a second
# thing is wrong: the amplitude sets how deep the sag goes, the spread sets how
# often it crosses the 85 mV headroom, and the pair was chosen to land on the
# reported failure rate (see the fitted-parameter note in the module
# docstring). One physical defect, two coefficients of one distribution.
#
# Everything else is identical to golden — undershoot_mv_per_a, dropout_r_ohm,
# the ringing signature, and the +3V6 rail's own direct-step response — which
# is why the board passes every other test.
_SN017_RAILS: dict[str, RailModel] = {
    **_GOLDEN_RAILS,
    "3V3": RailModel(
        **{
            **_GOLDEN_RAILS["3V3"].__dict__,
            "input_sag_mv_per_a": 137.0,
            "input_sag_sigma_rel": 0.11,
        }
    ),
}

_BOARDS: dict[str, tuple[str, dict[str, RailModel]]] = {
    "golden": ("Golden reference board - all rails nominal", _GOLDEN_RAILS),
    "sn017": (
        "Board SN017 - degraded +3V3 local input decoupling (intermittent "
        "+3V3 transient failure, F5/F11 signature)",
        _SN017_RAILS,
    ),
}


def available_boards() -> tuple[str, ...]:
    """Names accepted by :func:`make_board`."""
    return tuple(_BOARDS)


def make_board(name: str, serial: str, seed: int | None) -> VirtualBoard:
    """Instantiate a virtual board by name.

    Args:
        name: One of :func:`available_boards`.
        serial: Serial number recorded in provenance.
        seed: RNG seed for reproducible runs; None for entropy seeding.

    Raises:
        ConfigError: For an unknown board name.
    """
    try:
        description, rails = _BOARDS[name]
    except KeyError as exc:
        raise ConfigError(f"unknown board model '{name}'; available: {available_boards()}") from exc
    return VirtualBoard(name, description, serial, rails, np.random.default_rng(seed))


def _one_pole(x: np.ndarray, dt: float, tau: float) -> np.ndarray:
    """First-order low-pass filter, y' = (x - y) / tau, y[0] = x[0]."""
    alpha = dt / (tau + dt)
    y = np.empty_like(x)
    acc = float(x[0])
    for i in range(len(x)):
        acc += alpha * (float(x[i]) - acc)
        y[i] = acc
    return y


def _damped_sine(t_from_edge: np.ndarray, f_hz: float, zeta: float) -> np.ndarray:
    """Second-order step-response shape, normalised to a first-lobe peak of 1.

    Zero for t < 0. The sign of subsequent lobes alternates, which gives the
    physical post-undershoot ring.
    """
    wd = 2.0 * np.pi * f_hz
    wn = wd / np.sqrt(1.0 - zeta**2)
    tp = np.arctan2(np.sqrt(1.0 - zeta**2), zeta) / wd
    peak = np.exp(-zeta * wn * tp) * np.sin(wd * tp)
    shape = np.where(
        t_from_edge >= 0.0,
        np.exp(-zeta * wn * np.clip(t_from_edge, 0.0, None)) * np.sin(wd * t_from_edge),
        0.0,
    )
    return shape / peak


def _sag_shape(t_from_edge: np.ndarray, t_rise: float) -> np.ndarray:
    """Input-node sag shape (t/tr)*exp(1 - t/tr): fast dip, exponential tail."""
    tt = np.clip(t_from_edge, 0.0, None) / t_rise
    return np.where(t_from_edge >= 0.0, tt * np.exp(1.0 - tt), 0.0)


def _softmin(a: np.ndarray, b: np.ndarray, k: float) -> np.ndarray:
    """Smooth elementwise minimum with transition width ~k volts."""
    return -k * np.logaddexp(-a / k, -b / k)


class VirtualBoard:
    """Synthesises electrically plausible waveforms for one virtual DUT.

    All run-to-run variation is drawn from a single seeded generator, so a
    given (board, seed) pair reproduces the same run exactly.
    """

    def __init__(
        self,
        name: str,
        description: str,
        serial: str,
        rails: dict[str, RailModel],
        rng: np.random.Generator,
    ) -> None:
        """See :func:`make_board`."""
        self.name = name
        self.description = description
        self.serial = serial
        self.rails = rails
        self._rng = rng
        # Fixed per-board setpoint (trim) error, within +/-0.45% of nominal.
        self._trim_v = {
            rail: float(np.clip(rng.normal(0.0, 0.003), -0.0045, 0.0045)) * p.nominal_v
            for rail, p in rails.items()
        }

    # ------------------------------------------------------------------
    # DC behaviour
    # ------------------------------------------------------------------

    def reflected_input_current(self, loads_a: dict[str, float]) -> float:
        """Total current into +3V6 for a set of per-rail load currents."""
        return sum(_REFLECTION[rail] * i for rail, i in loads_a.items())

    def dc_voltage(self, rail: str, i_load_a: float, v_line: float) -> float:
        """Steady-state output voltage of a rail.

        Args:
            rail: Rail name.
            i_load_a: Load current on that rail.
            v_line: +5V_Reg input voltage; below UVLO everything reads 0.
        """
        if v_line < _MIN_LINE_V:
            return 0.0
        p = self.rails[rail]
        return (
            p.nominal_v
            + self._trim_v[rail]
            - p.load_reg_ohm * i_load_a
            + p.line_reg_v_per_v * (v_line - 5.0)
        )

    def input_dc_voltage(self, rail: str, loads_a: dict[str, float], v_line: float) -> float:
        """DC voltage of the node feeding ``rail`` (+3V6, or +5V_Reg for 3V6)."""
        if v_line < _MIN_LINE_V:
            return 0.0
        if rail == "3V6":
            return v_line - 0.02  # harness drop at the U19 input
        return self.dc_voltage("3V6", self.reflected_input_current(loads_a), v_line)

    # ------------------------------------------------------------------
    # Waveform building blocks
    # ------------------------------------------------------------------

    def _noise(self, n: int, sigma_v: float, dt: float) -> np.ndarray:
        """Band-limited gaussian noise (white noise through a short window)."""
        kernel = np.hanning(9)
        kernel /= np.sqrt(np.sum(kernel**2))
        return sigma_v * np.convolve(self._rng.normal(size=n), kernel, mode="same")

    def _ripple(
        self, p: RailModel, t: np.ndarray, i_load_a: np.ndarray | float, dt: float
    ) -> np.ndarray:
        """Switching ripple: triangle at f_sw plus HF edge spikes.

        Spikes are only synthesised when the sample interval can represent
        them (dt <= 20 ns); at transient-capture sample rates they are below
        the scope's effective resolution anyway.
        """
        if p.sw_freq_hz is None:
            return np.zeros_like(t)
        phase = self._rng.uniform()
        frac = (t * p.sw_freq_hz + phase) % 1.0
        triangle = 2.0 * np.abs(frac - 0.5) * 2.0 - 1.0
        vpp = (p.ripple_floor_mvpp + p.ripple_mvpp_per_a * np.asarray(i_load_a)) * 1e-3
        out = triangle * vpp / 2.0
        if p.spike_mvpp > 0.0 and dt <= 20e-9:
            tau = 15e-9
            period = 1.0 / p.sw_freq_hz
            first_edge = t[0] + (phase % 1.0) * period
            edges = np.arange(first_edge, t[-1], period / 2.0)
            amp = p.spike_mvpp * 1e-3 / 2.0
            for k, te in enumerate(edges):
                sign = 1.0 if k % 2 == 0 else -0.6
                mask = t >= te
                out[mask] += sign * amp * np.exp(-(t[mask] - te) / tau)
        return out

    # ------------------------------------------------------------------
    # Steady-state captures (DC checks and ripple measurements)
    # ------------------------------------------------------------------

    def steady_rail_waveform(
        self, rail: str, t: np.ndarray, i_load_a: float, v_line: float
    ) -> np.ndarray:
        """Rail output voltage over a window with a constant load."""
        p = self.rails[rail]
        dt = float(t[1] - t[0])
        dc = self.dc_voltage(rail, i_load_a, v_line)
        return dc + self._ripple(p, t, i_load_a, dt) + self._noise(len(t), 1.0e-3, dt)

    def steady_input_waveform(
        self, rail: str, t: np.ndarray, loads_a: dict[str, float], v_line: float
    ) -> np.ndarray:
        """Input-node voltage over a window with constant loads."""
        dt = float(t[1] - t[0])
        dc = self.input_dc_voltage(rail, loads_a, v_line)
        if rail == "3V6":
            return dc + self._noise(len(t), 1.5e-3, dt)
        return dc + self._ripple(self.rails["3V6"], t, 0.0, dt) + self._noise(len(t), 1.0e-3, dt)

    # ------------------------------------------------------------------
    # Load-transient event
    # ------------------------------------------------------------------

    def transient_event(
        self,
        rail: str,
        t: np.ndarray,
        i_low_a: float,
        i_high_a: float,
        rising: bool,
        slew_a_per_us: float,
        loads_a: dict[str, float],
        v_line: float,
    ) -> TransientChannels:
        """Synthesise one load-step event on ``rail``.

        Args:
            rail: Rail under test.
            t: Time axis with the trigger (current mid-crossing) at t = 0.
            i_low_a: Transient low level.
            i_high_a: Transient high level.
            rising: True for the load-increase edge, False for the decrease.
            slew_a_per_us: Achieved current slew, already limited by the
                load's own dynamic response (2380 minimum rise time ~20 us,
                0.25 A/us cap on the low current range) plus the harness.
            loads_a: Static currents on the *other* rails.
            v_line: +5V_Reg voltage.

        Returns:
            The four annexure channels on the common time axis.
        """
        p = self.rails[rail]
        dt = float(t[1] - t[0])
        n = len(t)
        d_i = i_high_a - i_low_a
        i_start, i_end = (i_low_a, i_high_a) if rising else (i_high_a, i_low_a)

        # Load current: linear ramp centred on t = 0 (the trigger point).
        ramp_s = max(d_i / (slew_a_per_us * 1e6), 2.0 * dt)
        frac = np.clip((t + ramp_s / 2.0) / ramp_s, 0.0, 1.0)
        i_load = i_start + (i_end - i_start) * frac

        # DC operating point tracks the (loop-filtered) load current.
        tau_track = 3.0 / (2.0 * np.pi * p.ring_freq_hz)
        i_slow = _one_pole(i_load, dt, tau_track)
        v_dc = (
            p.nominal_v
            + self._trim_v[rail]
            - p.load_reg_ohm * i_slow
            + p.line_reg_v_per_v * (v_line - 5.0)
        )

        # Converter's own transient response: damped-sine deviation whose
        # amplitude grows with step size and (mildly) with achieved di/dt.
        slew_mult = 0.6 + 0.4 * min(1.0, slew_a_per_us / 0.5)
        u_peak = (
            p.undershoot_mv_per_a * 1e-3 * d_i * slew_mult * (1.0 + self._rng.normal(0.0, 0.04))
        )
        deviation = _damped_sine(t, p.ring_freq_hz, p.ring_zeta) * u_peak
        v_reg = v_dc - deviation if rising else v_dc + deviation
        v_reg = v_reg + self._ripple(p, t, i_load, dt)

        # Input node: DC level minus the local decoupling sag. The sag scales
        # with the *reflected* step current and worsens at low line, where
        # U19 has the least duty headroom (F5's signature).
        loads_other = {r: a for r, a in loads_a.items() if r != rail}
        v_in_dc = self.input_dc_voltage(rail, {**loads_other, rail: float(i_start)}, v_line)
        if rail != "3V6":
            # The +3V6 DC level itself droops as the reflected current rises.
            v_in_dc = v_in_dc - self.rails["3V6"].load_reg_ohm * _REFLECTION[rail] * (
                i_slow - i_start
            )
        line_factor = 1.0 if rail == "3V6" else 1.0 + 0.55 * (5.0 - v_line)
        sag_peak = (
            p.input_sag_mv_per_a
            * 1e-3
            * _REFLECTION[rail]
            * d_i
            * line_factor
            * (1.0 + self._rng.normal(0.0, p.input_sag_sigma_rel))
        )
        sag = _sag_shape(t, t_rise=8e-6) * sag_peak
        # A load decrease bumps the input node up instead of dipping it.
        v_input = v_in_dc - sag if rising else v_in_dc + 0.8 * sag

        # Dropout ceiling: the output can never exceed V_in - I * R_do.
        if p.dropout_r_ohm is not None:
            ceiling = v_input - i_load * p.dropout_r_ohm
            v_rail = _softmin(v_reg, ceiling, k=0.004)
        else:
            v_rail = v_reg

        v_rail = v_rail + self._noise(n, 1.0e-3, dt)
        v_input = (
            v_input
            + (self._ripple(self.rails["3V6"], t, 0.0, dt) if rail != "3V6" else 0.0)
            + self._noise(n, 1.0e-3, dt)
        )
        i_load_meas = i_load + self._noise(n, 4.0e-3, dt)

        # PGood: comparator at 92% of nominal with a deglitch filter, as a
        # supervisor IC would implement it.
        threshold = _PGOOD_THRESHOLD_FRAC * p.nominal_v
        below = v_rail < threshold
        deglitch_n = max(1, int(round(_PGOOD_DEGLITCH_S / dt)))
        sustained = np.convolve(below.astype(float), np.ones(deglitch_n), mode="same")
        v_pgood = np.where(sustained >= deglitch_n, 0.0, _PGOOD_HIGH_V)
        v_pgood = v_pgood + self._noise(n, 2.0e-3, dt)

        return TransientChannels(
            t=t, v_rail=v_rail, v_input=v_input, i_load=i_load_meas, v_pgood=v_pgood
        )
