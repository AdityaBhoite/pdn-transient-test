"""Simulated Keithley DMM6500 6.5-digit multimeter."""

from __future__ import annotations

import re

from .sim_base import NUM, Handler, SimTransport


class SimDmm6500(SimTransport):
    """Emulates the DMM6500 command subset the driver uses."""

    idn_string = "KEITHLEY INSTRUMENTS,MODEL DMM6500,04000001,1.7.12b (simulated)"

    def reset(self) -> None:
        """DCV, autorange-ish defaults."""
        bench = self.bench
        bench.dmm_function = "VOLT:DC"
        bench.dmm_range_v = 10.0
        bench.dmm_nplc = 1.0
        bench.dmm_average_on = False
        bench.dmm_average_count = 1

    def grammar(self) -> list[tuple[str, Handler]]:
        """DMM6500 command subset."""
        return [
            (r':SENS(?:E)?:FUNC(?:TION)? "VOLT(?:AGE)?:DC"', self._func),
            (rf":SENS(?:E)?:VOLT(?:AGE)?:DC:RANG(?:E)? ({NUM})", self._range),
            (rf":SENS(?:E)?:VOLT(?:AGE)?:DC:NPLC(?:YCLES)? ({NUM})", self._nplc),
            (r":SENS(?:E)?:VOLT(?:AGE)?:DC:AVER(?:AGE)?:STAT(?:E)? (ON|OFF|1|0)", self._avg_state),
            (rf":SENS(?:E)?:VOLT(?:AGE)?:DC:AVER(?:AGE)?:COUN(?:T)? ({NUM})", self._avg_count),
            (r":READ\?", self._read),
        ]

    # ------------------------------------------------------------------

    def _func(self, m: re.Match[str]) -> None:
        self.bench.dmm_function = "VOLT:DC"

    def _range(self, m: re.Match[str]) -> None:
        self.bench.dmm_range_v = float(m.group(1))

    def _nplc(self, m: re.Match[str]) -> None:
        self.bench.dmm_nplc = float(m.group(1))

    def _avg_state(self, m: re.Match[str]) -> None:
        self.bench.dmm_average_on = m.group(1) in ("ON", "1")

    def _avg_count(self, m: re.Match[str]) -> None:
        self.bench.dmm_average_count = int(float(m.group(1)))

    def _read(self, m: re.Match[str]) -> str:
        return f"{self.bench.dmm_read():.8E}"
