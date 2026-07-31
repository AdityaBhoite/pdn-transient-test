"""SCPI-emulating simulated instruments and virtual DUT boards."""

from __future__ import annotations

from ...config import TestConfig
from .bench import SimBench
from .board_models import available_boards, make_board
from .sim_dmm import SimDmm6500
from .sim_eload import SimEload2380
from .sim_psu import SimPsu2230
from .sim_scope import SimScopeDSOX6004A

__all__ = [
    "SimBench",
    "available_boards",
    "make_board",
    "make_sim_transports",
    "SimDmm6500",
    "SimEload2380",
    "SimPsu2230",
    "SimScopeDSOX6004A",
]


def make_sim_transports(
    config: TestConfig, board_name: str, serial: str, seed: int | None
) -> tuple[SimBench, SimPsu2230, SimEload2380, SimScopeDSOX6004A, SimDmm6500]:
    """Build a bench and the four simulated transports around it.

    Args:
        config: Full test configuration.
        board_name: Virtual board to mount ('golden', 'sn017').
        serial: Board serial recorded in provenance.
        seed: RNG seed for a reproducible run; None for entropy.

    Returns:
        (bench, psu, eload, scope, dmm) — transports ready to hand to the
        real drivers.
    """
    board = make_board(board_name, serial, seed)
    bench = SimBench(board, config, seed)
    return (
        bench,
        SimPsu2230(bench),
        SimEload2380(bench),
        SimScopeDSOX6004A(bench),
        SimDmm6500(bench),
    )
