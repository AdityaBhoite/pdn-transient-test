"""Shared state of the simulated bench.

The four simulated transports (PSU, e-load, scope, DMM) are thin SCPI parsers
that read and mutate one :class:`SimBench`. The bench owns the virtual board,
the cabling state (which rail the e-load and probes are on — on real hardware
an operator action), and the acquisition logic that turns scope settings plus
board physics into analog channel waveforms.

Every state change that matters for safety ordering (output enables, input
enables, transient state) is appended to :attr:`SimBench.event_log`, which is
what the safety-interlock tests assert against.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np

from ...config import TestConfig
from ...exceptions import AcquisitionError
from .board_models import VirtualBoard, _one_pole

_LOG = logging.getLogger("pdn_test.instruments.simulated.bench")

N_POINTS = 5000
_SCOPE_BW_LIMIT_HZ = 20e6
# Achievable current slew at the DUT through the load harness. Cable
# inductance dominates: ~1 uH/m develops ~1 V per A/us against the 2380's
# programming, so the achieved edge is far below the programmed maximum.
_CABLE_SLEW_LIMIT_A_PER_US = 0.35
_ELOAD_MAX_SLEW_A_PER_US = 2.5


@dataclass
class PsuChannelState:
    """One 2230-30-1 output channel."""

    volt_set: float = 0.0
    curr_limit: float = 0.1
    output: bool = False


@dataclass
class ScopeChannelState:
    """One DSOX6004A analog channel."""

    scale_v_per_div: float = 1.0
    offset_v: float = 0.0
    coupling: str = "DC"
    bw_limit: bool = False


@dataclass
class ScopeTriggerState:
    """Edge trigger settings."""

    mode: str = "EDGE"
    source_ch: int = 1
    level_v: float = 0.0
    slope: str = "POS"


@dataclass
class EloadTransientState:
    """2380 dynamic (transient) mode settings."""

    mode: str = "CONT"
    a_level_a: float = 0.0
    b_level_a: float = 0.0
    a_width_s: float = 5e-3
    b_width_s: float = 5e-3
    enabled: bool = False


@dataclass
class Capture:
    """Last acquisition: analog per-channel waveforms on a common time axis."""

    t: np.ndarray
    channels: dict[int, np.ndarray] = field(default_factory=dict)


class SimBench:
    """State container and physics glue for one simulated test station."""

    def __init__(self, board: VirtualBoard, config: TestConfig, seed: int | None) -> None:
        """Build a bench around a virtual board.

        Args:
            board: The virtual DUT.
            config: Full test configuration (statics, channel map, gains).
            seed: Seed for bench-level randomness (slew jitter), independent
                of the board's own generator.
        """
        self.board = board
        self.config = config
        self.rng = np.random.default_rng(None if seed is None else seed + 1)
        self.event_log: list[str] = []

        self.static_loads_a = {rail: cfg.static_load_a for rail, cfg in config.rails.rails.items()}
        self.monitor_v_per_a = config.instruments.scope.current_monitor_v_per_a
        self._channel_roles = config.instruments.scope.channels

        # PSU
        self.psu_channels = {n: PsuChannelState() for n in (1, 2, 3)}
        self.psu_selected = 1
        self.psu_master_output = False

        # E-load
        self.eload_rail: str | None = None
        self.eload_function = "CURR"
        self.eload_level_a = 0.0
        self.eload_slew_a_per_us = 0.5
        self.eload_input = False
        self.eload_transient = EloadTransientState()

        # DMM
        self.dmm_rail: str | None = None
        self.dmm_function = "VOLT:DC"
        self.dmm_range_v = 10.0
        self.dmm_nplc = 1.0
        self.dmm_average_on = False
        self.dmm_average_count = 1

        # Scope
        self.scope_channels = {n: ScopeChannelState() for n in (1, 2, 3, 4)}
        self.scope_timebase_scale = 1e-3
        self.scope_timebase_position = 0.0
        self.scope_trigger = ScopeTriggerState()
        self.scope_acq_type = "NORM"
        self.scope_wave_source = 1
        self.probe_map: dict[int, tuple[str, str]] = {}
        self.last_capture: Capture | None = None

    # ------------------------------------------------------------------
    # Bookkeeping
    # ------------------------------------------------------------------

    def log_event(self, event: str) -> None:
        """Record a safety-relevant state change."""
        self.event_log.append(event)
        _LOG.debug("bench event: %s", event)

    def connect_rail(self, rail: str) -> None:
        """Simulated operator action: move e-load, probes and DMM to a rail.

        The rail's fixture static-load jumper is opened at the same time (the
        e-load replaces it), matching the wiring procedure in the README.
        """
        if rail not in self.board.rails:
            raise AcquisitionError(f"cannot connect to unknown rail {rail!r}")
        self.eload_rail = rail
        self.dmm_rail = rail
        roles = self._channel_roles
        self.probe_map = {
            roles["rail"]: ("rail", rail),
            roles["vin"]: ("input", rail),
            roles["current"]: ("current", rail),
            roles["pgood"]: ("pgood", rail),
        }
        self.log_event(f"operator:connect:{rail}")

    # ------------------------------------------------------------------
    # Electrical state
    # ------------------------------------------------------------------

    def v_line(self) -> float:
        """+5V_Reg voltage as the DUT sees it."""
        ch = self.psu_channels[self.config.instruments.psu.channel]
        if self.psu_master_output and ch.output:
            return ch.volt_set
        return 0.0

    def rail_currents(self) -> dict[str, float]:
        """Present per-rail load currents: fixture statics + e-load level."""
        currents = dict(self.static_loads_a)
        if self.eload_rail is not None:
            # The rail under test carries the e-load, not its static jumper.
            currents[self.eload_rail] = self.eload_level_a if self.eload_input else 0.0
        return currents

    def psu_measured_current(self) -> float:
        """Input current from the +5V_Reg supply, via U19 at ~90% efficiency."""
        v_line = self.v_line()
        if v_line <= 0.0:
            return 0.0
        i_3v6 = self.board.reflected_input_current(self.rail_currents())
        return (3.610 * i_3v6) / (0.90 * v_line)

    def dmm_read(self) -> float:
        """DC voltage of the rail the DMM is cabled to, with NPLC-scaled noise."""
        if self.dmm_rail is None:
            raise AcquisitionError("DMM is not connected to any rail")
        i_load = self.rail_currents()[self.dmm_rail]
        value = self.board.dc_voltage(self.dmm_rail, i_load, self.v_line())
        sigma = 30e-6 / np.sqrt(self.dmm_nplc)
        if self.dmm_average_on and self.dmm_average_count > 1:
            sigma /= np.sqrt(self.dmm_average_count)
        return float(value + self.rng.normal(0.0, sigma))

    # ------------------------------------------------------------------
    # Acquisition
    # ------------------------------------------------------------------

    def acquire(self) -> None:
        """Run one acquisition using the current scope and stimulus state.

        Raises:
            AcquisitionError: If the configured trigger could never fire —
                the simulated equivalent of a :DIGitize timeout.
        """
        window = 10.0 * self.scope_timebase_scale
        dt = window / N_POINTS
        t = (self.scope_timebase_position - window / 2.0) + dt * np.arange(N_POINTS)

        trig_role = self.probe_map.get(self.scope_trigger.source_ch, ("", ""))[0]
        transient_running = (
            self.eload_transient.enabled and self.eload_input and self.eload_rail is not None
        )

        if transient_running and trig_role == "current":
            channels = self._acquire_transient(t)
        else:
            channels = self._acquire_steady(t)

        # Per-channel signal conditioning: AC coupling and bandwidth limit.
        for n, wave in channels.items():
            state = self.scope_channels[n]
            if state.coupling == "AC":
                wave = wave - float(np.mean(wave))
            if state.bw_limit:
                wave = _one_pole(wave, dt, 1.0 / (2.0 * np.pi * _SCOPE_BW_LIMIT_HZ))
            channels[n] = wave

        self._check_trigger(channels)
        self.last_capture = Capture(t=t, channels=channels)

    def _acquire_transient(self, t: np.ndarray) -> dict[int, np.ndarray]:
        """Synthesise one load-step event and route it to the probed channels."""
        assert self.eload_rail is not None
        tran = self.eload_transient
        i_low = min(tran.a_level_a, tran.b_level_a)
        i_high = max(tran.a_level_a, tran.b_level_a)
        rising = self.scope_trigger.slope == "POS"
        achieved_slew = min(
            self.eload_slew_a_per_us,
            _CABLE_SLEW_LIMIT_A_PER_US * (1.0 + self.rng.normal(0.0, 0.05)),
        )
        event = self.board.transient_event(
            rail=self.eload_rail,
            t=t,
            i_low_a=i_low,
            i_high_a=i_high,
            rising=rising,
            slew_a_per_us=achieved_slew,
            loads_a=self.static_loads_a,
            v_line=self.v_line(),
        )
        by_role = {
            "rail": event.v_rail,
            "input": event.v_input,
            "current": event.i_load * self.monitor_v_per_a,
            "pgood": event.v_pgood,
        }
        return {n: by_role[role] for n, (role, _) in self.probe_map.items()}

    def _acquire_steady(self, t: np.ndarray) -> dict[int, np.ndarray]:
        """Synthesise steady-state waveforms for whatever the probes touch."""
        loads = self.rail_currents()
        v_line = self.v_line()
        channels: dict[int, np.ndarray] = {}
        for n, (role, rail) in self.probe_map.items():
            if role == "rail":
                channels[n] = self.board.steady_rail_waveform(rail, t, loads[rail], v_line)
            elif role == "input":
                channels[n] = self.board.steady_input_waveform(rail, t, loads, v_line)
            elif role == "current":
                i_now = loads.get(rail, 0.0)
                noise = self.rng.normal(0.0, 4e-3, size=len(t))
                channels[n] = (i_now + noise) * self.monitor_v_per_a
            elif role == "pgood":
                dc = self.board.dc_voltage(rail, loads[rail], v_line)
                ok = dc > 0.92 * self.board.rails[rail].nominal_v
                channels[n] = np.full(len(t), 3.3 if ok else 0.0) + self.rng.normal(
                    0.0, 2e-3, size=len(t)
                )
        if not channels:
            raise AcquisitionError("no probes connected: call connect_rail() first")
        return channels

    def _check_trigger(self, channels: dict[int, np.ndarray]) -> None:
        """The simulated :DIGitize times out if the edge can never occur."""
        source = self.scope_trigger.source_ch
        wave = channels.get(source)
        if wave is None:
            raise AcquisitionError(f"trigger source CH{source} is not connected to any signal")
        level = self.scope_trigger.level_v
        if not (float(np.min(wave)) < level < float(np.max(wave))):
            raise AcquisitionError(
                f"digitize timed out: CH{source} never crosses the "
                f"{level:.3f} V trigger level "
                f"(waveform spans {np.min(wave):.3f}..{np.max(wave):.3f} V)"
            )
