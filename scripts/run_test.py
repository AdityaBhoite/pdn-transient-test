"""Run the PDN load-transient test.

Simulation (no hardware, no VISA stack needed):

    python scripts/run_test.py --simulate --board golden
    python scripts/run_test.py --simulate --board sn017 --seed 20260731

Hardware (requires ``pip install .[hardware]`` and instruments.yaml pointing
at real resources):

    python scripts/run_test.py --serial FM-042 --operator "A. Bhoite"

Exit codes: 0 run complete and PASS; 2 configuration error; 3 run complete
but FAIL; 4 aborted on an instrument/safety error (station was driven to a
safe state before exiting).
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent

try:
    import pdn_test  # noqa: F401
except ImportError:  # running from a clone without pip install -e .
    sys.path.insert(0, str(_REPO_ROOT / "src"))

from pdn_test import provenance
from pdn_test.config import load_config
from pdn_test.exceptions import ConfigError, PdnTestError
from pdn_test.instruments import build_station
from pdn_test.instruments.simulated import available_boards
from pdn_test.logging_setup import configure_logging
from pdn_test.reporting.csv_logger import write_measurements, write_run_info, write_summary
from pdn_test.reporting.html_report import write_report
from pdn_test.results import RunResult
from pdn_test.sequence.runner import TestRunner

_LOG = logging.getLogger("pdn_test.run")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="PDN load-transient test (annexure T9)",
        epilog="Exit codes: 0 pass, 2 config error, 3 fail, 4 aborted.",
    )
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="run against the simulated bench instead of VISA instruments",
    )
    parser.add_argument(
        "--board",
        default="golden",
        choices=available_boards(),
        help="virtual board model (simulation only)",
    )
    parser.add_argument("--serial", default=None, help="board serial number for provenance")
    parser.add_argument("--operator", default=None, help="operator name (default: OS user)")
    parser.add_argument("--seed", type=int, default=None, help="RNG seed for reproducible sims")
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=_REPO_ROOT / "config",
        help="directory with rails.yaml / instruments.yaml / uncertainty.yaml",
    )
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=_REPO_ROOT / "results",
        help="parent directory for run output",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    args = _parse_args(argv)

    try:
        config = load_config(args.config_dir)
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2

    serial = args.serial or (f"SIM-{args.board.upper()}" if args.simulate else "UNKNOWN")
    board_model = args.board if args.simulate else "hardware"
    prov = provenance.collect(
        operator=args.operator,
        board_model=board_model,
        board_serial=serial,
        simulated=args.simulate,
        config_paths=config.paths,
    )
    output_dir = args.results_dir / f"{prov.run_id}_{board_model}_{serial}"
    output_dir.mkdir(parents=True, exist_ok=True)
    log_path = configure_logging(output_dir)
    _LOG.info("run %s -> %s (log: %s)", prov.run_id, output_dir, log_path)
    if args.simulate:
        _LOG.info("SIMULATED run on virtual board '%s' (seed %s)", args.board, args.seed)

    result = RunResult(provenance=prov)
    try:
        station = build_station(
            config,
            simulate=args.simulate,
            board_name=args.board,
            serial=serial,
            seed=args.seed,
        )
    except PdnTestError as exc:
        _LOG.error("cannot build station: %s", exc)
        return 4

    runner = TestRunner(config, station, result, output_dir=output_dir)
    aborted = False
    try:
        runner.run()
    except PdnTestError:
        _LOG.exception("run aborted; station was driven to a safe state")
        aborted = True
    finally:
        station.close()

    # Whatever happened, persist what was measured: partial data with
    # provenance beats no data.
    write_measurements(output_dir / "measurements.csv", result)
    write_summary(output_dir / "summary.csv", result)
    write_run_info(output_dir / "run_info.json", result)
    report_path = write_report(output_dir / "report.html", result)

    passed, failed, info = result.counts()
    _LOG.info(
        "done: %d pass / %d fail / %d informational -> %s",
        passed,
        failed,
        info,
        report_path,
    )
    if aborted:
        return 4
    if not result.overall_pass:
        _LOG.warning("overall verdict: FAIL")
        return 3
    _LOG.info("overall verdict: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
