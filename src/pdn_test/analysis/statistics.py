"""Per-condition statistics across repeated captures."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class SummaryStats:
    """Summary of one metric across the repeats of a condition.

    NaN inputs (e.g. ringing on an overdamped response) are excluded;
    ``n`` counts the values actually used.
    """

    n: int
    mean: float
    std: float
    minimum: float
    maximum: float


def summarize(values: list[float]) -> SummaryStats:
    """Summarise a metric across repeats, ignoring NaNs.

    Args:
        values: One value per capture; NaN marks "not measurable".

    Returns:
        Sample statistics (std with ddof=1; NaN when fewer than two values).
    """
    arr = np.asarray(values, dtype=np.float64)
    arr = arr[~np.isnan(arr)]
    if len(arr) == 0:
        return SummaryStats(n=0, mean=math.nan, std=math.nan, minimum=math.nan, maximum=math.nan)
    std = float(np.std(arr, ddof=1)) if len(arr) >= 2 else math.nan
    return SummaryStats(
        n=int(len(arr)),
        mean=float(np.mean(arr)),
        std=std,
        minimum=float(np.min(arr)),
        maximum=float(np.max(arr)),
    )


def recommended_limit(stats: SummaryStats, n_sigma: float = 3.0) -> float:
    """Population-based limit proposal: mean + n_sigma * std.

    This is how the provisional 200 us recovery limit should eventually be
    replaced — from a golden-board population, not from a guess. NaN when
    the population is too small to have a standard deviation.
    """
    return stats.mean + n_sigma * stats.std
