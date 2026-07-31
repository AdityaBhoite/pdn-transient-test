"""Simulated Keysight DSOX6004A oscilloscope.

Acquisition physics lives in :class:`~.bench.SimBench`; this file implements
the InfiniiVision grammar, 8-bit quantisation, the ten-field preamble and
IEEE 488.2 block data — so the real driver's waveform-parsing code runs
byte-for-byte identically against simulation and hardware.
"""

from __future__ import annotations

import re

import numpy as np

from ...exceptions import AcquisitionError
from .sim_base import NUM, Handler, SimTransport

_ADC_LEVELS = 256
_Y_REF = 128


class SimScopeDSOX6004A(SimTransport):
    """Emulates the InfiniiVision command subset the driver uses."""

    idn_string = "KEYSIGHT TECHNOLOGIES,DSO-X 6004A,MY00000000,07.50 (simulated)"

    def reset(self) -> None:
        """Default vertical/timebase/trigger state."""
        bench = self.bench
        for state in bench.scope_channels.values():
            state.scale_v_per_div = 1.0
            state.offset_v = 0.0
            state.coupling = "DC"
            state.bw_limit = False
        bench.scope_timebase_scale = 1e-3
        bench.scope_timebase_position = 0.0
        bench.scope_trigger.source_ch = 1
        bench.scope_trigger.level_v = 0.0
        bench.scope_trigger.slope = "POS"
        bench.scope_acq_type = "NORM"
        bench.scope_wave_source = 1
        bench.last_capture = None

    def grammar(self) -> list[tuple[str, Handler]]:
        """InfiniiVision command subset (long and short forms)."""
        chan = r":CHAN(?:NEL)?([1-4])"
        return [
            (rf"{chan}:SCAL(?:E)? ({NUM})", self._ch_scale),
            (rf"{chan}:OFFS(?:ET)? ({NUM})", self._ch_offset),
            (rf"{chan}:COUP(?:LING)? (AC|DC)", self._ch_coupling),
            (rf"{chan}:BWL(?:IMIT)? (ON|OFF|1|0)", self._ch_bwlimit),
            (rf"{chan}:DISP(?:LAY)? (ON|OFF|1|0)", self._ch_display),
            (rf":TIM(?:EBASE)?:SCAL(?:E)? ({NUM})", self._tb_scale),
            (rf":TIM(?:EBASE)?:POS(?:ITION)? ({NUM})", self._tb_position),
            (r":TRIG(?:GER)?:MODE EDGE", self._trig_mode),
            (r":TRIG(?:GER)?:EDGE:SOUR(?:CE)? CHAN(?:NEL)?([1-4])", self._trig_source),
            (rf":TRIG(?:GER)?:EDGE:LEV(?:EL)? ({NUM})", self._trig_level),
            (r":TRIG(?:GER)?:EDGE:SLOP(?:E)? (POS(?:ITIVE)?|NEG(?:ATIVE)?)", self._trig_slope),
            (r":ACQ(?:UIRE)?:TYPE (NORM(?:AL)?|AVER(?:AGE)?|HRES(?:OLUTION)?)", self._acq_type),
            (r":DIG(?:ITIZE)?(?: [A-Z0-9,]+)?", self._digitize),
            (r":SING(?:LE)?", self._digitize),
            (r":WAV(?:EFORM)?:SOUR(?:CE)? CHAN(?:NEL)?([1-4])", self._wave_source),
            (r":WAV(?:EFORM)?:FORM(?:AT)? BYTE", self._noop),
            (r":WAV(?:EFORM)?:POIN(?:TS)?:MODE RAW", self._noop),
            (r":WAV(?:EFORM)?:PRE(?:AMBLE)?\?", self._preamble),
            (r":WAV(?:EFORM)?:DATA\?", self._data_ascii_guard),
            (r":MEAS(?:URE)?:VPP\? CHAN(?:NEL)?([1-4])", self._vpp),
        ]

    # ------------------------------------------------------------------
    # Settings handlers
    # ------------------------------------------------------------------

    def _ch(self, m: re.Match[str]):
        return self.bench.scope_channels[int(m.group(1))]

    def _ch_scale(self, m: re.Match[str]) -> None:
        self._ch(m).scale_v_per_div = float(m.group(2))

    def _ch_offset(self, m: re.Match[str]) -> None:
        self._ch(m).offset_v = float(m.group(2))

    def _ch_coupling(self, m: re.Match[str]) -> None:
        self._ch(m).coupling = m.group(2)

    def _ch_bwlimit(self, m: re.Match[str]) -> None:
        self._ch(m).bw_limit = m.group(2) in ("ON", "1")

    def _ch_display(self, m: re.Match[str]) -> None:
        return None

    def _tb_scale(self, m: re.Match[str]) -> None:
        self.bench.scope_timebase_scale = float(m.group(1))

    def _tb_position(self, m: re.Match[str]) -> None:
        self.bench.scope_timebase_position = float(m.group(1))

    def _trig_mode(self, m: re.Match[str]) -> None:
        self.bench.scope_trigger.mode = "EDGE"

    def _trig_source(self, m: re.Match[str]) -> None:
        self.bench.scope_trigger.source_ch = int(m.group(1))

    def _trig_level(self, m: re.Match[str]) -> None:
        self.bench.scope_trigger.level_v = float(m.group(1))

    def _trig_slope(self, m: re.Match[str]) -> None:
        self.bench.scope_trigger.slope = "POS" if m.group(1).startswith("POS") else "NEG"

    def _acq_type(self, m: re.Match[str]) -> None:
        self.bench.scope_acq_type = m.group(1)[:4]

    def _wave_source(self, m: re.Match[str]) -> None:
        self.bench.scope_wave_source = int(m.group(1))

    def _noop(self, m: re.Match[str]) -> None:
        return None

    # ------------------------------------------------------------------
    # Acquisition and readout
    # ------------------------------------------------------------------

    def _digitize(self, m: re.Match[str]) -> None:
        self.bench.acquire()

    def _current_wave(self, channel: int) -> tuple[np.ndarray, np.ndarray]:
        """(time axis, analog waveform) of the last capture for a channel."""
        capture = self.bench.last_capture
        if capture is None:
            raise AcquisitionError("scope: waveform requested before any acquisition")
        if channel not in capture.channels:
            raise AcquisitionError(f"scope: CH{channel} was not part of the acquisition")
        return capture.t, capture.channels[channel]

    def _quantise(self, channel: int) -> np.ndarray:
        """8-bit conversion using the channel's scale and offset."""
        _, wave = self._current_wave(channel)
        state = self.bench.scope_channels[channel]
        yinc = state.scale_v_per_div * 8.0 / _ADC_LEVELS
        adc = np.round((wave - state.offset_v) / yinc) + _Y_REF
        return np.clip(adc, 0, _ADC_LEVELS - 1).astype(np.uint8)

    def _preamble(self, m: re.Match[str]) -> str:
        source = self.bench.scope_wave_source
        t, _ = self._current_wave(source)
        state = self.bench.scope_channels[source]
        xinc = float(t[1] - t[0])
        xorig = float(t[0])
        yinc = state.scale_v_per_div * 8.0 / _ADC_LEVELS
        # format=0 (BYTE), type=0 (NORMal), count=1, xref=0, yref=128
        return (
            f"+0,+0,+{len(t)},+1,{xinc:.8E},{xorig:.8E},+0,"
            f"{yinc:.8E},{state.offset_v:.8E},+{_Y_REF}"
        )

    def _data_ascii_guard(self, m: re.Match[str]) -> str:
        raise AcquisitionError("scope: :WAVeform:DATA? must be read as raw bytes (use query_raw)")

    def query_raw(self, command: str) -> bytes:
        """Return IEEE 488.2 block data for ``:WAVeform:DATA?``."""
        cmd = " ".join(command.strip().upper().split())
        if re.fullmatch(r":WAV(?:EFORM)?:DATA\?", cmd):
            payload = self._quantise(self.bench.scope_wave_source).tobytes()
            header = f"#8{len(payload):08d}".encode("ascii")
            return header + payload + b"\n"
        return super().query_raw(command)

    def _vpp(self, m: re.Match[str]) -> str:
        channel = int(m.group(1))
        adc = self._quantise(channel)
        state = self.bench.scope_channels[channel]
        yinc = state.scale_v_per_div * 8.0 / _ADC_LEVELS
        return f"{float(adc.max() - adc.min()) * yinc:.6E}"
