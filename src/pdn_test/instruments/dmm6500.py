"""Keithley DMM6500 6.5-digit multimeter driver.

References are to the *Keithley DMM6500 Reference Manual*, SCPI command set
chapter. High confidence throughout except the averaging-filter count, which
follows the standard SENSe:AVERage tree but is tagged for verification.

Note on 4-wire: the DMM6500 has no true 4-wire DC *voltage* function — 4-wire
applies to resistance only. The rail setpoint check here is therefore
inherently a 2-wire measurement, and lead drop must be managed by probing at
the sense point rather than by a sense-lead setting that does not exist.
"""

from __future__ import annotations

from .base import Transport, VisaInstrument

# Function select. High confidence; the quotes are required.
_CMD_FUNCTION_DCV = ':SENSe:FUNCtion "VOLTage:DC"'

# DCV configuration. High confidence.
_CMD_DCV_RANGE = ":SENSe:VOLTage:DC:RANGe {volts:.6g}"
_CMD_DCV_NPLC = ":SENSe:VOLTage:DC:NPLCycles {nplc:.4g}"

# Averaging filter. UNVERIFIED - check against manual: the COUNt mnemonic and
# whether REPeat vs MOVing must be selected explicitly.
_CMD_DCV_AVERAGE_STATE = ":SENSe:VOLTage:DC:AVERage:STATe {state}"
_CMD_DCV_AVERAGE_COUNT = ":SENSe:VOLTage:DC:AVERage:COUNt {count}"

# Trigger-and-read. High confidence.
_QRY_READ = ":READ?"


class Dmm6500(VisaInstrument):
    """Driver for the DMM6500."""

    def __init__(self, transport: Transport) -> None:
        """Wrap an open transport."""
        super().__init__(transport, "dmm6500")

    def configure_dc_voltage(
        self, range_v: float, nplc: float, average_count: int | None = None
    ) -> None:
        """Set up a DC voltage measurement.

        Args:
            range_v: Fixed measurement range in volts (no autorange: a fixed
                range keeps the accuracy spec, and the uncertainty budget,
                well defined).
            nplc: Integration time in power-line cycles.
            average_count: Enable the averaging filter with this count;
                None leaves averaging off.
        """
        self.write(_CMD_FUNCTION_DCV)
        self.write(_CMD_DCV_RANGE.format(volts=range_v))
        self.write(_CMD_DCV_NPLC.format(nplc=nplc))
        if average_count is None:
            self.write(_CMD_DCV_AVERAGE_STATE.format(state="OFF"))
        else:
            self.write(_CMD_DCV_AVERAGE_COUNT.format(count=average_count))
            self.write(_CMD_DCV_AVERAGE_STATE.format(state="ON"))

    def read(self) -> float:
        """Trigger one measurement and return it."""
        return self.query_float(_QRY_READ)
