# T9 — Load transient response

Long-form procedure for matrix row T9. This is the test this repository
automates; `python scripts/run_test.py` executes it in full.

Every limit, level and channel assignment below is taken from
`config/rails.yaml` and `src/pdn_test/sequence/load_transient.py`. If the two
disagree, the config is authoritative and this document is stale.

## 1. Purpose

Establish that each PDN rail holds regulation through a step change in its own
load current, and — the reason for the dual capture — distinguish a converter
that responds poorly from a converter whose *input* collapsed underneath it.
Measuring the rail alone cannot separate those two cases.

## 2. Equipment

| Instrument | Role | Notes |
|---|---|---|
| Keithley 2230-30-1 | +5V_Reg source | **CH3 only** (6 V / 5 A). CH1/CH2 are 30 V / 1.5 A and cannot supply the ~2.1 A worst case. |
| Keithley 2380 | Dynamic load on the rail under test | See the di/dt limitation in §7. |
| Keysight DSOX6004A | 4-channel capture | 1 MΩ input. Hardware bandwidth limits are **20 MHz and 200 MHz** — there is no 100 MHz option. |
| Keysight N2894A | Passive probes, 10:1, 9.5 pF | Ground-lead length matters; see §4. |
| Keithley DMM6500 | DC setpoint check | DC voltage is a 2-wire measurement. The instrument's 4-wire function applies to **resistance only**. |
| Current probe or shunt on the e-load lead | CH3 current monitor | Must be calibrated — see §3. |

## 3. Current monitoring — calibrate before use

Keithley publishes **no scale factor and no bandwidth** for the 2380's current
monitor output. It cannot be assumed to be 1 V/A, and its bandwidth cannot be
assumed adequate for a transient edge.

Before any T9 run:

1. Apply a known DC current (use the 2380's own readback plus a DMM in series,
   or a calibrated shunt).
2. Measure the monitor output at that current on the scope.
3. Compute V/A and enter it as `instruments.scope.current_monitor_v_per_a` in
   `config/instruments.yaml`. The shipped value of 1.0 is a **placeholder**.
4. Record the calibration current, the measured output, and the date in the run
   record.

The monitor feeds both the trigger level and the measured di/dt, so an
uncalibrated scale factor corrupts the edge detection and every di/dt number.

## 4. Probing

| Channel | Connect to | Coupling | Scale |
|---|---|---|---|
| CH1 | Rail under test, at its output capacitor sense point | AC | 50 mV/div |
| CH2 | **The rail's input node, at the converter's input pins** | AC | 100 mV/div |
| CH3 | Load current monitor (see §3) | DC | Trigger source |
| CH4 | PGood of the rail under test | DC | 1 V/div |

CH2 placement is the whole point of the test. Probe at the converter's input
pins, **not** at U19's output — local input decoupling problems are only
visible at the pins. For +1V8, +3V3 and +2V5 the input node is +3V6; for +3V6
it is +5V_Reg at U19's input.

**Ground leads.** Use a short ground spring, not the standard alligator lead.
The N2894A's 9.5 pF tip capacitance with a 150 mm ground lead (~150 nH at
Keysight's published 25 nH/inch) resonates the probe loop at approximately
**133 MHz**. Ringing at or near that frequency is the probe, not the board.

## 5. Load levels and the +3V6 budget

Current drawn from any downstream rail reflects into +3V6:

```
I_3V6 = I_2V5 + 0.556 * I_1V8 + 1.014 * I_3V3   (+ any direct +3V6 load)
```

At the annexure per-rail maxima this sums to **6.2 A against U19's 2.5 A
rating**, so the rails cannot be loaded at their maxima simultaneously. The
step levels are chosen so that (statics on the other rails) + (step high level
on the rail under test) stays inside 2.5 A.

| Rail | Step maximum | Static load when not under test | Notes |
|---|---|---|---|
| +3V6 | 1.5 A | 0.0 A | Annexure 2.5 A exceeds the budget once statics are applied |
| +1V8 | 3.0 A | 0.30 A | Exceeds the 2.0 A device rating; run as specified, log a warning, do **not** clamp |
| +3V3 | 2.0 A | 0.40 A | Annexure 3.0 A would reflect 3.06 A into +3V6 — refused |
| +2V5 | 1.5 A | 0.15 A | |

Two step profiles per rail: **50→100 %** and **10→90 %** of the step maximum.

The budget is recomputed and enforced immediately before every step. A step
that would exceed 2.5 A is refused, logged with the per-rail breakdown, and the
run continues with the remaining conditions. The stimulus never reaches an
instrument.

## 6. Procedure

For each rail, for each line level (4.75 / 5.00 / 5.25 V):

1. **Re-cable with the load off.** Force the e-load input off before moving any
   connection. Loads are never moved live.
2. **Source setup.** Program the 2230 CH3 current limit to 4.0 A **before**
   enabling the output. Then enable channel output, then master output. Set the
   line level and allow 200 ms to settle.
3. **DC setpoint check.** DMM6500, mean of 5 readings at the rail's static
   check load, NPLC 1.0, 10 V range. Judge against nominal +/-5 %.
4. **Ripple.** See [T8](T8_ripple.md); it runs at each line level as part of
   the same pass.
5. **Reflected-current budget check** — before the step is applied.
6. **Transient captures.** For each step profile: 10 load-increase and 10
   load-decrease events at 100 Hz repetition, 50 % duty, captured on all four
   channels. Timebase 50 µs/div (500 µs window), trigger positioned to give
   100 µs of pre-step baseline and 400 µs post-step.
7. **Record the achieved di/dt from CH3** — never the programmed slew. See §7.
8. **Drain and check the instrument error queues** after each rail.

**Shutdown, every exit path including a crash:** e-load transient off → e-load
level to 0 → e-load input off → PSU channel output off → PSU master output off.
The load must release the rails before the supply is removed, or the load
discharges the PDN through paths the board was never designed for.

## 7. The di/dt limitation — record it, do not claim it

**The achieved edge rate is set by the 2380 itself, not by the cabling.** The
2380's minimum rise time is around **20 µs**, and on its low current range the
slew rate is capped at **0.25 A/µs**. That is the floor on achievable di/dt
regardless of how the fixture is built. Harness inductance adds to it but is
not the dominant term.

Consequences:

- Always record the **measured** di/dt from CH3. The programmed slew is not
  what the DUT sees.
- At these edge rates the test characterises **the harness and the load as much
  as the board**. It is a repeatable production screen — same fixture, same
  load, same edge every time — not a characterisation of the converters' true
  transient response.
- For engineering characterisation of the converter itself, the correct
  instrument is a board-mounted MOSFET slammer (logic-driven FET plus
  low-inductance resistor at the point of load, di/dt in the tens of A/µs).
- Acceptance limits derived from this rig are only comparable to other results
  from **this same rig**.

## 8. Measurement definitions

Defined precisely in `src/pdn_test/analysis/transient.py`:

- **Baseline** — mean of the last 20 % of the pre-step window.
- **Undershoot / overshoot** — worst deviation from baseline after the edge, on
  the load-increase / load-decrease edge respectively.
- **Recovery time** — edge to the **last** sample outside a +/-1 % band around
  the post-step steady state. Last, not first: a waveform that re-enters the
  band and leaves again has not recovered. If the deviation never reaches the
  band edge, recovery is zero by definition and the row says so explicitly.
- **Input sag** — baseline-to-minimum dip of the input node on CH2.
- **Ringing** — frequency and damping of the post-step residual. Returns "no
  measurable ring" where the response is overdamped or dropout-limited; that is
  recorded as informational, never as a pass.

## 9. Acceptance criteria

| Metric | Limit | Judged per |
|---|---|---|
| Rail deviation (under/overshoot) | +/-5 % of nominal | Each capture; 10/10 must pass |
| Recovery time | 200 µs — **provisional** | Each capture; 10/10 must pass |
| Input sag, +3V3 | 85 mV | Each capture; 10/10 must pass |
| Input sag, other rails | Recorded, not judged | — |
| Ringing frequency | Golden reference +/-20 % — **provisional** | Each measurable capture |
| PGood | Must never deassert | Every capture, both edges |

**The +3V3 input-sag limit of 85 mV** is the dropout margin: the converter
needs `3.285 V + 2.0 A × 120 mΩ = 3.525 V` at its input, and +3V6 nominal is
3.610 V. A sag beyond 85 mV during the step puts the converter into dropout.

**The 200 µs recovery limit is provisional**, taken from the test
specification. The production limit should be golden-population mean + 3σ once
a population exists. On the committed simulated run the worst mean + 3σ across
all 48 conditions is 16.5 µs — an order of magnitude inside the provisional
limit, which is exactly why it must be replaced with a number from hardware
rather than kept because it looks safe.

Pass/fail uses **spec limit minus expanded uncertainty U (k = 2)**, not the raw
limit. Both verdicts are recorded on every row.

## 10. Records

Per run: `measurements.csv` (one row per condition/capture/metric with its own
limits, U, and both verdicts), `summary.csv`, `run_info.json` (provenance —
commit, config SHA-256s, operator, board, timestamps), `report.html`, per-
condition `.npz` waveform archives, PNG figures, and a DEBUG log of every SCPI
transaction.

Also record, because the automation cannot capture them: current-monitor
calibration (§3), probe and ground-lead configuration (§4), fixture/harness
identification, and ambient temperature.
