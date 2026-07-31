"""Keithley 2230-30-1 triple-output DC supply driver.

Every SCPI string used by this driver is defined below as a named constant
with a confidence note. References are to the *Keithley Series 2220/2230/2231
Multiple Output Power Supplies Reference Manual* (doc. 071-3305-xx),
"SCPI command reference" chapter. Commands marked UNVERIFIED follow the
documented command tree but their exact syntax has not been checked against
an instrument; the simulated transport accepts the same strings so the code
path is exercised regardless.
"""

from __future__ import annotations

from .base import Transport, VisaInstrument

# Channel select. High confidence: INSTrument:NSELect is standard SCPI and
# appears in the 2230 manual ("INSTrument subsystem"). INST:SEL CH<n> is the
# equivalent mnemonic form.
_CMD_SELECT_CHANNEL = "INST:NSEL {channel}"

# Setpoints for the *selected* channel. High confidence on the pattern
# (SOURce subsystem); the full forms are SOUR:VOLT[:LEV][:IMM][:AMPL].
_CMD_SET_VOLTAGE = "SOUR:VOLT {volts:.4f}"
_CMD_SET_CURRENT_LIMIT = "SOUR:CURR {amps:.4f}"

# Output enables. UNVERIFIED - check against manual: the 2230 distinguishes
# the per-channel enable (CHANnel:OUTPut, acts on the selected channel) from
# the master enable (OUTPut[:STATe]); some firmware also offers OUTP:ENAB.
_CMD_CHANNEL_OUTPUT = "CHAN:OUTP {state}"
_CMD_MASTER_OUTPUT = "OUTP {state}"

# Readback for the selected channel. High confidence (MEASure subsystem).
_QRY_MEASURE_VOLTAGE = "MEAS:VOLT?"
_QRY_MEASURE_CURRENT = "MEAS:CURR?"


class Psu2230(VisaInstrument):
    """Driver for the 2230-30-1 (CH1/CH2: 30 V / 1.5 A, CH3: 6 V / 5 A)."""

    def __init__(self, transport: Transport) -> None:
        """Wrap an open transport."""
        super().__init__(transport, "psu2230")

    def select_channel(self, channel: int) -> None:
        """Make ``channel`` (1-3) the target of subsequent commands.

        Raises:
            ValueError: For a channel outside 1-3.
        """
        if channel not in (1, 2, 3):
            raise ValueError(f"2230-30-1 has channels 1-3, got {channel}")
        self.write(_CMD_SELECT_CHANNEL.format(channel=channel))

    def configure_channel(self, channel: int, volts: float, current_limit_a: float) -> None:
        """Set a channel's current limit and then its voltage.

        The current limit is deliberately written *before* the voltage so the
        output can never be enabled with the limit still at a stale value —
        one of the runner's safety rules, enforced at the driver level too.
        """
        self.select_channel(channel)
        self.write(_CMD_SET_CURRENT_LIMIT.format(amps=current_limit_a))
        self.write(_CMD_SET_VOLTAGE.format(volts=volts))

    def set_voltage(self, channel: int, volts: float) -> None:
        """Program the voltage setpoint of a channel."""
        self.select_channel(channel)
        self.write(_CMD_SET_VOLTAGE.format(volts=volts))

    def channel_output(self, channel: int, on: bool) -> None:
        """Enable or disable one channel's output."""
        self.select_channel(channel)
        self.write(_CMD_CHANNEL_OUTPUT.format(state="ON" if on else "OFF"))

    def master_output(self, on: bool) -> None:
        """Enable or disable the master output."""
        self.write(_CMD_MASTER_OUTPUT.format(state="ON" if on else "OFF"))

    def measure_voltage(self, channel: int) -> float:
        """Measured output voltage of a channel."""
        self.select_channel(channel)
        return self.query_float(_QRY_MEASURE_VOLTAGE)

    def measure_current(self, channel: int) -> float:
        """Measured output current of a channel."""
        self.select_channel(channel)
        return self.query_float(_QRY_MEASURE_CURRENT)
