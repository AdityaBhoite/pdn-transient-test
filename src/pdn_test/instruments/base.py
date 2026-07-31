"""Instrument base: transport abstraction, logged SCPI I/O, error drain.

Drivers (PSU2230, Eload2380, ...) contain the SCPI grammar and talk to a
:class:`Transport`. Two transports exist: :class:`VisaTransport` for real
hardware, and the SCPI-emulating simulated transports in
``pdn_test.instruments.simulated``. Because both speak the same strings, the
driver code path — including commands tagged UNVERIFIED — is exercised in full
by ``--simulate`` runs.
"""

from __future__ import annotations

import logging
from typing import Protocol

from ..exceptions import AcquisitionError, InstrumentError
from ..exceptions import ConnectionError as PdnConnectionError

# IEEE 488.2 common commands — high confidence, identical on all four
# instruments (2230-30-1, 2380, DSOX6004A, DMM6500).
CMD_IDN = "*IDN?"
CMD_RST = "*RST"
CMD_CLS = "*CLS"
CMD_OPC_QUERY = "*OPC?"
# SCPI error queue query — high confidence; present on all four instruments
# (see each manual's "SYSTem subsystem" section).
CMD_SYST_ERR = "SYST:ERR?"

_MAX_ERROR_DRAIN = 20


class Transport(Protocol):
    """Byte pipe an instrument driver talks through."""

    def write(self, command: str) -> None:
        """Send a command with no response expected."""
        ...

    def query(self, command: str) -> str:
        """Send a query and return the response as text."""
        ...

    def query_raw(self, command: str) -> bytes:
        """Send a query and return the raw response bytes (e.g. block data)."""
        ...

    def close(self) -> None:
        """Release the session."""
        ...


class VisaTransport:
    """pyvisa-backed transport.

    pyvisa is imported lazily so that machines without a VISA stack (every
    reviewer laptop, the CI runner) can import and simulate everything.
    """

    def __init__(self, resource: str, timeout_ms: int, backend: str = "") -> None:
        """Open a VISA session.

        Args:
            resource: VISA resource string, e.g. ``USB0::...::INSTR``.
            timeout_ms: I/O timeout in milliseconds.
            backend: pyvisa backend selector; empty string for the default.

        Raises:
            ConnectionError: If pyvisa is missing or the session cannot open.
        """
        try:
            import pyvisa
        except ImportError as exc:
            raise PdnConnectionError(
                "pyvisa is not installed - install with 'pip install .[hardware]' "
                "or run with --simulate"
            ) from exc
        try:
            rm = pyvisa.ResourceManager(backend) if backend else pyvisa.ResourceManager()
            self._session = rm.open_resource(resource)
            self._session.timeout = timeout_ms
        except Exception as exc:  # pyvisa raises backend-specific classes
            raise PdnConnectionError(f"cannot open VISA resource {resource}: {exc}") from exc
        self._resource = resource

    def write(self, command: str) -> None:
        """Send a command."""
        try:
            self._session.write(command)
        except Exception as exc:
            raise PdnConnectionError(f"write to {self._resource} failed: {exc}") from exc

    def query(self, command: str) -> str:
        """Send a query, return the text response."""
        try:
            return str(self._session.query(command))
        except Exception as exc:
            raise PdnConnectionError(f"query to {self._resource} failed: {exc}") from exc

    def query_raw(self, command: str) -> bytes:
        """Send a query, return raw bytes (for IEEE 488.2 block data)."""
        try:
            self._session.write(command)
            return bytes(self._session.read_raw())
        except Exception as exc:
            raise PdnConnectionError(f"raw query to {self._resource} failed: {exc}") from exc

    def close(self) -> None:
        """Close the VISA session."""
        try:
            self._session.close()
        except Exception as exc:
            raise PdnConnectionError(f"closing {self._resource} failed: {exc}") from exc


class VisaInstrument:
    """Common behaviour for every driver: logged I/O, ``*IDN?``, error drain."""

    def __init__(self, transport: Transport, name: str) -> None:
        """Wrap a transport.

        Args:
            transport: Open transport (VISA or simulated).
            name: Short instrument name used in log records.
        """
        self._transport = transport
        self._name = name
        self._log = logging.getLogger(f"pdn_test.instruments.{name}")

    @property
    def name(self) -> str:
        """Short instrument name."""
        return self._name

    def write(self, command: str) -> None:
        """Send a command, logging it at DEBUG."""
        self._log.debug("-> %s", command)
        self._transport.write(command)

    def query(self, command: str) -> str:
        """Send a query, logging both directions at DEBUG."""
        self._log.debug("-> %s", command)
        response = self._transport.query(command).strip()
        self._log.debug("<- %s", response)
        return response

    def query_raw(self, command: str) -> bytes:
        """Send a query returning raw bytes; length is logged at DEBUG."""
        self._log.debug("-> %s", command)
        response = self._transport.query_raw(command)
        self._log.debug("<- %d bytes", len(response))
        return response

    def query_float(self, command: str) -> float:
        """Query and parse a single float response.

        Raises:
            InstrumentError: If the response is not a number.
        """
        response = self.query(command)
        try:
            return float(response)
        except ValueError as exc:
            raise InstrumentError(
                f"{self._name}: expected a number for {command!r}, got {response!r}"
            ) from exc

    def idn(self) -> str:
        """Return the ``*IDN?`` identification string."""
        return self.query(CMD_IDN)

    def reset(self) -> None:
        """``*RST`` and ``*CLS``: known state, empty error queue."""
        self.write(CMD_RST)
        self.write(CMD_CLS)

    def check_errors(self) -> None:
        """Drain the SCPI error queue; raise if it was not empty.

        Raises:
            InstrumentError: Listing every queued error, or if the queue does
                not drain within a sane number of reads.
        """
        errors: list[str] = []
        for _ in range(_MAX_ERROR_DRAIN):
            response = self.query(CMD_SYST_ERR)
            code_text = response.split(",", 1)[0].strip()
            try:
                code = int(float(code_text))
            except ValueError as exc:
                raise InstrumentError(
                    f"{self._name}: unparseable error-queue response {response!r}"
                ) from exc
            if code == 0:
                break
            errors.append(response)
        else:
            raise InstrumentError(f"{self._name}: error queue did not drain: {errors}")
        if errors:
            raise InstrumentError(f"{self._name}: instrument reported errors: {errors}")

    def close(self) -> None:
        """Close the underlying transport."""
        self._log.debug("closing")
        self._transport.close()


def parse_ieee_block(data: bytes) -> bytes:
    """Extract the payload from an IEEE 488.2 definite-length block.

    Format: ``#<n><len...><payload>`` where ``<n>`` is the number of length
    digits. A trailing newline after the payload is tolerated.

    Args:
        data: Raw bytes as returned by the instrument.

    Returns:
        The payload bytes.

    Raises:
        AcquisitionError: If the header is malformed or the payload short.
    """
    if len(data) < 2 or data[:1] != b"#":
        raise AcquisitionError(f"not an IEEE 488.2 block (starts {data[:10]!r})")
    try:
        n_digits = int(data[1:2])
        length = int(data[2 : 2 + n_digits])
    except ValueError as exc:
        raise AcquisitionError(f"malformed block header {data[:12]!r}") from exc
    payload = data[2 + n_digits : 2 + n_digits + length]
    if len(payload) != length:
        raise AcquisitionError(f"block payload truncated: expected {length}, got {len(payload)}")
    return payload
