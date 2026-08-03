"""Keithley 2380-series electronic load driver.

References are to the *Keithley 2380 Series DC Electronic Load User Manual*,
SCPI command chapter. The static CC-mode commands follow the documented
SOURce tree with reasonable confidence; the whole dynamic/transient block is
tagged UNVERIFIED because the exact mnemonics (ALEV/BLEV/AWID/BWID) were
taken from the test specification, not read out of the manual. The simulated
transport speaks the identical strings, so a future syntax correction is a
constants-only change verified by the existing tests.
"""

from __future__ import annotations

from .base import Transport, VisaInstrument

# Static constant-current mode. Medium-high confidence (SOURce subsystem).
_CMD_FUNCTION_CURRENT = "SOUR:FUNC CURR"
_CMD_CURRENT_LEVEL = "SOUR:CURR:LEV:IMM {amps:.4f}"

# UNVERIFIED - check against manual: slew units are assumed A/us and the
# MAX/MIN mnemonics are assumed accepted, per common Keithley practice.
_CMD_CURRENT_SLEW = "SOUR:CURR:SLEW {value}"

# Input enable. High confidence (INPut subsystem; loads use INPut, not OUTPut).
_CMD_INPUT = "INP {state}"

# Readback. High confidence (MEASure subsystem).
_QRY_MEASURE_VOLTAGE = "MEAS:VOLT?"
_QRY_MEASURE_CURRENT = "MEAS:CURR?"

# Dynamic (transient) mode - UNVERIFIED - check against manual, all of it:
# continuous A/B toggling at the programmed widths, levels in amps, widths in
# seconds. Verify especially whether width or frequency+duty is the native
# parameterisation on the 2380.
_CMD_TRANSIENT_MODE_CONT = "SOUR:CURR:TRAN:MODE CONT"
_CMD_TRANSIENT_A_LEVEL = "SOUR:CURR:TRAN:ALEV {amps:.4f}"
_CMD_TRANSIENT_B_LEVEL = "SOUR:CURR:TRAN:BLEV {amps:.4f}"
_CMD_TRANSIENT_A_WIDTH = "SOUR:CURR:TRAN:AWID {seconds:.6e}"
_CMD_TRANSIENT_B_WIDTH = "SOUR:CURR:TRAN:BWID {seconds:.6e}"
_CMD_TRANSIENT_STATE = "SOUR:CURR:TRAN:STAT {state}"


class Eload2380(VisaInstrument):
    """Driver for the 2380-series DC electronic load."""

    def __init__(self, transport: Transport) -> None:
        """Wrap an open transport."""
        super().__init__(transport, "eload2380")

    def set_function_current(self) -> None:
        """Select constant-current mode."""
        self.write(_CMD_FUNCTION_CURRENT)

    def set_level(self, amps: float) -> None:
        """Program the static CC level."""
        self.write(_CMD_CURRENT_LEVEL.format(amps=amps))

    def set_slew(self, a_per_us: float) -> None:
        """Program the current slew rate in A/us. UNVERIFIED units."""
        self.write(_CMD_CURRENT_SLEW.format(value=f"{a_per_us:.4f}"))

    def set_slew_max(self) -> None:
        """Program the maximum slew rate.

        MAX is a request, not a guarantee. The 2380's own minimum rise time is
        around 20 us, and on its low current range the slew is capped at
        0.25 A/us, so the instrument's dynamic response — not the fixture — is
        the floor on achievable di/dt. The annexure therefore requires the
        *achieved* di/dt to be measured from the CH3 waveform and recorded,
        never the programmed value.
        """
        self.write(_CMD_CURRENT_SLEW.format(value="MAX"))

    def input_on(self) -> None:
        """Enable the load input."""
        self.write(_CMD_INPUT.format(state="ON"))

    def input_off(self) -> None:
        """Disable the load input."""
        self.write(_CMD_INPUT.format(state="OFF"))

    def configure_transient(
        self, low_a: float, high_a: float, rep_rate_hz: float, duty: float
    ) -> None:
        """Set up continuous A/B transient stepping.

        Args:
            low_a: A (low) level in amps.
            high_a: B (high) level in amps.
            rep_rate_hz: Repetition rate of the full A+B cycle.
            duty: Fraction of the period spent at the high level.
        """
        period = 1.0 / rep_rate_hz
        self.write(_CMD_TRANSIENT_MODE_CONT)
        self.write(_CMD_TRANSIENT_A_LEVEL.format(amps=low_a))
        self.write(_CMD_TRANSIENT_B_LEVEL.format(amps=high_a))
        self.write(_CMD_TRANSIENT_A_WIDTH.format(seconds=period * (1.0 - duty)))
        self.write(_CMD_TRANSIENT_B_WIDTH.format(seconds=period * duty))

    def transient_on(self) -> None:
        """Start transient stepping."""
        self.write(_CMD_TRANSIENT_STATE.format(state="ON"))

    def transient_off(self) -> None:
        """Stop transient stepping (the input stays at the static level)."""
        self.write(_CMD_TRANSIENT_STATE.format(state="OFF"))

    def measure_voltage(self) -> float:
        """Voltage at the load terminals."""
        return self.query_float(_QRY_MEASURE_VOLTAGE)

    def measure_current(self) -> float:
        """Current drawn by the load."""
        return self.query_float(_QRY_MEASURE_CURRENT)
