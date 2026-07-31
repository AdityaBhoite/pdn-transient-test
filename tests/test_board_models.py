"""Virtual-board behaviour: golden passes, sn017 fails the way SN017 does."""

from __future__ import annotations

import numpy as np
import pytest

from pdn_test.exceptions import ConfigError
from pdn_test.instruments.simulated.board_models import (
    VirtualBoard,
    available_boards,
    make_board,
)

_STATICS = {"3V6": 0.0, "1V8": 0.30, "3V3": 0.40, "2V5": 0.15}
# Raw 5% undershoot limit on 3V3; the full pipeline guard-bands this down,
# but for board-level statistics the raw limit is the reference point.
_UNDERSHOOT_LIMIT_V = 0.05 * 3.285
_SAG_LIMIT_V = 0.085


def _time_axis() -> np.ndarray:
    """500 us window, trigger at t = 0, 100 us of pre-step baseline."""
    return -100e-6 + np.arange(5000) * (500e-6 / 5000)


def _step_3v3(board: VirtualBoard, v_line: float = 5.0):
    """One 10->90% step event on 3V3 (0.2 -> 1.8 A)."""
    return board.transient_event(
        rail="3V3",
        t=_time_axis(),
        i_low_a=0.2,
        i_high_a=1.8,
        rising=True,
        slew_a_per_us=0.35,
        loads_a=_STATICS,
        v_line=v_line,
    )


def _undershoot_and_sag(event) -> tuple[float, float]:
    pre = event.t < -10e-6
    post = event.t >= 0.0
    undershoot = float(np.mean(event.v_rail[pre]) - np.min(event.v_rail[post]))
    sag = float(np.mean(event.v_input[pre]) - np.min(event.v_input[post]))
    return undershoot, sag


class TestRegistry:
    def test_both_boards_available(self) -> None:
        assert set(available_boards()) == {"golden", "sn017"}

    def test_unknown_board_rejected(self) -> None:
        with pytest.raises(ConfigError, match="unknown board"):
            make_board("sn999", "X", seed=1)

    def test_same_seed_reproduces_waveforms(self) -> None:
        a = _step_3v3(make_board("sn017", "S", seed=11))
        b = _step_3v3(make_board("sn017", "S", seed=11))
        np.testing.assert_array_equal(a.v_rail, b.v_rail)


class TestGoldenBoard:
    def test_dc_voltages_within_tolerance(self) -> None:
        board = make_board("golden", "G", seed=3)
        for rail, nominal in (("3V6", 3.610), ("1V8", 1.800), ("3V3", 3.285), ("2V5", 2.493)):
            v = board.dc_voltage(rail, 0.3, 5.0)
            assert abs(v - nominal) / nominal < 0.05

    def test_transient_passes_with_margin(self) -> None:
        board = make_board("golden", "G", seed=3)
        undershoots, sags = [], []
        for _ in range(20):
            u, s = _undershoot_and_sag(_step_3v3(board))
            undershoots.append(u)
            sags.append(s)
        assert max(undershoots) < 0.75 * _UNDERSHOOT_LIMIT_V
        assert max(sags) < _SAG_LIMIT_V

    def test_pgood_never_deasserts(self) -> None:
        board = make_board("golden", "G", seed=3)
        event = _step_3v3(board)
        assert float(np.min(event.v_pgood)) > 3.0


class TestSn017Board:
    """The board described in assessment Q2(b), reproduced mechanistically."""

    def test_dc_and_own_3v6_step_still_healthy(self) -> None:
        board = make_board("sn017", "S17", seed=5)
        assert abs(board.dc_voltage("3V3", 0.4, 5.0) - 3.285) / 3.285 < 0.05
        event = board.transient_event(
            rail="3V6",
            t=_time_axis(),
            i_low_a=0.15,
            i_high_a=1.35,
            rising=True,
            slew_a_per_us=0.35,
            loads_a=_STATICS,
            v_line=5.0,
        )
        undershoot, _ = _undershoot_and_sag(event)
        assert undershoot < 0.05 * 3.610  # the defect is local to the 3V3 input

    def test_3v3_undershoot_failure_is_intermittent(self) -> None:
        board = make_board("sn017", "S17", seed=5)
        failures = sum(
            _undershoot_and_sag(_step_3v3(board))[0] > _UNDERSHOOT_LIMIT_V for _ in range(30)
        )
        # Genuinely intermittent: some captures fail, some pass — never all
        # or none. The reported symptom is roughly 3 in 10.
        assert 3 <= failures <= 20

    def test_3v6_sag_criterion_fails_deterministically(self) -> None:
        board = make_board("sn017", "S17", seed=5)
        sags = [_undershoot_and_sag(_step_3v3(board))[1] for _ in range(10)]
        # The CH2 measurement catches the root cause on every capture even
        # when the rail-only undershoot happens to pass.
        assert all(s > _SAG_LIMIT_V for s in sags)

    def test_low_line_is_worse_than_high_line(self) -> None:
        board = make_board("sn017", "S17", seed=5)
        low = [_undershoot_and_sag(_step_3v3(board, v_line=4.75))[0] for _ in range(15)]
        high = [_undershoot_and_sag(_step_3v3(board, v_line=5.25))[0] for _ in range(15)]
        assert np.mean(low) > np.mean(high)  # F5 bites hardest at low line
