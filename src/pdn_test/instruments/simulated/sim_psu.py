"""Simulated Keithley 2230-30-1 triple-output supply."""

from __future__ import annotations

import re

from .sim_base import NUM, Handler, SimTransport, as_bool


class SimPsu2230(SimTransport):
    """Emulates the subset of the 2230-30-1 grammar the driver uses."""

    idn_string = "Keithley Instruments, 2230-30-1, 9010001, 1.16-1.04 (simulated)"

    def reset(self) -> None:
        """All outputs off, settings to power-on-ish defaults."""
        bench = self.bench
        bench.psu_master_output = False
        for state in bench.psu_channels.values():
            state.volt_set = 0.0
            state.curr_limit = 0.1
            state.output = False
        bench.log_event("psu:reset")

    def grammar(self) -> list[tuple[str, Handler]]:
        """2230-30-1 command subset."""
        return [
            (r"INST:NSEL ([123])", self._select),
            (r"INST:SEL CH([123])", self._select),
            (rf"SOUR:VOLT ({NUM})", self._voltage),
            (rf"SOUR:CURR ({NUM})", self._current),
            (r"CHAN:OUTP (ON|OFF|1|0)", self._channel_output),
            (r"OUTP (ON|OFF|1|0)", self._master_output),
            (r"MEAS:VOLT\?", self._measure_voltage),
            (r"MEAS:CURR\?", self._measure_current),
        ]

    # ------------------------------------------------------------------

    def _selected(self):
        return self.bench.psu_channels[self.bench.psu_selected]

    def _select(self, m: re.Match[str]) -> None:
        self.bench.psu_selected = int(m.group(1))

    def _voltage(self, m: re.Match[str]) -> None:
        self._selected().volt_set = float(m.group(1))

    def _current(self, m: re.Match[str]) -> None:
        self._selected().curr_limit = float(m.group(1))

    def _channel_output(self, m: re.Match[str]) -> None:
        on = as_bool(m.group(1))
        self._selected().output = on
        self.bench.log_event(f"psu:ch{self.bench.psu_selected}:output:{'on' if on else 'off'}")

    def _master_output(self, m: re.Match[str]) -> None:
        on = as_bool(m.group(1))
        self.bench.psu_master_output = on
        self.bench.log_event(f"psu:master_output:{'on' if on else 'off'}")

    def _measure_voltage(self, m: re.Match[str]) -> str:
        state = self._selected()
        live = state.output and self.bench.psu_master_output
        # Small readback error and load droop through the harness.
        value = state.volt_set - 0.004 if live else 0.0
        return f"{value + self.bench.rng.normal(0.0, 1e-3):.6f}"

    def _measure_current(self, m: re.Match[str]) -> str:
        if self.bench.psu_selected != self.bench.config.instruments.psu.channel:
            return f"{abs(self.bench.rng.normal(0.0, 1e-4)):.6f}"
        return f"{self.bench.psu_measured_current() + self.bench.rng.normal(0.0, 2e-3):.6f}"
