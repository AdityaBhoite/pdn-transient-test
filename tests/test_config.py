"""Config loader tests: the shipped files must load, malformed files must not."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from pdn_test.config import load_config, load_rails
from pdn_test.exceptions import ConfigError


def _rails_dict(config_dir: Path) -> dict:
    """The shipped rails.yaml as a mutable dictionary."""
    return yaml.safe_load((config_dir / "rails.yaml").read_text(encoding="utf-8"))


def _write_rails(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "rails.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


class TestShippedConfig:
    def test_loads_and_exposes_expected_rails(self, config_dir: Path) -> None:
        cfg = load_config(config_dir)
        assert set(cfg.rails.rails) == {"3V6", "1V8", "3V3", "2V5"}
        assert cfg.rails.budget.reflected_limit_a == pytest.approx(2.5)
        assert cfg.rails.budget.reflection_coefficients["1V8"] == pytest.approx(0.556)
        assert cfg.instruments.scope.channels["current"] == 3
        assert cfg.uncertainty.coverage_factor_k == pytest.approx(2.0)

    def test_dc_limits_derive_from_tolerance(self, config_dir: Path) -> None:
        cfg = load_config(config_dir)
        rail = cfg.rails.rails["3V3"]
        assert rail.lower_limit_v == pytest.approx(3.285 * 0.95)
        assert rail.upper_limit_v == pytest.approx(3.285 * 1.05)

    def test_step_fractions_parsed_in_order(self, config_dir: Path) -> None:
        cfg = load_config(config_dir)
        assert cfg.rails.rails["3V3"].transient.steps == ((0.50, 1.00), (0.10, 0.90))

    def test_sag_limit_only_on_3v3(self, config_dir: Path) -> None:
        cfg = load_config(config_dir)
        assert cfg.rails.rails["3V3"].transient.input_sag_limit_mv == pytest.approx(85.0)
        assert cfg.rails.rails["1V8"].transient.input_sag_limit_mv is None


class TestMalformedConfig:
    def test_invalid_yaml_raises_config_error(self, tmp_path: Path) -> None:
        path = tmp_path / "rails.yaml"
        path.write_text("rails: [unclosed", encoding="utf-8")
        with pytest.raises(ConfigError, match="not valid YAML"):
            load_rails(path)

    def test_missing_file_raises_config_error(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigError, match="cannot read"):
            load_rails(tmp_path / "does_not_exist.yaml")

    def test_top_level_not_mapping(self, tmp_path: Path) -> None:
        path = tmp_path / "rails.yaml"
        path.write_text("- just\n- a\n- list\n", encoding="utf-8")
        with pytest.raises(ConfigError, match="top level"):
            load_rails(path)

    def test_missing_required_section(self, config_dir: Path, tmp_path: Path) -> None:
        data = _rails_dict(config_dir)
        del data["budget"]
        with pytest.raises(ConfigError, match="budget"):
            load_rails(_write_rails(tmp_path, data))

    def test_negative_current_rejected(self, config_dir: Path, tmp_path: Path) -> None:
        data = _rails_dict(config_dir)
        data["rails"]["3V3"]["transient"]["max_step_a"] = -2.0
        with pytest.raises(ConfigError, match="max_step_a"):
            load_rails(_write_rails(tmp_path, data))

    def test_missing_reflection_coefficient_rejected(
        self, config_dir: Path, tmp_path: Path
    ) -> None:
        data = _rails_dict(config_dir)
        del data["budget"]["reflection_coefficients"]["1V8"]
        with pytest.raises(ConfigError, match="1V8"):
            load_rails(_write_rails(tmp_path, data))

    def test_step_fractions_must_ascend(self, config_dir: Path, tmp_path: Path) -> None:
        data = _rails_dict(config_dir)
        data["rails"]["3V3"]["transient"]["steps"] = [[0.9, 0.1]]
        with pytest.raises(ConfigError, match="steps"):
            load_rails(_write_rails(tmp_path, data))

    def test_string_where_number_expected(self, config_dir: Path, tmp_path: Path) -> None:
        data = copy.deepcopy(_rails_dict(config_dir))
        data["rails"]["2V5"]["nominal_v"] = "two point five"
        with pytest.raises(ConfigError, match="nominal_v"):
            load_rails(_write_rails(tmp_path, data))
