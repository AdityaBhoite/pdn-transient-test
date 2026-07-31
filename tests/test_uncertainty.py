"""Uncertainty budget maths against hand-computed values."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from pdn_test.analysis.uncertainty import UncertaintyModel, check_limits
from pdn_test.config import load_uncertainty


@pytest.fixture(scope="module")
def model(config_dir: Path) -> UncertaintyModel:
    return UncertaintyModel(load_uncertainty(config_dir / "uncertainty.yaml"))


class TestDmmBudget:
    def test_hand_computed_expanded_uncertainty(self, model: UncertaintyModel) -> None:
        # 30 ppm of 3.3 V reading + 5 ppm of 10 V range = 99 uV + 50 uV = 149 uV;
        # rectangular -> u = 149/sqrt(3) = 86.0 uV; U = k*u = 172.1 uV.
        result = model.dmm_dc_voltage(3.3)
        a = 3.3 * 30e-6 + 10.0 * 5e-6
        assert result.u_c == pytest.approx(a / math.sqrt(3), rel=1e-9)
        assert result.expanded == pytest.approx(2.0 * a / math.sqrt(3), rel=1e-9)

    def test_type_a_adds_in_quadrature(self, model: UncertaintyModel) -> None:
        without = model.dmm_dc_voltage(3.3)
        with_a = model.dmm_dc_voltage(3.3, type_a_std=100e-6)
        assert with_a.u_c == pytest.approx(math.sqrt(without.u_c**2 + (100e-6) ** 2), rel=1e-9)


class TestScopeBudget:
    def test_hand_computed_components(self, model: UncertaintyModel) -> None:
        # At 50 mV/div: full scale 400 mV.
        # gain: 2% FS = 8 mV rect -> 4.6188 mV
        # quantisation: LSB = 400/256 = 1.5625 mV -> /sqrt(12) = 0.4510 mV
        # probe: 1% of 164 mV reading = 1.64 mV rect -> 0.9469 mV
        result = model.scope_voltage(reading_v=0.164, v_per_div=0.050)
        by_name = {c.name: c.u for c in result.components}
        assert by_name["vertical_gain"] == pytest.approx(0.008 / math.sqrt(3), rel=1e-9)
        assert by_name["quantisation"] == pytest.approx(0.0015625 / math.sqrt(12), rel=1e-9)
        assert by_name["probe_attenuation"] == pytest.approx(0.00164 / math.sqrt(3), rel=1e-9)
        expected_uc = math.sqrt(sum(u**2 for u in by_name.values()))
        assert result.u_c == pytest.approx(expected_uc, rel=1e-9)
        # Sanity: the whole budget is dominated by vertical gain, ~9.5 mV at k=2.
        assert result.expanded == pytest.approx(9.47e-3, abs=0.2e-3)

    def test_gain_term_scales_with_vertical_scale(self, model: UncertaintyModel) -> None:
        coarse = model.scope_voltage(reading_v=0.1, v_per_div=0.100)
        fine = model.scope_voltage(reading_v=0.1, v_per_div=0.010)
        assert coarse.expanded > fine.expanded  # measuring on a coarser range costs accuracy

    def test_timebase_uncertainty_is_negligible_vs_recovery_limit(
        self, model: UncertaintyModel
    ) -> None:
        result = model.scope_time(200e-6)
        assert result.expanded < 1e-8  # 25 ppm of 200 us: ~6 ps at k=2


class TestGuardBanding:
    def test_upper_limit_is_tightened_inward(self, model: UncertaintyModel) -> None:
        unc = model.scope_voltage(reading_v=0.160, v_per_div=0.050)
        check = check_limits(0.160, "V", unc, spec_high=0.16425)
        assert check.guard_high == pytest.approx(0.16425 - unc.expanded, rel=1e-9)

    def test_marginal_value_fails_guard_band_but_passes_raw(self, model: UncertaintyModel) -> None:
        # The whole point of guard-banding: a value inside spec but within U
        # of the limit cannot be *shown* to conform, so it must not pass.
        unc = model.scope_voltage(reading_v=0.160, v_per_div=0.050)
        value = 0.16425 - 0.5 * unc.expanded  # inside spec, inside the guard band
        check = check_limits(value, "V", unc, spec_high=0.16425)
        assert check.passed_raw is True
        assert check.passed is False

    def test_lower_limit_is_raised_inward(self, model: UncertaintyModel) -> None:
        unc = model.dmm_dc_voltage(3.121)
        check = check_limits(3.121, "V", unc, spec_low=3.12075, spec_high=3.44925)
        assert check.guard_low == pytest.approx(3.12075 + unc.expanded, rel=1e-9)
        assert check.guard_high == pytest.approx(3.44925 - unc.expanded, rel=1e-9)

    def test_two_sided_check_passes_well_inside(self, model: UncertaintyModel) -> None:
        unc = model.dmm_dc_voltage(3.285)
        check = check_limits(3.285, "V", unc, spec_low=3.12075, spec_high=3.44925)
        assert check.passed and check.passed_raw

    def test_one_sided_check_ignores_missing_side(self, model: UncertaintyModel) -> None:
        unc = model.scope_time(150e-6)
        check = check_limits(150e-6, "s", unc, spec_high=200e-6)
        assert check.guard_low is None
        assert check.passed
