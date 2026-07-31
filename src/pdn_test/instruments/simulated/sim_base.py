"""Base class for the SCPI-emulating simulated transports.

Each simulated instrument implements the same :class:`~..base.Transport`
protocol as :class:`~..base.VisaTransport`, but parses the SCPI strings itself
and acts on the shared :class:`~.bench.SimBench`. The real drivers therefore
run unmodified — every command they emit, including the UNVERIFIED ones, is
exercised against a grammar in these files, and an unrecognised command lands
in a SCPI-style error queue exactly as it would on hardware.
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .bench import SimBench

# SCPI-ish float (the drivers only emit plain/exponent decimal forms).
NUM = r"[-+]?\d*\.?\d+(?:[E][-+]?\d+)?"

Handler = Callable[[re.Match[str]], str | None]


def as_bool(token: str) -> bool:
    """Interpret an ON/OFF/1/0 argument."""
    return token.strip() in ("ON", "1")


class SimTransport:
    """SCPI parser over the shared bench; subclasses supply the grammar."""

    idn_string = "SIMULATED,GENERIC,0,0"

    def __init__(self, bench: SimBench) -> None:
        """Attach to the shared bench state."""
        self.bench = bench
        self._errors: deque[str] = deque(maxlen=16)
        self._handlers: list[tuple[re.Pattern[str], Handler]] = [
            (re.compile(pattern), handler) for pattern, handler in self.grammar()
        ]

    def grammar(self) -> list[tuple[str, Handler]]:
        """Return (regex, handler) pairs; matched against the uppercased command."""
        raise NotImplementedError

    def reset(self) -> None:
        """Hook for ``*RST``; subclasses restore their bench state defaults."""

    # ------------------------------------------------------------------
    # Transport protocol
    # ------------------------------------------------------------------

    def write(self, command: str) -> None:
        """Dispatch a command; responses to writes are discarded."""
        self._dispatch(command)

    def query(self, command: str) -> str:
        """Dispatch a query; a command with no response queues a SCPI error."""
        response = self._dispatch(command)
        if response is None:
            self._push_error(f'-420,"Query UNTERMINATED; {command}"')
            return ""
        return response

    def query_raw(self, command: str) -> bytes:
        """Raw-bytes query; only the scope overrides this for block data."""
        return self.query(command).encode("ascii")

    def close(self) -> None:
        """Nothing to release in simulation."""

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------

    def _push_error(self, entry: str) -> None:
        self._errors.append(entry)

    def _dispatch(self, command: str) -> str | None:
        cmd = " ".join(command.strip().upper().split())
        if cmd == "*IDN?":
            return self.idn_string
        if cmd == "*RST":
            self.reset()
            return None
        if cmd == "*CLS":
            self._errors.clear()
            return None
        if cmd == "*OPC?":
            return "1"
        if cmd in ("SYST:ERR?", "SYSTEM:ERROR?"):
            return self._errors.popleft() if self._errors else '0,"No error"'
        for pattern, handler in self._handlers:
            match = pattern.fullmatch(cmd)
            if match is not None:
                return handler(match)
        self._push_error(f'-113,"Undefined header; {command}"')
        return None
