"""Simulated Keithley 2380-series electronic load."""

from __future__ import annotations

import re

import numpy as np

from .sim_base import NUM, Handler, SimTransport, as_bool

_MAX_SLEW_A_PER_US = 2.5
_MIN_SLEW_A_PER_US = 0.001


class SimEload2380(SimTransport):
    """Emulates the subset of the 2380 grammar the driver uses.

    The dynamic/transient commands mirror the driver's UNVERIFIED strings so
    that the code path is exercised end to end; if the real syntax turns out
    to differ, only the driver constants and these regexes change.
    """

    idn_string = "KEITHLEY INSTRUMENTS INC.,MODEL 2380-120-60,8020001,1.02 (simulated)"

    def reset(self) -> None:
        """Input off, level zero, transient disabled."""
        bench = self.bench
        bench.eload_input = False
        bench.eload_function = "CURR"
        bench.eload_level_a = 0.0
        bench.eload_slew_a_per_us = 0.5
        bench.eload_transient.enabled = False
        bench.log_event("eload:reset")

    def grammar(self) -> list[tuple[str, Handler]]:
        """2380 command subset."""
        return [
            (r"SOUR:FUNC CURR", self._func_curr),
            (rf"SOUR:CURR:LEV:IMM ({NUM})", self._level),
            (rf"SOUR:CURR:SLEW ({NUM}|MAX|MIN)", self._slew),
            (r"INP (ON|OFF|1|0)", self._input),
            (r"SOUR:CURR:TRAN:MODE (CONT|PULS|TOGG)", self._tran_mode),
            (rf"SOUR:CURR:TRAN:ALEV ({NUM})", self._tran_alev),
            (rf"SOUR:CURR:TRAN:BLEV ({NUM})", self._tran_blev),
            (rf"SOUR:CURR:TRAN:AWID ({NUM})", self._tran_awid),
            (rf"SOUR:CURR:TRAN:BWID ({NUM})", self._tran_bwid),
            (r"SOUR:CURR:TRAN:STAT (ON|OFF|1|0)", self._tran_state),
            (r"MEAS:VOLT\?", self._measure_voltage),
            (r"MEAS:CURR\?", self._measure_current),
        ]

    # ------------------------------------------------------------------

    def _func_curr(self, m: re.Match[str]) -> None:
        self.bench.eload_function = "CURR"

    def _level(self, m: re.Match[str]) -> None:
        self.bench.eload_level_a = float(m.group(1))

    def _slew(self, m: re.Match[str]) -> None:
        token = m.group(1)
        if token == "MAX":
            self.bench.eload_slew_a_per_us = _MAX_SLEW_A_PER_US
        elif token == "MIN":
            self.bench.eload_slew_a_per_us = _MIN_SLEW_A_PER_US
        else:
            self.bench.eload_slew_a_per_us = float(token)

    def _input(self, m: re.Match[str]) -> None:
        on = as_bool(m.group(1))
        self.bench.eload_input = on
        self.bench.log_event(f"eload:input:{'on' if on else 'off'}")

    def _tran_mode(self, m: re.Match[str]) -> None:
        self.bench.eload_transient.mode = m.group(1)

    def _tran_alev(self, m: re.Match[str]) -> None:
        self.bench.eload_transient.a_level_a = float(m.group(1))

    def _tran_blev(self, m: re.Match[str]) -> None:
        self.bench.eload_transient.b_level_a = float(m.group(1))

    def _tran_awid(self, m: re.Match[str]) -> None:
        self.bench.eload_transient.a_width_s = float(m.group(1))

    def _tran_bwid(self, m: re.Match[str]) -> None:
        self.bench.eload_transient.b_width_s = float(m.group(1))

    def _tran_state(self, m: re.Match[str]) -> None:
        on = as_bool(m.group(1))
        self.bench.eload_transient.enabled = on
        self.bench.log_event(f"eload:transient:{'on' if on else 'off'}")

    def _measure_voltage(self, m: re.Match[str]) -> str:
        bench = self.bench
        if bench.eload_rail is None:
            return "0.000000"
        i_load = bench.rail_currents()[bench.eload_rail]
        value = bench.board.dc_voltage(bench.eload_rail, i_load, bench.v_line())
        return f"{value + bench.rng.normal(0.0, 5e-4):.6f}"

    def _measure_current(self, m: re.Match[str]) -> str:
        bench = self.bench
        value = bench.eload_level_a if (bench.eload_input and bench.eload_rail) else 0.0
        return f"{value + np.abs(bench.rng.normal(0.0, 2e-4)):.6f}"
