"""Analysis maths against synthetic waveforms with known answers.

A bug here silently corrupts every result the system produces, so these
tests use waveforms constructed so the right answer is known exactly.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from pdn_test.analysis.statistics import recommended_limit, summarize
from pdn_test.analysis.transient import (
    analyse_input_sag,
    analyse_step,
    find_edge_time,
    is_clipped,
    measure_di_dt,
    moving_average,
    pgood_deasserted,
)
from pdn_test.exceptions import AcquisitionError

FS = 10e6  # 10 MS/s, matching the 500 us / 5000-point captures
NOMINAL = 3.3
BAND_PCT = 1.0


def _time_axis(pre_s: float = 100e-6, post_s: float = 400e-6) -> np.ndarray:
    n = int(round((pre_s + post_s) * FS))
    return -pre_s + np.arange(n) / FS


def _square_dip(depth_v: float, duration_s: float, t: np.ndarray) -> np.ndarray:
    """Flat baseline with an exact rectangular dip from t=0 to duration."""
    v = np.full_like(t, NOMINAL)
    v[(t >= 0.0) & (t < duration_s)] -= depth_v
    return v


class TestBaseline:
    def test_baseline_uses_only_last_20pct_of_pre_window(self) -> None:
        t = _time_axis()
        v = np.full_like(t, NOMINAL)
        # Corrupt the first 75% of the pre-step window; the definition says
        # only the last 20% matters, so the result must be unaffected.
        pre_n = int(np.sum(t < 0.0))
        v[: int(pre_n * 0.75)] = 99.0
        result = analyse_step(t, v, NOMINAL, rising=True, band_pct=BAND_PCT)
        assert result.baseline_v == pytest.approx(NOMINAL, abs=1e-9)

    def test_window_must_bracket_the_edge(self) -> None:
        t = np.arange(100) / FS  # entirely post-edge
        with pytest.raises(AcquisitionError, match="bracket"):
            analyse_step(t, np.full_like(t, NOMINAL), NOMINAL, rising=True, band_pct=BAND_PCT)


class TestPeakDeviation:
    def test_undershoot_of_known_square_dip(self) -> None:
        t = _time_axis()
        v = _square_dip(0.100, 50e-6, t)
        result = analyse_step(t, v, NOMINAL, rising=True, band_pct=BAND_PCT)
        assert result.kind == "undershoot"
        assert result.peak_deviation_v == pytest.approx(0.100, abs=2e-3)
        assert result.peak_deviation_pct_nominal == pytest.approx(100 * 0.1 / 3.3, abs=0.1)

    def test_overshoot_on_load_decrease(self) -> None:
        t = _time_axis()
        v = np.full_like(t, NOMINAL)
        v[(t >= 0.0) & (t < 30e-6)] += 0.080
        result = analyse_step(t, v, NOMINAL, rising=False, band_pct=BAND_PCT)
        assert result.kind == "overshoot"
        assert result.peak_deviation_v == pytest.approx(0.080, abs=2e-3)

    def test_survives_realistic_noise_and_ripple(self) -> None:
        rng = np.random.default_rng(99)
        t = _time_axis()
        v = _square_dip(0.100, 50e-6, t)
        v += 0.002 * np.sin(2 * np.pi * 4e6 * t)  # 4 mVpp switching ripple
        v += rng.normal(0.0, 0.002, size=len(t))
        result = analyse_step(t, v, NOMINAL, rising=True, band_pct=BAND_PCT)
        assert result.peak_deviation_v == pytest.approx(0.100, abs=0.008)
        assert result.recovery_time_s == pytest.approx(50e-6, abs=5e-6)


class TestRecoveryTime:
    def test_recovery_is_last_exit_not_first(self) -> None:
        """The defining case: re-entry into the band does not end recovery."""
        t = _time_axis()
        v = _square_dip(0.100, 30e-6, t)
        # Back inside the band at 30 us... but a second excursion (out of
        # band, 60 mV > 33 mV band) from 80 to 90 us means the rail had NOT
        # recovered at 30 us.
        v[(t >= 80e-6) & (t < 90e-6)] -= 0.060
        result = analyse_step(t, v, NOMINAL, rising=True, band_pct=BAND_PCT)
        assert result.recovery_time_s == pytest.approx(90e-6, abs=4e-6)

    def test_recovery_zero_when_never_outside_band(self) -> None:
        t = _time_axis()
        v = _square_dip(0.010, 50e-6, t)  # 10 mV dip, band is 33 mV
        result = analyse_step(t, v, NOMINAL, rising=True, band_pct=BAND_PCT)
        assert result.recovery_time_s == 0.0

    def test_band_scales_with_band_pct(self) -> None:
        t = _time_axis()
        v = _square_dip(0.020, 40e-6, t)  # outside a 0.5% band, inside 1%
        tight = analyse_step(t, v, NOMINAL, rising=True, band_pct=0.5)
        loose = analyse_step(t, v, NOMINAL, rising=True, band_pct=1.0)
        assert tight.recovery_time_s == pytest.approx(40e-6, abs=4e-6)
        assert loose.recovery_time_s == 0.0


class TestRinging:
    def test_damped_sine_frequency_and_zeta(self) -> None:
        f_ring, zeta = 50e3, 0.10
        t = _time_axis()
        wd = 2 * np.pi * f_ring
        wn = wd / math.sqrt(1 - zeta**2)
        v = np.full_like(t, NOMINAL)
        post = t >= 0.0
        v[post] += 0.080 * np.exp(-zeta * wn * t[post]) * np.sin(wd * t[post])
        rng = np.random.default_rng(7)
        v += rng.normal(0.0, 0.0005, size=len(t))
        result = analyse_step(t, v, NOMINAL, rising=True, band_pct=BAND_PCT)
        assert result.ringing_freq_hz == pytest.approx(f_ring, rel=0.05)
        assert result.ringing_zeta == pytest.approx(zeta, rel=0.35)

    def test_no_ring_reports_nan_not_a_number(self) -> None:
        t = _time_axis()
        result = analyse_step(t, np.full_like(t, NOMINAL), NOMINAL, rising=True, band_pct=BAND_PCT)
        assert math.isnan(result.ringing_freq_hz)
        assert math.isnan(result.ringing_zeta)


class TestCurrentEdge:
    def _ramp(self, t: np.ndarray, lo: float, hi: float, ramp_s: float) -> np.ndarray:
        return lo + (hi - lo) * np.clip((t + ramp_s / 2) / ramp_s, 0.0, 1.0)

    def test_edge_time_at_mid_crossing(self) -> None:
        t = _time_axis()
        i = self._ramp(t, 0.2, 1.8, 4e-6)
        assert find_edge_time(t, i, 0.2, 1.8) == pytest.approx(0.0, abs=1e-6)

    def test_di_dt_of_known_ramp(self) -> None:
        t = _time_axis()
        i = self._ramp(t, 0.2, 1.8, 4e-6)  # 1.6 A in 4 us = 0.4 A/us
        assert measure_di_dt(t, i, 0.2, 1.8) == pytest.approx(0.4e6, rel=0.1)

    def test_missing_step_raises(self) -> None:
        t = _time_axis()
        with pytest.raises(AcquisitionError, match="never crosses"):
            find_edge_time(t, np.full_like(t, 0.2), 0.2, 1.8)


class TestSagAndPgood:
    def test_sag_of_known_input_dip(self) -> None:
        t = _time_axis()
        v_in = np.full_like(t, 3.61)
        v_in[(t >= 0.0) & (t < 40e-6)] -= 0.120
        result = analyse_input_sag(t, v_in, rising=True)
        assert result.sag_v == pytest.approx(0.120, abs=3e-3)
        assert result.baseline_v == pytest.approx(3.61, abs=1e-3)

    def test_pgood_glitch_detected(self) -> None:
        v = np.full(1000, 3.3)
        assert not pgood_deasserted(v)
        v[500:520] = 0.0
        assert pgood_deasserted(v)


class TestClipping:
    def test_clip_at_range_floor_detected(self) -> None:
        v = np.array([1.0, 0.5, 0.0, 0.5, 1.0])
        assert is_clipped(v, v_min=0.0, v_max=2.0)
        assert not is_clipped(v + 0.5, v_min=0.0, v_max=2.0)
        assert not is_clipped(v, v_min=None, v_max=None)


class TestMovingAverage:
    def test_preserves_flat_signals_exactly_at_edges(self) -> None:
        v = np.full(100, 5.0)
        np.testing.assert_allclose(moving_average(v, 15), v)

    def test_n1_is_identity(self) -> None:
        v = np.arange(10, dtype=float)
        np.testing.assert_array_equal(moving_average(v, 1), v)


class TestStatistics:
    def test_summary_of_known_values(self) -> None:
        stats = summarize([1.0, 2.0, 3.0, 4.0])
        assert stats.n == 4
        assert stats.mean == pytest.approx(2.5)
        assert stats.std == pytest.approx(np.std([1, 2, 3, 4], ddof=1))
        assert (stats.minimum, stats.maximum) == (1.0, 4.0)

    def test_nans_are_excluded_not_propagated(self) -> None:
        stats = summarize([1.0, math.nan, 3.0])
        assert stats.n == 2
        assert stats.mean == pytest.approx(2.0)

    def test_recommended_limit_is_mean_plus_3_sigma(self) -> None:
        stats = summarize([10.0, 12.0, 14.0])
        assert recommended_limit(stats) == pytest.approx(12.0 + 3.0 * 2.0)
