"""Keysight DSOX6004A (InfiniiVision 6000 X) oscilloscope driver.

References are to the *Keysight InfiniiVision 6000 X-Series Oscilloscopes
Programmer's Guide*. This is the standard InfiniiVision command set, so
confidence is high throughout; the only annotation worth carrying is on
:DIGitize's blocking behaviour and multi-source form.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..exceptions import AcquisitionError
from .base import Transport, VisaInstrument, parse_ieee_block

# Vertical (CHANnel subsystem). High confidence.
_CMD_CHANNEL_SCALE = ":CHANnel{n}:SCALe {volts_per_div:.6g}"
_CMD_CHANNEL_OFFSET = ":CHANnel{n}:OFFSet {volts:.6g}"
_CMD_CHANNEL_COUPLING = ":CHANnel{n}:COUPling {mode}"
# 20 MHz hardware bandwidth limit. High confidence.
# The 1 MOhm input offers exactly two hardware bandwidth settings, 20 MHz and
# 200 MHz; there is no 100 MHz option. BWLimit ON selects 20 MHz, OFF leaves
# the channel at full bandwidth.
_CMD_CHANNEL_BWLIMIT = ":CHANnel{n}:BWLimit {state}"
_CMD_CHANNEL_DISPLAY = ":CHANnel{n}:DISPlay ON"

# Horizontal (TIMebase subsystem). High confidence.
_CMD_TIMEBASE_SCALE = ":TIMebase:SCALe {seconds_per_div:.6e}"
_CMD_TIMEBASE_POSITION = ":TIMebase:POSition {seconds:.6e}"

# Trigger (TRIGger subsystem). High confidence.
_CMD_TRIGGER_MODE_EDGE = ":TRIGger:MODE EDGE"
_CMD_TRIGGER_EDGE_SOURCE = ":TRIGger:EDGE:SOURce CHANnel{n}"
_CMD_TRIGGER_EDGE_LEVEL = ":TRIGger:EDGE:LEVel {volts:.6g}"
_CMD_TRIGGER_EDGE_SLOPE = ":TRIGger:EDGE:SLOPe {slope}"

# Acquisition. High confidence. :DIGitize blocks until the acquisition
# completes and stops the scope; the multi-source comma form is per the
# Programmer's Guide (verify the exact separator against your firmware).
_CMD_ACQUIRE_TYPE = ":ACQuire:TYPE {mode}"
_CMD_DIGITIZE = ":DIGitize {sources}"

# Waveform readout (WAVeform subsystem). High confidence.
_CMD_WAVEFORM_SOURCE = ":WAVeform:SOURce CHANnel{n}"
_CMD_WAVEFORM_FORMAT_BYTE = ":WAVeform:FORMat BYTE"
_CMD_WAVEFORM_POINTS_RAW = ":WAVeform:POINts:MODE RAW"
_QRY_WAVEFORM_PREAMBLE = ":WAVeform:PREamble?"
_QRY_WAVEFORM_DATA = ":WAVeform:DATA?"

# Built-in measurement. High confidence.
_QRY_MEASURE_VPP = ":MEASure:VPP? CHANnel{n}"

_PREAMBLE_FIELDS = 10


@dataclass(frozen=True)
class Waveform:
    """One channel readout, scaled to volts against time.

    Attributes:
        t: Time axis in seconds (trigger at t = 0).
        v: Sample values in volts.
        v_min_representable: Lowest voltage the 8-bit range could encode.
        v_max_representable: Highest voltage the 8-bit range could encode.
            Together these let the analysis detect clipped captures.
    """

    t: np.ndarray
    v: np.ndarray
    v_min_representable: float
    v_max_representable: float


class ScopeDsox6004a(VisaInstrument):
    """Driver for the DSOX6004A 4-channel oscilloscope."""

    def __init__(self, transport: Transport) -> None:
        """Wrap an open transport."""
        super().__init__(transport, "dsox6004a")

    def configure_channel(
        self,
        channel: int,
        scale_v_per_div: float,
        offset_v: float = 0.0,
        coupling: str = "DC",
        bw_limit_20mhz: bool = False,
    ) -> None:
        """Set up one analog channel.

        Args:
            channel: 1-4.
            scale_v_per_div: Vertical scale.
            offset_v: Vertical offset.
            coupling: "AC" or "DC".
            bw_limit_20mhz: Engage the 20 MHz bandwidth limit.

        Raises:
            ValueError: For a bad channel or coupling mode.
        """
        if channel not in (1, 2, 3, 4):
            raise ValueError(f"DSOX6004A has channels 1-4, got {channel}")
        if coupling not in ("AC", "DC"):
            raise ValueError(f"coupling must be AC or DC, got {coupling!r}")
        self.write(_CMD_CHANNEL_DISPLAY.format(n=channel))
        self.write(_CMD_CHANNEL_SCALE.format(n=channel, volts_per_div=scale_v_per_div))
        self.write(_CMD_CHANNEL_OFFSET.format(n=channel, volts=offset_v))
        self.write(_CMD_CHANNEL_COUPLING.format(n=channel, mode=coupling))
        self.write(_CMD_CHANNEL_BWLIMIT.format(n=channel, state="ON" if bw_limit_20mhz else "OFF"))

    def set_bw_limit(self, channel: int, on: bool) -> None:
        """Toggle the 20 MHz bandwidth limit on one channel."""
        self.write(_CMD_CHANNEL_BWLIMIT.format(n=channel, state="ON" if on else "OFF"))

    def set_timebase(self, scale_s_per_div: float, position_s: float) -> None:
        """Set horizontal scale and delay (trigger-to-reference time)."""
        self.write(_CMD_TIMEBASE_SCALE.format(seconds_per_div=scale_s_per_div))
        self.write(_CMD_TIMEBASE_POSITION.format(seconds=position_s))

    def set_edge_trigger(self, channel: int, level_v: float, rising: bool) -> None:
        """Arm an edge trigger on a channel."""
        self.write(_CMD_TRIGGER_MODE_EDGE)
        self.write(_CMD_TRIGGER_EDGE_SOURCE.format(n=channel))
        self.write(_CMD_TRIGGER_EDGE_LEVEL.format(volts=level_v))
        self.write(_CMD_TRIGGER_EDGE_SLOPE.format(slope="POSitive" if rising else "NEGative"))

    def set_acquire_type(self, mode: str = "NORMal") -> None:
        """Set acquisition mode (NORMal, AVERage, HRESolution)."""
        if mode not in ("NORMal", "AVERage", "HRESolution"):
            raise ValueError(f"unsupported acquire type {mode!r}")
        self.write(_CMD_ACQUIRE_TYPE.format(mode=mode))

    def digitize(self, *channels: int) -> None:
        """Run one blocking acquisition of the given channels."""
        sources = ",".join(f"CHANnel{n}" for n in channels)
        self.write(_CMD_DIGITIZE.format(sources=sources))

    def get_waveform(self, channel: int) -> Waveform:
        """Read one channel of the last acquisition, scaled to volts.

        Uses BYTE format with the preamble's ten comma-separated fields
        (format, type, points, count, xinc, xorig, xref, yinc, yorig, yref)
        to reconstruct time and voltage axes.

        Raises:
            AcquisitionError: On a malformed preamble or short data block.
        """
        self.write(_CMD_WAVEFORM_SOURCE.format(n=channel))
        self.write(_CMD_WAVEFORM_FORMAT_BYTE)
        self.write(_CMD_WAVEFORM_POINTS_RAW)

        preamble = self.query(_QRY_WAVEFORM_PREAMBLE)
        fields = preamble.split(",")
        if len(fields) != _PREAMBLE_FIELDS:
            raise AcquisitionError(
                f"scope preamble has {len(fields)} fields, expected {_PREAMBLE_FIELDS}: "
                f"{preamble!r}"
            )
        try:
            points = int(float(fields[2]))
            x_inc, x_orig, x_ref = (float(fields[i]) for i in (4, 5, 6))
            y_inc, y_orig, y_ref = (float(fields[i]) for i in (7, 8, 9))
        except ValueError as exc:
            raise AcquisitionError(f"unparseable scope preamble {preamble!r}") from exc

        payload = parse_ieee_block(self.query_raw(_QRY_WAVEFORM_DATA))
        raw = np.frombuffer(payload, dtype=np.uint8)
        if len(raw) != points:
            raise AcquisitionError(f"scope returned {len(raw)} samples, preamble promised {points}")
        t = (np.arange(points) - x_ref) * x_inc + x_orig
        v = (raw.astype(np.float64) - y_ref) * y_inc + y_orig
        return Waveform(
            t=t,
            v=v,
            v_min_representable=(0 - y_ref) * y_inc + y_orig,
            v_max_representable=(255 - y_ref) * y_inc + y_orig,
        )

    def measure_vpp(self, channel: int) -> float:
        """On-scope peak-to-peak measurement of a channel."""
        return self.query_float(_QRY_MEASURE_VPP.format(n=channel))
