"""Shared fixtures: paths to the shipped configuration."""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def config_dir() -> Path:
    """The repository's shipped config directory."""
    return REPO_ROOT / "config"
