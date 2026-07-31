"""Run orchestration and safety interlocks.

Safety rules enforced here, in one place:

1. **Reflected-current budget.** Before any load is applied, the total
   current reflected into +3V6 (statics on the other rails plus the demand
   about to be applied to the rail under test) is computed and compared to
   the configured budget. Exceeding it raises :class:`SafetyLimitExceeded`
   *before* anything reaches an instrument. The annexure maxima sum to
   6.2 A against U19's 2.5 A rating — this check is why that can never be
   commanded.
2. **Device-rating warnings.** A demanded current above the regulator's
   rating is logged as a WARNING and recorded in the run notes. It is
   deliberately not clamped: the annexure states 3 A on a 2 A device as a
   test parameter, and silently changing a commanded stimulus would make
   the results lie about what was tested.
3. **Ordering.** Source current limit is programmed before any output is
   enabled (also enforced inside the PSU driver). On shutdown the load goes
   off before the source: a live load on a dead supply back-feeds the DUT.
4. **try/finally everywhere.** :meth:`TestRunner.run` cannot exit — normally
   or by exception — without :meth:`TestRunner.safe_shutdown` executing.
   Shutdown steps each catch and log their own failures so one broken
   instrument cannot prevent the rest from being made safe.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path

from ..analysis.uncertainty import UncertaintyModel
from ..config import RailConfig, TestConfig
from ..exceptions import SafetyLimitExceeded
from ..instruments import Station
from ..results import RunResult

_LOG = logging.getLogger("pdn_test.sequence.runner")


class SafetyBudget:
    """The +3V6 reflected-current budget check."""

    def __init__(self, config: TestConfig) -> None:
        """Bind to the budget section of rails.yaml."""
        self._limit_a = config.rails.budget.reflected_limit_a
        self._coefficients = config.rails.budget.reflection_coefficients

    @property
    def limit_a(self) -> float:
        """Configured budget in amps."""
        return self._limit_a

    def reflected_current(self, loads_a: Mapping[str, float]) -> float:
        """Total current into +3V6 for a set of per-rail load currents.

        Args:
            loads_a: Amps per rail name; rails absent from the mapping draw
                nothing.

        Returns:
            I_3V6 = sum(coefficient_i * I_i).
        """
        return sum(self._coefficients[rail] * amps for rail, amps in loads_a.items())

    def check(self, rail_under_test: str, demand_a: float, statics_a: Mapping[str, float]) -> float:
        """Verify a demand fits the budget; raise before it is applied.

        Args:
            rail_under_test: Rail the e-load is on (its static jumper is
                open, so its static is replaced by the demand).
            demand_a: Worst-case current about to be applied (a transient
                step's high level, or a static check load).
            statics_a: Fixture static loads per rail.

        Returns:
            The computed reflected current, for logging.

        Raises:
            SafetyLimitExceeded: With the full per-rail breakdown, when the
                budget would be exceeded.
        """
        loads = {r: a for r, a in statics_a.items() if r != rail_under_test}
        loads[rail_under_test] = demand_a
        total = self.reflected_current(loads)
        if total > self._limit_a:
            breakdown = " + ".join(
                f"{self._coefficients[r]:.3f}*{a:.3f}A({r})" for r, a in sorted(loads.items())
            )
            raise SafetyLimitExceeded(
                f"refusing step on {rail_under_test}: reflected +3V6 current "
                f"{total:.3f} A exceeds the {self._limit_a:.3f} A budget ({breakdown})"
            )
        _LOG.debug(
            "budget ok for %s at %.3f A: reflected %.3f A <= %.3f A",
            rail_under_test,
            demand_a,
            total,
            self._limit_a,
        )
        return total


class TestRunner:
    """Owns a station for the duration of one run and keeps it safe."""

    def __init__(
        self,
        config: TestConfig,
        station: Station,
        result: RunResult,
        output_dir: Path | None = None,
    ) -> None:
        """Bind configuration, instruments and the result container.

        Args:
            config: Full test configuration.
            station: Connected (or simulated) instruments.
            result: Container the sequence fills in.
            output_dir: Where waveform archives and plots go; None skips
                both (used by fast unit tests).
        """
        self.config = config
        self.station = station
        self.result = result
        self.output_dir = output_dir
        self.budget = SafetyBudget(config)
        self.uncertainty = UncertaintyModel(config.uncertainty)
        self._warned_ratings: set[tuple[str, float]] = set()

    # ------------------------------------------------------------------
    # Interlocks
    # ------------------------------------------------------------------

    def check_device_rating(self, rail: RailConfig, demand_a: float) -> None:
        """Warn (never clamp) when a demand exceeds the device rating."""
        if demand_a <= rail.device_rating_a:
            return
        key = (rail.name, demand_a)
        if key in self._warned_ratings:
            return
        self._warned_ratings.add(key)
        message = (
            f"requested {demand_a:.2f} A on {rail.name} exceeds the "
            f"{rail.device_rating_a:.2f} A rating of {rail.device}; proceeding as "
            f"specified (test parameter per annexure), NOT clamping"
        )
        _LOG.warning(message)
        self.result.notes.append(f"WARNING: {message}")

    def record_refusal(self, message: str) -> None:
        """Log and record a budget refusal; the run continues without the step."""
        _LOG.error(message)
        self.result.notes.append(f"REFUSED: {message}")

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def verify_instruments(self) -> None:
        """Identify every instrument and confirm clean error queues."""
        for instrument in self.station.all_instruments():
            _LOG.info("%s: %s", instrument.name, instrument.idn())
            instrument.check_errors()

    def run(self) -> RunResult:
        """Execute the full sequence with guaranteed safe shutdown.

        Returns:
            The populated result container.

        Raises:
            PdnTestError: Whatever the sequence raised, re-raised *after*
                the station has been returned to a safe state.
        """
        from .load_transient import run_full_sequence  # local import breaks the cycle

        try:
            self.verify_instruments()
            run_full_sequence(self)
        finally:
            self.safe_shutdown()
        return self.result

    def abort(self) -> None:
        """Explicitly return everything to a safe state (alias with intent)."""
        _LOG.warning("abort requested: driving station to a safe state")
        self.safe_shutdown()

    def safe_shutdown(self) -> None:
        """Load off, then source off. Every step is individually guarded.

        Order matters: the electronic load must release the rails before the
        supply is removed, otherwise the load discharges the PDN through
        paths the board was never designed for.
        """
        station = self.station
        steps = [
            ("e-load transient off", station.eload.transient_off),
            ("e-load level to 0", lambda: station.eload.set_level(0.0)),
            ("e-load input off", station.eload.input_off),
            (
                "PSU channel output off",
                lambda: station.psu.channel_output(self.config.instruments.psu.channel, False),
            ),
            ("PSU master output off", lambda: station.psu.master_output(False)),
        ]
        for label, action in steps:
            try:
                action()
                _LOG.info("shutdown: %s", label)
            except Exception:
                # Deliberately broad: shutdown must attempt every remaining
                # step no matter what failed; the failure itself is preserved
                # in the log, never swallowed silently.
                _LOG.exception("shutdown step failed: %s (continuing)", label)
