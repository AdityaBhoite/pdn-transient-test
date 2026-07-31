"""Provenance: a result that cannot be traced to its inputs is not evidence."""

from __future__ import annotations

import json
from pathlib import Path

from pdn_test import provenance


class TestCollect:
    def test_record_carries_every_traceability_field(self, config_dir: Path) -> None:
        prov = provenance.collect(
            operator="A. Tester",
            board_model="golden",
            board_serial="SIM-001",
            simulated=True,
            config_paths=(config_dir / "rails.yaml",),
        )
        assert prov.operator == "A. Tester"
        assert prov.board_model == "golden"
        assert prov.board_serial == "SIM-001"
        assert prov.simulated is True
        assert prov.timestamp_utc.endswith("+00:00")
        assert prov.run_id.endswith("Z")
        assert prov.git_commit
        assert prov.package_version and prov.python_version and prov.hostname

    def test_operator_defaults_to_os_user(self, config_dir: Path) -> None:
        prov = provenance.collect(None, "golden", "S", True, (config_dir / "rails.yaml",))
        assert prov.operator

    def test_config_hash_changes_with_content(self, tmp_path: Path) -> None:
        path = tmp_path / "rails.yaml"
        path.write_text("limit_s: 200.0e-6\n", encoding="utf-8")
        first = provenance.collect(None, "b", "s", True, (path,)).config_hashes["rails.yaml"]
        path.write_text("limit_s: 100.0e-6\n", encoding="utf-8")
        second = provenance.collect(None, "b", "s", True, (path,)).config_hashes["rails.yaml"]
        # Editing a limit must be visible in the provenance of the next run,
        # otherwise two runs judged against different limits look identical.
        assert first != second
        assert len(first) == 64  # sha256 hex

    def test_record_is_json_serialisable(self, config_dir: Path) -> None:
        prov = provenance.collect(None, "golden", "S", True, (config_dir / "rails.yaml",))
        assert json.loads(json.dumps(prov.as_dict()))["board_model"] == "golden"


class TestGitCommit:
    def test_reports_a_hash_or_a_truthful_placeholder(self) -> None:
        commit = provenance._git_commit()
        base = commit.removesuffix("-dirty")
        assert commit.startswith("unknown") or (len(base) == 40 and int(base, 16) >= 0)

    def test_no_git_repo_says_so_rather_than_guessing(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.chdir(tmp_path)
        assert "unknown" in provenance._git_commit()
