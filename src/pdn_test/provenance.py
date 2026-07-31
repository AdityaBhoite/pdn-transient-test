"""Run provenance: who ran what code, with which config, on which board.

A result that cannot be traced to the exact code and configuration that
produced it is not evidence. Every CSV and report row is stamped with the
values collected here.
"""

from __future__ import annotations

import getpass
import hashlib
import platform
import subprocess
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import __version__


@dataclass(frozen=True)
class Provenance:
    """Identity of one test run."""

    run_id: str
    timestamp_utc: str
    git_commit: str
    config_hashes: dict[str, str]
    operator: str
    board_model: str
    board_serial: str
    simulated: bool
    package_version: str
    python_version: str
    hostname: str

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-serialisable dictionary."""
        return asdict(self)


def _git_commit() -> str:
    """Return the current commit hash, or a truthful placeholder.

    A dirty working tree is flagged, because results produced from uncommitted
    code cannot be reproduced from the hash alone. Run *outputs* under
    ``results/`` are excluded from the dirty check: they are data, not code,
    and a bench PC accumulating past runs would otherwise stamp every run
    dirty forever.
    """
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain", "--", ".", ":(exclude)results"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown (not a git checkout)"
    return f"{commit}-dirty" if status else commit


def _sha256(path: Path) -> str:
    """SHA-256 of a file's bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collect(
    operator: str | None,
    board_model: str,
    board_serial: str,
    simulated: bool,
    config_paths: tuple[Path, ...],
) -> Provenance:
    """Gather the provenance record for a run.

    Args:
        operator: Operator name; defaults to the OS login name.
        board_model: Board model identity ('golden', 'sn017', or the hardware
            board type).
        board_serial: Serial number of the unit under test.
        simulated: True when no hardware was involved.
        config_paths: Configuration files to hash into the record.

    Returns:
        A frozen provenance record.
    """
    now = datetime.now(timezone.utc)
    return Provenance(
        run_id=now.strftime("%Y%m%dT%H%M%SZ"),
        timestamp_utc=now.isoformat(timespec="seconds"),
        git_commit=_git_commit(),
        config_hashes={p.name: _sha256(p) for p in config_paths},
        operator=operator or getpass.getuser(),
        board_model=board_model,
        board_serial=board_serial,
        simulated=simulated,
        package_version=__version__,
        python_version=platform.python_version(),
        hostname=platform.node(),
    )
