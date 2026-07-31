"""Instrument drivers and the station builder.

:func:`build_station` wires the four drivers to either real VISA transports
or the SCPI-emulating simulated transports — the drivers themselves are
identical in both cases.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from ..config import TestConfig
from .base import Transport, VisaTransport
from .dmm6500 import Dmm6500
from .eload_2380 import Eload2380
from .psu_2230 import Psu2230
from .scope_dsox6004a import ScopeDsox6004a
from .simulated import SimBench, make_sim_transports

_LOG = logging.getLogger("pdn_test.instruments.station")

__all__ = ["Station", "build_station", "Psu2230", "Eload2380", "ScopeDsox6004a", "Dmm6500"]


@dataclass
class Station:
    """One complete test station: four drivers plus cabling bookkeeping."""

    psu: Psu2230
    eload: Eload2380
    scope: ScopeDsox6004a
    dmm: Dmm6500
    simulated: bool
    bench: SimBench | None = None
    _extra_transports: list[Transport] = field(default_factory=list)

    def select_rail(self, rail: str) -> None:
        """Move the e-load, scope probes and DMM to a rail.

        In simulation the bench re-routes itself; on hardware this is an
        operator action, so the run blocks until the operator confirms the
        re-cable (e-load and DMM at the rail's sense points, CH1 on the rail,
        CH2 on the rail's input node at the converter input pins, CH4 on its
        PGood, and the rail's static-load jumper opened).
        """
        if self.bench is not None:
            self.bench.connect_rail(rail)
            _LOG.info("simulated operator: bench connected to rail %s", rail)
            return
        print(
            f"\n--- OPERATOR ACTION ---\n"
            f"Connect to rail {rail}:\n"
            f"  * e-load + DMM to the {rail} sense points, static jumper OPEN\n"
            f"  * CH1 -> {rail} output, CH2 -> {rail} converter input pins\n"
            f"  * CH3 -> load current monitor, CH4 -> {rail} PGood\n"
        )
        input("Press Enter when done: ")

    def all_instruments(self) -> tuple[Psu2230, Eload2380, ScopeDsox6004a, Dmm6500]:
        """The four drivers, in a fixed order."""
        return (self.psu, self.eload, self.scope, self.dmm)

    def close(self) -> None:
        """Close every driver; log (never hide) individual failures."""
        for instrument in self.all_instruments():
            try:
                instrument.close()
            except Exception:
                _LOG.exception("failed to close %s (continuing shutdown)", instrument.name)


def build_station(
    config: TestConfig,
    simulate: bool,
    board_name: str = "golden",
    serial: str = "SIM-000",
    seed: int | None = None,
) -> Station:
    """Construct a station against simulated or real transports.

    Args:
        config: Full test configuration.
        simulate: True to build the simulated bench; False for VISA hardware.
        board_name: Virtual board to mount (simulation only).
        serial: Board serial for provenance (simulation only).
        seed: RNG seed for reproducible simulated runs.

    Returns:
        A ready station. In hardware mode no instrument state has been
        changed yet — only sessions opened.

    Raises:
        ConnectionError: If a VISA session cannot be opened.
        ConfigError: For an unknown board name.
    """
    if simulate:
        bench, psu_t, eload_t, scope_t, dmm_t = make_sim_transports(
            config, board_name, serial, seed
        )
        return Station(
            psu=Psu2230(psu_t),
            eload=Eload2380(eload_t),
            scope=ScopeDsox6004a(scope_t),
            dmm=Dmm6500(dmm_t),
            simulated=True,
            bench=bench,
        )

    inst = config.instruments
    backend = inst.visa.backend
    return Station(
        psu=Psu2230(VisaTransport(inst.psu.resource, inst.psu.timeout_ms, backend)),
        eload=Eload2380(VisaTransport(inst.eload.resource, inst.eload.timeout_ms, backend)),
        scope=ScopeDsox6004a(VisaTransport(inst.scope.resource, inst.scope.timeout_ms, backend)),
        dmm=Dmm6500(VisaTransport(inst.dmm.resource, inst.dmm.timeout_ms, backend)),
        simulated=False,
    )
