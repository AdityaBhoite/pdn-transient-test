"""Waveform figures for transient conditions.

One figure per condition: the load-increase captures overlaid on three
stacked panels (rail deviation, input node, load current) with the
guard-banded limits drawn where they apply. Repeated captures of the same
condition share one hue; captures that failed their guard-banded limits are
drawn in the reserved status red so a failure is visible at a glance without
being colour-alone (the caption and tables carry the counts).
"""

from __future__ import annotations

import logging
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # file output only; must work headless (CI, bare laptops)

import matplotlib.pyplot as plt
import numpy as np

from ..results import CaptureWaveforms

_LOG = logging.getLogger("pdn_test.reporting.plots")

_PASS_COLOR = "#3b6ecc"
_FAIL_COLOR = "#c8443c"
_CURRENT_COLOR = "#2a7f62"
_LIMIT_COLOR = "#444444"
_GRID_KW = {"color": "#d9d9d9", "linewidth": 0.6}


def _baseline(t: np.ndarray, v: np.ndarray) -> float:
    """Display baseline: mean of the last 20% of the pre-trigger window."""
    pre = v[t < 0.0]
    n = max(1, int(round(len(pre) * 0.2)))
    return float(np.mean(pre[-n:]))


def plot_transient_condition(
    path: Path,
    title: str,
    captures: list[CaptureWaveforms],
    deviation_guard_limit_v: float | None,
    sag_guard_limit_v: float | None,
) -> Path:
    """Render one condition's load-increase captures to a PNG.

    Args:
        path: Output file.
        title: Figure title (rail, line voltage, step).
        captures: Capture waveforms; only rising captures are drawn.
        deviation_guard_limit_v: Guard-banded undershoot limit (drawn as a
            line below baseline on the rail panel), or None.
        sag_guard_limit_v: Guard-banded input-sag limit, or None.

    Returns:
        The path written.
    """
    rising = [c for c in captures if c.rising]
    if not rising:
        raise ValueError("no rising captures to plot")

    fig, (ax_rail, ax_in, ax_i) = plt.subplots(
        3, 1, sharex=True, figsize=(8.0, 7.0), height_ratios=[2.0, 1.4, 1.0]
    )
    n_rail_fail = sum(1 for c in rising if not c.passed)
    n_input_fail = sum(1 for c in rising if not c.input_passed)

    def _style(ok: bool) -> dict:
        return {
            "color": _PASS_COLOR if ok else _FAIL_COLOR,
            "alpha": 0.45 if ok else 0.85,
            "linewidth": 0.9,
            "zorder": 2 if ok else 3,
        }

    for capture in rising:
        t_us = capture.t * 1e6
        ax_rail.plot(
            t_us,
            (capture.v_rail - _baseline(capture.t, capture.v_rail)) * 1e3,
            **_style(capture.passed),
        )
        ax_in.plot(
            t_us,
            (capture.v_input - _baseline(capture.t, capture.v_input)) * 1e3,
            **_style(capture.input_passed),
        )
        ax_i.plot(t_us, capture.i_load_a, color=_CURRENT_COLOR, alpha=0.45, linewidth=0.9)

    if deviation_guard_limit_v is not None:
        limit_mv = -deviation_guard_limit_v * 1e3
        ax_rail.axhline(limit_mv, color=_LIMIT_COLOR, linestyle="--", linewidth=1.0)
        ax_rail.annotate(
            f"guard-banded limit ({limit_mv:.0f} mV)",
            xy=(0.99, limit_mv),
            xycoords=("axes fraction", "data"),
            ha="right",
            va="bottom",
            fontsize=8,
            color=_LIMIT_COLOR,
        )
    if sag_guard_limit_v is not None:
        limit_mv = -sag_guard_limit_v * 1e3
        ax_in.axhline(limit_mv, color=_LIMIT_COLOR, linestyle="--", linewidth=1.0)
        ax_in.annotate(
            f"sag limit ({limit_mv:.0f} mV)",
            xy=(0.99, limit_mv),
            xycoords=("axes fraction", "data"),
            ha="right",
            va="bottom",
            fontsize=8,
            color=_LIMIT_COLOR,
        )

    ax_rail.set_ylabel("rail deviation (mV)")
    ax_in.set_ylabel("input node (mV)")
    ax_i.set_ylabel("load current (A)")
    ax_i.set_xlabel("time from step edge (us)")

    subtitle = (
        f"rail metrics: {len(rising) - n_rail_fail}/{len(rising)} captures pass; "
        f"input sag: {len(rising) - n_input_fail}/{len(rising)} pass"
    )
    if n_rail_fail or n_input_fail:
        subtitle += " (failing captures in red)"
    ax_rail.set_title(f"{title}\n{subtitle}", fontsize=10)

    for ax in (ax_rail, ax_in, ax_i):
        ax.grid(True, **_GRID_KW)
        ax.set_axisbelow(True)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        ax.tick_params(labelsize=8)

    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=110)
    plt.close(fig)
    _LOG.debug("wrote plot %s", path)
    return path
