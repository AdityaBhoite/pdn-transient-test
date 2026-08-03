# T4 — Power sequencing and PGood

Long-form procedure for matrix row T4.

> **Review status — read this first.** This procedure is **not implemented in
> this repository** and is substantially constructed rather than derived. The
> code enforces *instrument* sequencing (source current limit before output
> enable, load off before source off) and it captures PGood during T9, but it
> performs **no rail-sequencing measurement on the DUT**. The rail order,
> timing windows and monotonicity criteria below are written from the PDN
> topology and general practice. **Check every acceptance number in §6 against
> the annexure before using this on hardware.** Values marked `[TBD-ANNEXURE]`
> have no source in this repository.

## 1. Purpose

Establish that the PDN rails come up and go down in the intended order, that
each rail is monotonic through its ramp, that no rail overshoots on start-up,
and that PGood asserts and deasserts consistently with the rails it reports on.

## 2. Topology and the order it implies

```
+5V_Reg ──> U19 (TPSM33625, 1 MHz buck) ──> +3V6 ──┬──> U7  (TPSM82822) ──> +3V3
                                                    ├──> U?? (TPSM82822) ──> +1V8
                                                    └──> U?? (TPS7A4501 LDO) ──> +2V5
```

+3V6 is the intermediate rail; +1V8, +3V3 and +2V5 all derive from it. The
topology therefore *requires* +3V6 to lead all three downstream rails on
start-up and to trail them on shutdown. It does **not** by itself fix the order
among +1V8, +3V3 and +2V5 — that is an enable-network question.
`[TBD-ANNEXURE]`: intended order and required skew among the three downstream
rails.

## 3. Equipment

| Instrument | Role | Notes |
|---|---|---|
| Keithley 2230-30-1 | +5V_Reg source | **CH3** (6 V / 5 A). CH1/CH2 are 30 V / 1.5 A and cannot supply the required current. |
| Keysight DSOX6004A | 4-channel capture | 1 MΩ input, DC coupling for this test. Bandwidth limits are **20 MHz and 200 MHz**. |
| Keysight N2894A | Passive probes, 10:1, 9.5 pF | See T9 §4 for ground-lead requirements. |
| Keithley 2380 | Static load | Set and left static; no dynamic stimulus in this test. |

Four rails and PGood exceed the scope's four channels. Run in two passes with a
common trigger reference (see §5), or use a second scope.

## 4. Probing

**DC coupling throughout** — this test is about absolute levels and timing, not
ripple. AC coupling would destroy the measurement.

| Pass | CH1 | CH2 | CH3 | CH4 |
|---|---|---|---|---|
| A | +5V_Reg | +3V6 | +3V3 | PGood |
| B | +5V_Reg | +1V8 | +2V5 | PGood |

+5V_Reg and PGood appear in both passes as the common time reference.

Vertical scales: set so each rail's full ramp fits without clipping. A clipped
ramp cannot be assessed for monotonicity.

## 5. Procedure

### 5.1 Start-up

1. Apply the static loads for all rails. `[TBD-ANNEXURE]`: whether T4 is
   specified at no load, light load, or full load — the answer changes both the
   ramp shape and the sequencing margin. Run at minimum the light-load and
   full-load cases.
2. With the 2230 output **off**, program CH3 to the line level and set the
   current limit to 4.0 A. Current limit is programmed **before** output enable,
   always.
3. Arm the scope: single-shot, trigger on **+5V_Reg rising** through 1.0 V, DC
   coupled, with enough pre-trigger to capture the quiescent state. Timebase set
   so the entire ramp of the slowest rail fits in one record.
4. Enable the channel output, then the master output.
5. Capture. Record for each rail: time from the +5V_Reg trigger to 10 % and to
   90 % of final value, ramp monotonicity, peak overshoot above final value, and
   time to PGood assertion.
6. Repeat at 4.75, 5.00 and 5.25 V.

### 5.2 Shutdown

1. From the steady state reached above, arm the scope on **+5V_Reg falling**.
2. Disable the master output.
3. Capture. Record the order in which rails collapse and the time from PGood
   deassertion to each rail leaving its tolerance band.

### 5.3 Brown-out / UVLO

`[TBD-ANNEXURE]`: whether T4 includes a line-dip case. If it does, ramp
+5V_Reg down slowly and record the input voltage at which each rail leaves
regulation and at which PGood deasserts, then ramp back up and record the
recovery thresholds. Note any hysteresis.

## 6. Acceptance criteria

**Every number in this table needs annexure confirmation.**

| Criterion | Requirement | Source |
|---|---|---|
| +3V6 leads +1V8/+3V3/+2V5 on start-up | Required | Topology |
| +3V6 trails +1V8/+3V3/+2V5 on shutdown | Required | Topology |
| Order among +1V8, +3V3, +2V5 | `[TBD-ANNEXURE]` | — |
| Skew between adjacent rails | `[TBD-ANNEXURE]` | — |
| Ramp monotonicity | No decreasing interval during the ramp | General practice |
| Start-up overshoot | `[TBD-ANNEXURE]`; in the absence of a figure, no rail may exceed its +5 % tolerance at any point | Rail tolerance |
| Time to all-rails-good | `[TBD-ANNEXURE]` | — |
| PGood asserts only after its rail is in band | Required | Definition of PGood |
| PGood deasserts before its rail leaves band on shutdown | Required | Definition of PGood |

## 7. PGood

PGood is captured on CH4 during T9 and judged there against a **1.5 V logic
threshold** (`analysis/transient.py::pgood_deasserted`), with the criterion that
it must never deassert during a load step.

That is a *transient* criterion and is not sufficient for T4. T4 additionally
needs the assertion and deassertion **thresholds and timing** relative to the
rail, which the T9 automation does not measure.

`[TBD-ANNEXURE]`: PGood assertion threshold, deassertion threshold, hysteresis,
and deglitch time. `[TBD-SCHEMATIC]`: which rail(s) each PGood pin reports on,
and whether the PGood signals are wire-OR'd.

## 8. What this repository does and does not enforce

**Enforced in code and covered by tests:**

- Source current limit is programmed before output enable.
- Shutdown order: e-load transient off → level 0 → input off → PSU channel
  output off → PSU master output off.
- Shutdown runs on every exit path, including a mid-sequence crash, via
  `try/finally`.
- The e-load input is forced off before every re-cable prompt.

**Not implemented:**

- Any measurement of DUT rail sequencing, ramp timing, monotonicity or
  start-up overshoot.
- PGood assertion/deassertion thresholds and timing.
- Brown-out and UVLO thresholds.

The simulation models PGood as a comparator at 92 % of nominal with a 12 µs
deglitch, and treats the PDN as down below a 4.0 V input. **Those are modelling
choices, not measurements**, and must not be quoted as DUT characteristics.

## 9. Records

Per line level and load case: the scope captures for both passes, the extracted
timing table (10 %/90 % times, skews, overshoot, PGood timing), the load
configuration, and the pass/fail against §6. Record the scope configuration and
probe/ground-lead setup alongside, as for T9.
