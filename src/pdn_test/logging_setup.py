"""Logging configuration: console at INFO, rotating file at DEBUG.

The DEBUG file (which includes every SCPI write and query) lives in the run's
results directory, next to the data it explains — a log that cannot be matched
to a dataset is of no use during a failure investigation.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

_CONSOLE_FMT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_FILE_FMT = "%(asctime)s.%(msecs)03d %(levelname)-7s %(name)s: %(message)s"
_DATE_FMT = "%H:%M:%S"


def configure_logging(results_dir: Path, console_level: int = logging.INFO) -> Path:
    """Configure root logging for a test run.

    Safe to call more than once (e.g. from tests): previously installed
    handlers from this function are replaced, not duplicated.

    Args:
        results_dir: Run output directory; the DEBUG log file is created here.
        console_level: Level for the console handler.

    Returns:
        Path of the log file.
    """
    results_dir.mkdir(parents=True, exist_ok=True)
    log_path = results_dir / "run.log"

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    for handler in list(root.handlers):
        if getattr(handler, "_pdn_test_handler", False):
            root.removeHandler(handler)
            handler.close()

    console = logging.StreamHandler()
    console.setLevel(console_level)
    console.setFormatter(logging.Formatter(_CONSOLE_FMT, datefmt=_DATE_FMT))
    console._pdn_test_handler = True  # type: ignore[attr-defined]
    root.addHandler(console)

    file_handler = RotatingFileHandler(
        log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(_FILE_FMT, datefmt="%Y-%m-%d %H:%M:%S"))
    file_handler._pdn_test_handler = True  # type: ignore[attr-defined]
    root.addHandler(file_handler)

    return log_path
