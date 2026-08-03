# T8 — Output ripple and noise

Long-form procedure for matrix row T8. The measurement itself is automated as a
sub-step of the main run (`_run_ripple_check` in
`src/pdn_test/sequence/load_transient.py`); this document covers the full
procedure including the probing requirements the automation cannot enforce.

> **Review status.** Limits, scope settings and the dual-bandwidth convention
> are taken from `config/rails.yaml` and committed code. The probing and
> environment sections (§4, §7) are standard ripple-measurement practice rather
> than repository content — check them against the annexure before use.

## 1. Purpose

Establish that each rail's output ripple and noise is within limits at the
specified load, across the line range.

## 2. Equipment

| Instrument | Role | Notes |
|---|---|---|
| Keithley 2230-30-1 | +5V_Reg source | **CH3** (6 V / 5 A). CH1/CH2 are 30 V / 1.5 A. |
| Keithley 2380 | Static load | DC mode; no dynamic stimulus in this test. |
| Keysight DSOX6004A | Vpp measurement | 1 MΩ input. Hardware bandwidth limits are **20 MHz and 200 MHz** — there is no 100 MHz option. |
| Keysight N2894A | Passive probe, 10:1, 9.5 pF | Ground spring mandatory; see §4. |

## 3. Limits

Per-rail rather than a single blanket figure. Each switching rail is held to
roughly 1 % of its own nominal; +2V5 is held tighter at ~0.5 % because it is an
LDO feeding noise-sensitive analog loads and has no switching ripple of its own.

| Rail | Nominal | Limit | % of nominal |
|---|---|---|---|
| +3V6 | 3.610 V | 36 mV p-p | 1.00 % |
| +1V8 | 1.800 V | 18 mV p-p | 1.00 % |
| +3V3 | 3.285 V | 33 mV p-p | 1.00 % |
| +2V5 | 2.493 V | 12 mV p-p | 0.48 % |

All four sit inside the assessment's blanket "<50 mV p-p", so a rail passing
here also passes that figure; the deviation can only fail a rail earlier, never
let one through. The rationale is recorded in `config/rails.yaml` above the
rails block.

These limits remain **provisional** pending a derivation from downstream load
sensitivity.

## 4. Probing — this dominates the result

Ripple measurement is a probing problem before it is an instrument problem.

- **Ground spring, not the alligator lead.** The N2894A at 9.5 pF with a 150 mm
  ground lead (~150 nH at Keysight's published 25 nH/inch) resonates the probe
  loop near **133 MHz**. Anything seen at or around that frequency is the probe.
- Probe **at the rail's output capacitor sense point**, tip and ground spring
  across the capacitor terminals.
- **AC coupling**, 10 mV/div.
- Keep the probe loop area as small as physically possible. Re-seat and repeat
  if a reading looks anomalous — a bad ground contact reads as excess ripple.
- The uncertainty budget assumes a 10:1 passive probe. Substituting a 1:1 or an
  active probe invalidates the budget in `config/uncertainty.yaml`.

## 5. Procedure

For each rail, at each line level (4.75 / 5.00 / 5.25 V):

1. Set the static load for the rail under test to its `dc_check.load_a` value
   (+3V6 0.5 A, +1V8 0.3 A, +3V3 0.4 A, +2V5 0.15 A). Other rails carry their
   fixture statics.
2. Configure CH1: AC coupling, 10 mV/div, timebase 1 µs/div, edge trigger at
   0 V on CH1, acquisition type NORMal (not averaging — averaging removes the
   noise you are trying to measure).
3. **Capture at full bandwidth.** Digitize and read Vpp, 5 times. Record the
   mean.
4. **Capture with the 20 MHz limit enabled.** Digitize and read Vpp, 5 times.
   Record the mean.
5. Judge the **20 MHz-limited** mean against the limit in §3.

## 6. Why both bandwidths, every time

The 20 MHz ripple-measurement convention was established for converters
switching below 1 MHz. **+1V8 and +3V3 switch at 4 MHz**, where a 20 MHz limit
keeps only up to the fifth harmonic and hides real high-frequency content.

So both numbers are always recorded:

- The **20 MHz value is judged**, per convention, so the result is comparable
  to conventionally-measured parts.
- The **full-bandwidth value is recorded alongside as informational**, so the
  HF content the convention discards is still on the record and a reviewer can
  see how much was discarded.

Reporting only the 20 MHz number on a 4 MHz converter would be conventionally
correct and technically misleading. Reporting only the full-bandwidth number
would be incomparable to everyone else's data.

## 7. Known measurement limitations

- The scope's built-in Vpp measurement is used. It is noise-inclusive and
  slightly pessimistic by construction — it captures the worst excursion in the
  record, including single-sample noise.
- An 8-bit scope at 10 mV/div quantises at 0.3125 mV. Captures that clip the
  vertical range are flagged in the results as `CLIPPED` and their value is
  reported as a lower bound, never as an in-range number.
- Ripple varies with load; these limits are specified at the check load in §5
  only.

## 8. Acceptance

Each rail's 20 MHz-limited Vpp mean must be at or below its §3 limit, **minus
the expanded uncertainty U at k = 2**. Both the guard-banded and raw-spec
verdicts are recorded.

## 9. Records

Rows `ripple_20mhz` (judged) and `ripple_full_bw` (informational) per rail per
line level in `measurements.csv`, each with its uncertainty budget. Also record
the probe type, ground-lead configuration, and the load at which ripple was
measured.
