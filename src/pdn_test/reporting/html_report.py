"""HTML run report.

Plots are referenced relatively out of the run directory's own ``plots/``
subdirectory rather than base64-embedded. Embedding made one self-contained
file, but at ~3 MB — 98% of it image payload — which no diff tool and no
GitHub blob view will render. The report and its ``plots/`` directory now
travel together as a unit: move the run directory, not the file alone.
Layout is a plain engineering document — provenance first, verdicts
everywhere, uncertainty visible.
"""

from __future__ import annotations

import html
import logging
import math
from pathlib import Path

from ..results import ConditionSummary, MeasurementRow, RunResult

_LOG = logging.getLogger("pdn_test.reporting.html")

_CSS = """
body { font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
       margin: 2em auto; max-width: 1100px; padding: 0 1em; color: #1a1a1a; }
h1 { font-size: 1.5em; border-bottom: 2px solid #1a1a1a; padding-bottom: 0.3em; }
h2 { font-size: 1.2em; margin-top: 2em; border-bottom: 1px solid #bbb; }
h3 { font-size: 1.0em; margin-top: 1.5em; }
table { border-collapse: collapse; font-size: 0.85em; margin: 0.8em 0; }
th, td { border: 1px solid #ccc; padding: 0.3em 0.6em; text-align: right; }
th { background: #f0f0f0; text-align: center; }
td.l, th.l { text-align: left; }
.chip { display: inline-block; padding: 0.1em 0.6em; border-radius: 3px;
        font-weight: 600; font-size: 0.9em; }
.pass { background: #dcefdc; color: #1b5e20; }
.fail { background: #f5d5d2; color: #8e1b12; }
.info { background: #e8e8e8; color: #444; }
.banner { padding: 0.6em 1em; border-radius: 4px; margin: 1em 0; font-weight: 600; }
.banner.sim { background: #fff3d6; border: 1px solid #d9a400; color: #6b5000; }
.banner.pass { background: #dcefdc; border: 1px solid #1b5e20; color: #1b5e20; }
.banner.fail { background: #f5d5d2; border: 1px solid #8e1b12; color: #8e1b12; }
img { max-width: 100%; border: 1px solid #ddd; margin: 0.5em 0; }
.note { color: #6b5000; }
code { background: #f4f4f4; padding: 0.05em 0.3em; }
"""


def _esc(text: object) -> str:
    return html.escape(str(text))


def _num(value: float | None, digits: int = 6) -> str:
    """Format a number for a table cell; blank for None, 'n/a' for NaN."""
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return "n/a"
    return f"{value:.{digits}g}"


def _verdict_chip(passed: bool | None) -> str:
    if passed is None:
        return '<span class="chip info">INFO</span>'
    if passed:
        return '<span class="chip pass">PASS</span>'
    return '<span class="chip fail">FAIL</span>'


def _plot_src(path: Path) -> str:
    """Relative src for a plot, as seen from report.html in the run directory.

    The report sits at ``<run>/report.html`` and its figures at
    ``<run>/plots/*.png``, so the reference is ``plots/<name>``. Derived from
    the path itself rather than hardcoded, so renaming the subdirectory keeps
    the link correct.
    """
    return f"{path.parent.name}/{path.name}"


def _measurement_table(rows: list[MeasurementRow]) -> str:
    parts = [
        "<table><tr>"
        "<th class='l'>test</th><th>step</th><th>capture</th><th>value</th><th>unit</th>"
        "<th>spec low</th><th>spec high</th><th>guard low</th><th>guard high</th>"
        "<th>U (k=2)</th><th>verdict</th><th class='l'>note</th></tr>"
    ]
    for r in rows:
        parts.append(
            f"<tr><td class='l'>{_esc(r.test)}</td><td>{_esc(r.step)}</td>"
            f"<td>{'' if r.capture is None else r.capture}</td>"
            f"<td>{_num(r.value)}</td><td>{_esc(r.unit)}</td>"
            f"<td>{_num(r.spec_low)}</td><td>{_num(r.spec_high)}</td>"
            f"<td>{_num(r.guard_low)}</td><td>{_num(r.guard_high)}</td>"
            f"<td>{_num(r.expanded_uncertainty, 3)}</td>"
            f"<td>{_verdict_chip(r.passed)}</td><td class='l'>{_esc(r.note)}</td></tr>"
        )
    parts.append("</table>")
    return "".join(parts)


def _summary_table(summaries: list[ConditionSummary]) -> str:
    parts = [
        "<table><tr>"
        "<th class='l'>metric</th><th>unit</th><th>n</th><th>mean</th><th>std</th>"
        "<th>min</th><th>max</th><th>pass</th><th>verdict</th>"
        "<th class='l'>note</th></tr>"
    ]
    for s in summaries:
        # Pass counts are quoted against the number of captures actually
        # judged, never against n_total: a metric that was unmeasurable on
        # some captures must not read as though it had been assessed on all
        # of them, in either direction.
        n_pass = "" if s.n_pass is None else f"{s.n_pass}/{s.n_judged or s.n_total}"
        # Both qualifiers can apply at once; neither is allowed to hide the
        # other.
        notes = []
        if s.unmeasurable:
            notes.append(f"{s.unmeasurable} of {s.n_total} captures not measurable")
        if s.note:
            notes.append(s.note)
        note = "; ".join(notes)
        chip = {"PASS": True, "FAIL": False}.get(s.verdict)
        parts.append(
            f"<tr><td class='l'>{_esc(s.metric)}</td><td>{_esc(s.unit)}</td>"
            f"<td>{s.stats.n}</td><td>{_num(s.stats.mean, 5)}</td>"
            f"<td>{_num(s.stats.std, 3)}</td><td>{_num(s.stats.minimum, 5)}</td>"
            f"<td>{_num(s.stats.maximum, 5)}</td><td>{n_pass}</td>"
            f"<td>{_verdict_chip(chip)}</td><td class='l'>{_esc(note)}</td></tr>"
        )
    parts.append("</table>")
    return "".join(parts)


def render_report(result: RunResult) -> str:
    """Build the full HTML document as a string."""
    prov = result.provenance
    out: list[str] = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>",
        f"<title>PDN load-transient report {_esc(prov.run_id)}</title>",
        f"<style>{_CSS}</style></head><body>",
        f"<h1>PDN load-transient test report — {_esc(prov.board_model)} "
        f"({_esc(prov.board_serial)})</h1>",
    ]

    if prov.simulated:
        out.append(
            "<div class='banner sim'>SIMULATED RUN — no hardware was involved; "
            "waveforms are synthesised by the virtual board model.</div>"
        )
        # Gated on `simulated` because it is a statement about the virtual
        # board's fitted parameter. On a hardware run there is no fitted
        # coefficient and the paragraph would be false.
        out.append(
            "<p class='note'><b>What this does and does not establish.</b> "
            "The 137 mV/A input sag coefficient is a fitted parameter. It was "
            "chosen to reproduce the reported failure rate of roughly 3 captures "
            "in 10, on a model that was given a degraded input node as an input "
            "assumption. This run therefore demonstrates that a degraded input "
            "node reproduces the observed symptom, and that the CH2 measurement "
            "discriminates input starvation from poor converter response. It does "
            "not establish that the real SN-017's input node is degraded. That "
            "conclusion was an input to the simulation, not an output of it.</p>"
        )
    passed, failed, info = result.counts()
    if result.overall_pass:
        out.append(
            f"<div class='banner pass'>OVERALL PASS — {passed} judged measurements, "
            f"0 failures ({info} informational).</div>"
        )
    else:
        out.append(
            f"<div class='banner fail'>OVERALL FAIL — {failed} of {passed + failed} judged "
            f"measurements failed their guard-banded limits ({info} informational).</div>"
        )

    # Two runs of the identical plan produce the same total row count but can
    # differ in how many of those rows were judged, because an unmeasurable
    # metric is recorded informational rather than counted either way. Stated
    # here because a reviewer diffing two reports would otherwise read the
    # difference in judged totals as a bug.
    ring_judged = sum(1 for r in result.rows if r.test == "ringing_freq" and r.passed is not None)
    ring_info = sum(1 for r in result.rows if r.test == "ringing_freq" and r.passed is None)
    out.append(
        f"<p class='note'><b>Judged vs informational.</b> This run produced "
        f"{passed + failed + info} rows in total: {passed + failed} judged and {info} "
        f"informational, the latter including {ring_info} of the {ring_judged + ring_info} "
        f"ringing-frequency rows, which returned no measurable ring and are therefore "
        f"recorded informational rather than counted as a pass or a fail. Two boards "
        f"running the identical plan give the same total row count but different judged "
        f"totals — on a dropout-limited rail the clamped output suppresses the ring, "
        f"moving those rows from judged to informational — so compare total rows, not "
        f"judged rows, when diffing two runs.</p>"
    )

    out.append("<h2>Provenance</h2><table>")
    prov_rows = [
        ("Run ID", prov.run_id),
        ("Timestamp (UTC)", prov.timestamp_utc),
        ("Git commit", prov.git_commit),
        ("Operator", prov.operator),
        ("Board model", prov.board_model),
        ("Board serial", prov.board_serial),
        ("Simulated", prov.simulated),
        ("Package version", prov.package_version),
        ("Python", prov.python_version),
        ("Host", prov.hostname),
    ] + [(f"SHA-256 {name}", digest) for name, digest in prov.config_hashes.items()]
    for key, value in prov_rows:
        out.append(
            f"<tr><td class='l'><b>{_esc(key)}</b></td><td class='l'>{_esc(value)}</td></tr>"
        )
    out.append("</table>")

    if result.notes:
        out.append("<h2>Run notes and warnings</h2><ul>")
        out.extend(f"<li class='note'>{_esc(note)}</li>" for note in result.notes)
        out.append("</ul>")

    rails = sorted({r.rail for r in result.rows})
    lines = sorted({r.line_v for r in result.rows})
    for rail in rails:
        out.append(f"<h2>Rail {_esc(rail)}</h2>")
        for line_v in lines:
            rail_rows = [r for r in result.rows if r.rail == rail and r.line_v == line_v]
            if not rail_rows:
                continue
            out.append(f"<h3>Line {_num(line_v, 3)} V — DC and ripple</h3>")
            static_rows = [r for r in rail_rows if r.capture is None]
            out.append(_measurement_table(static_rows))

            cond_summaries = [s for s in result.summaries if s.rail == rail and s.line_v == line_v]
            steps = sorted({s.step for s in cond_summaries})
            for step in steps:
                out.append(f"<h3>Line {_num(line_v, 3)} V — transient step {_esc(step)}</h3>")
                out.append(_summary_table([s for s in cond_summaries if s.step == step]))
                for plot in result.plots:
                    if plot.rail == rail and plot.line_v == line_v and plot.step == step:
                        out.append(
                            f"<img src='{_plot_src(plot.path)}' "
                            f"alt='{_esc(plot.caption)}'><br>"
                            f"<small>{_esc(plot.caption)}</small>"
                        )

    if result.uncertainty_examples:
        out.append("<h2>Measurement uncertainty budgets</h2>")
        out.append(
            "<p>Combined standard uncertainty u<sub>c</sub> is the quadrature sum of the "
            "components; expanded uncertainty U = k·u<sub>c</sub>. Pass/fail limits above "
            "are the spec limits guard-banded inward by U.</p>"
        )
        for label, unc in result.uncertainty_examples:
            out.append(f"<h3>{_esc(label)}</h3><table>")
            out.append(
                "<tr><th class='l'>component</th><th>u</th><th class='l'>distribution</th>"
                "<th class='l'>basis</th></tr>"
            )
            for comp in unc.components:
                out.append(
                    f"<tr><td class='l'>{_esc(comp.name)}</td><td>{_num(comp.u, 4)}</td>"
                    f"<td class='l'>{_esc(comp.distribution)}</td>"
                    f"<td class='l'>{_esc(comp.note)}</td></tr>"
                )
            out.append(
                f"<tr><td class='l'><b>combined u_c</b></td><td><b>{_num(unc.u_c, 4)}</b></td>"
                f"<td class='l'></td><td class='l'></td></tr>"
                f"<tr><td class='l'><b>expanded U (k={_num(unc.k, 3)})</b></td>"
                f"<td><b>{_num(unc.expanded, 4)}</b></td>"
                f"<td class='l'></td><td class='l'></td></tr>"
            )
            out.append("</table>")

    out.append(
        "<hr><p><small>Generated by pdn-transient-test "
        f"{_esc(prov.package_version)} at {_esc(prov.timestamp_utc)}; "
        f"git {_esc(prov.git_commit)}.</small></p></body></html>"
    )
    return "".join(out)


def write_report(path: Path, result: RunResult) -> Path:
    """Render and write the report; returns the path written."""
    path.write_text(render_report(result), encoding="utf-8")
    _LOG.info("wrote report %s", path)
    return path
