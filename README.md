# pdn-transient-test

![CI](https://github.com/AdityaBhoite/pdn-transient-test/actions/workflows/ci.yml/badge.svg)

Automated load-transient test (annexure test T9) for a satellite payload power
distribution network, with a full simulation backend so the entire system runs,
end to end, on a machine with no instruments attached.

The PDN under test: a +5 V regulated input feeds U19 (TI TPSM33625, 1 MHz buck)
producing an intermediate +3V6 rail. Three regulators hang off +3V6 — two
TPSM82822 4 MHz bucks (+1V8, +3V3) and a TPS7A4501 LDO (+2V5). The test steps
each rail's load current with an electronic load while capturing the rail *and
its input node* on an oscilloscope simultaneously, then judges undershoot,
overshoot, recovery time, ringing, input sag and PGood against guard-banded
limits. The dual capture is the point: measuring the rail alone cannot
distinguish a converter that responds poorly from a converter whose input
collapsed underneath it.

## Quickstart (no hardware needed)

```
git clone <this repo>
cd pdn-transient-test
python -m venv .venv
.venv\Scripts\activate          # Windows      (POSIX: source .venv/bin/activate)
pip install -e ".[dev]"         # quotes matter on zsh, which globs the brackets
python scripts/run_test.py --simulate --board golden
```

That runs the full plan — 4 rails x 3 line voltages x 2 step profiles x 2x10
captures — in about 20 seconds and writes a timestamped directory under
`results/` containing `measurements.csv`, `summary.csv`, `run_info.json`,
`report.html` (self-contained, open it in a browser), per-condition waveform
archives (`.npz`) and PNG figures, and a DEBUG log with every SCPI transaction.

Then run the interesting board:

```
python scripts/run_test.py --simulate --board sn017 --seed 42
```

`sn017` is a virtual board that reproduces a reported field failure: it passes
DC and ripple everywhere, but fails the +3V3 load transient on roughly 3
captures in 10 at nominal line. See "The SN017 story" below.

Exit codes: `0` run complete and PASS, `2` configuration error, `3` run
complete but FAIL, `4` aborted on an instrument/safety error (the station is
driven to a safe state before exit). `--seed` makes a simulated run exactly
reproducible; `pytest` runs the test suite (~30 s).

## What the test does

This repository automates **T9**. Long-form bench procedures for T9 and for two
neighbouring rows of the qualification matrix are in
[`docs/procedures/`](docs/procedures/) — [T4 power sequencing and
PGood](docs/procedures/T4_sequencing.md), [T8 output ripple and
noise](docs/procedures/T8_ripple.md), [T9 load transient
response](docs/procedures/T9_transient.md). T9 and T8 are derived from the code
and config in this repository; T4 is a manual procedure and is not implemented
here.

Per rail, per line voltage (4.75 / 5.00 / 5.25 V — low line is where the +3V3
dropout-margin failure mode bites):

1. **DC setpoint check** — DMM6500, mean of 5 readings at a static check load,
   judged against nominal +/-5% guard-banded by the DMM accuracy budget.
2. **Ripple** — scope Vpp, captured **both** at full bandwidth and with the
   20 MHz limit, always. The 20 MHz convention was established for converters
   switching below 1 MHz; +1V8 and +3V3 switch at 4 MHz, where a 20 MHz limit
   keeps only the fifth harmonic. The limit applies to the 20 MHz value (per
   convention); the full-bandwidth value is recorded alongside, every time.
3. **Load transient** — for each step profile (50->100% and 10->90% of the
   configured per-rail maximum): the reflected-current budget is checked
   *before* the step is applied, then 10 load-increase and 10 load-decrease
   events are captured on all four scope channels and judged per capture.

### The reflected-current budget

Current drawn from a downstream rail reflects into +3V6 as

```
I_3V6 = I_2V5 + 0.556 * I_1V8 + 1.014 * I_3V3   (+ any direct +3V6 load)
```

(coefficients are `V_out / (V_in * eta)`, 90% assumed buck efficiency; the LDO
passes current 1:1). At the annexure per-rail maxima this sums to **6.2 A
against U19's 2.5 A rating** — the rails cannot be loaded simultaneously at
their maxima. The runner computes this before every load application and
refuses any step that exceeds the configured budget (default 2.5 A), with the
per-rail breakdown in the refusal message. The refused step is recorded and
the run continues; the stimulus never reaches an instrument.

### Measurement definitions

Defined precisely in `src/pdn_test/analysis/transient.py` (docstrings carry
the rationale); the load-bearing ones:

- **Baseline**: mean of the last 20% of the pre-step window.
- **Undershoot / overshoot**: worst deviation from baseline after the step
  edge, in volts and as % of nominal, on the load-increase / load-decrease
  edge respectively.
- **Recovery time**: step edge to the **last** sample outside a +/-1% band
  around the post-step steady state. Last, not first — a waveform that
  re-enters the band and leaves again has not recovered. The band is 1%
  rather than the 5% rail tolerance because the DC error budget already
  consumes ~2.5% of the 5%; a 1% band keeps the transient and DC budgets
  separable.
- **di/dt**: measured from the CH3 current waveform (10-90%), never the
  programmed slew — the 2380's own rise time (~20 us, and 0.25 A/us on the low
  current range) sets the floor on what the DUT actually sees.
- **Input sag**: baseline-to-minimum dip of the rail's input node on CH2
  during the step. For +3V3 this is judged against 85 mV: the converter needs
  3.285 V + 2.0 A x 120 mOhm = 3.525 V of input, and +3V6 nominal is 3.610 V.

The recovery limit (200 us) is a provisional working number taken from the
test specification. The production limit should be set from data — golden
population mean + 3 sigma — once one exists; `analysis/statistics.py` has the
helper (`recommended_limit`). For reference, across all 48 conditions of the
committed golden run the worst mean + 3 sigma is 16.5 us, an order of
magnitude inside the provisional limit — so on this rig 200 us would pass
almost anything, which is exactly why it must be replaced with a number
derived from real hardware rather than kept because it looks safe.

## Bench wiring

```mermaid
flowchart LR
    PSU["Keithley 2230-30-1<br/>CH3 (6 V / 5 A)"] -- "+5V_Reg force,<br/>twisted pair" --> IN
    subgraph DUT["PDN board + fixture"]
        IN["input connector"] --> U19["U19 buck 1 MHz<br/>+3V6"]
        U19 --> B1["+1V8 buck 4 MHz"]
        U19 --> B2["+3V3 buck 4 MHz"]
        U19 --> L1["+2V5 LDO"]
        B1 -.- J1["static load 0.30 A<br/>(jumpered)"]
        B2 -.- J2["static load 0.40 A<br/>(jumpered)"]
        L1 -.- J3["static load 0.15 A<br/>(jumpered)"]
    end
    ELOAD["Keithley 2380<br/>electronic load"] -- "rail under test,<br/>short twisted pair" --- DUT
    DMM["Keithley DMM6500"] -- "rail sense point,<br/>separate sense leads" --- DUT
    SCOPE["Keysight DSOX6004A"] -- "CH1..CH4 probes,<br/>see table" --- DUT
```

| Channel | Connects to | Coupling / scale |
|---|---|---|
| CH1 | Rail under test, at its output capacitor sense point | AC, 50 mV/div |
| CH2 | The rail's **input node at the converter's input pins** (+3V6 for 1V8/3V3/2V5; +5V_Reg at U19 for 3V6) | AC, 100 mV/div |
| CH3 | Load current monitor (current probe on the e-load lead) | DC; trigger source. **Scale factor must be calibrated** — see below |
| CH4 | PGood of the rail under test | DC |

Bench notes that matter:

- One 2380 serves as the dynamic load; the *other* rails carry fixture
  resistor static loads (composite profile A6). Each static resistor has a
  jumper; the operator opens the jumper of the rail being e-load tested. Both
  the statics and the step count toward the +3V6 budget and the runner
  includes both.
- The runner forces the e-load input off before every re-cable prompt; loads
  are never moved live.
- CH2 probes at the converter's input pins, not at U19's output — local input
  decoupling problems are only visible there (that placement is exactly what
  catches the SN017 defect).
- Shutdown order is enforced in code and covered by tests: load off before
  source off, source current limit programmed before output enable, and a
  `try/finally` guarantees safe shutdown on every exit path including
  mid-sequence crashes.
- **The CH3 current-monitor scale factor must be calibrated before a hardware
  run.** Keithley publishes no scale factor and no bandwidth for the 2380's
  monitor output, so the shipped `current_monitor_v_per_a: 1.0` is a
  placeholder. Apply a known DC current, measure the monitor output, and enter
  the measured V/A. It feeds both the trigger level and every di/dt number.
- Ripple should be probed with a short ground spring, not the standard
  alligator lead. The supplied N2894A is 9.5 pF; with a 150 mm ground lead
  (~150 nH at Keysight's published 25 nH/inch) the probe loop resonates near
  **133 MHz**, so ringing around that frequency is the probe, not the board.
- The DSOX6004A's hardware bandwidth limits on the 1 MOhm input are 20 MHz and
  200 MHz. There is no 100 MHz option.
- The DMM6500 has no true 4-wire DC voltage function; 4-wire applies to
  resistance only. The DC setpoint check is inherently a 2-wire measurement.

## Configuration

Three YAML files in `config/`, all schema-checked at start-up with located
error messages (`config/rails.yaml.rails['3V3'].transient.max_step_a: must be
> 0` style):

- `rails.yaml` — rail nominals/tolerances, device ratings, static loads, the
  reflected-current budget and coefficients, step profiles, scope scales,
  ripple limits, the recovery band and limit. The budget arithmetic for every
  chosen step level is worked in comments in the file.
- `instruments.yaml` — VISA resource strings, timeouts, the scope channel
  map, the current-monitor gain. Ignored (except channel map and gains) in
  `--simulate` mode.
- `uncertainty.yaml` — accuracy inputs for the uncertainty budgets, each with
  its source noted, all flagged for verification against the manuals and the
  bench's calibration certificates.

**Worked example — changing a limit.** To tighten the provisional recovery
limit to 100 us, edit `config/rails.yaml`:

```yaml
recovery:
  band_pct: 1.0
  limit_s: 100.0e-6      # was 200.0e-6
```

Every recovery row in the next run is judged against the new limit (minus its
expanded uncertainty); nothing else changes. The config hash in the results
provenance changes with it, so runs before and after are distinguishable.

**Worked example — the safety interlocks.** The annexure states 3.0 A maxima
for +1V8 and +3V3 on a 2.0 A device. The shipped config keeps 3.0 A on +1V8
(it fits the +3V6 budget), so every run logs:

```
WARNING ... requested 2.70 A on 1V8 exceeds the 2.00 A rating of TPSM82822ASILR;
proceeding as specified (test parameter per annexure), NOT clamping
```

Setting `rails.3V3.transient.max_step_a: 3.0` as well does *not* run: the
10->90% step would reflect `0.317 + 1.014*2.7 = 3.05 A` into +3V6, so the
runner refuses that condition (and continues with the rest):

```
REFUSED: refusing step on 3V3: reflected +3V6 current 3.055 A exceeds the
2.500 A budget (0.556*0.300A(1V8) + 1.000*0.150A(2V5) + 1.014*2.700A(3V3) + ...)
```

## Guard-banded limits

`analysis/uncertainty.py` builds a per-measurement uncertainty budget from
`config/uncertainty.yaml`: instrument accuracy specs as rectangular
distributions (`a/sqrt(3)`), 8-bit quantisation (`LSB/sqrt(12)`), probe
tolerance, and a run-time Type A repeatability term. Components combine in
quadrature; the expanded uncertainty is `U = k*u_c` with k = 2. **Pass/fail
uses spec limit minus U, not the raw spec limit** — a PASS is then defensible
against the spec. Every row in `measurements.csv` carries the measured value,
raw spec limits, guard-banded limits, U, and both verdicts, e.g.:

```
rail,line_v,test,step,capture,value,unit,spec_low,spec_high,guard_low,guard_high,expanded_uncertainty,pass_guardbanded,pass_raw_spec,note
3V6,5,undershoot,10-90%,0,0.070760364,V,,0.1805,,0.17007177,0.010428232,true,true,
```

For an undershoot at 50 mV/div the budget is dominated by scope vertical gain
(2% of 400 mV full scale): U comes to ~10 mV, so the 164 mV spec limit is
enforced at ~154 mV. The HTML report prints every budget component table.

One deliberate subtlety, documented in `sequence/load_transient.py`: the Type
A term for per-capture judgement uses the robust MAD estimator rather than the
classical standard deviation, because on a board with a genuinely intermittent
fault the repeats are bimodal — DUT variation, not measurement noise — and a
classical std would guard-band away most of the acceptance window.

## Sample output

The repository includes two committed simulated runs, one directory each under
`results/`. The first (`20260731T222806Z_golden_SIM-GOLDEN`, golden board, seed
20260731): **1620 judged measurements, 0 failures**. Its `run_info.json`
records the commit that produced it, so the code and the data can always be
matched up.
Golden +3V3 on the largest step, for reference:

![golden 3V3 10-90% at nominal line](docs/img/golden_3V3_10-90_nominal.png)

A second committed run (`results/20260731T222826Z_sn017_SIM-SN017/`) is the
`sn017` board at `--seed 42`: **1533 pass, 71 fail**, overall FAIL. Same
code, same config, same command — only `--board` differs. All 71 failures
are on +3V3; the other three rails are clean.

| line | undershoot | pass | input sag | pass |
|------|-----------|------|-----------|------|
| 4.75 V | 150.6 mV | 2/10 | 252.9 mV | 0/10 |
| 5.00 V | 126.7 mV | 7/10 | 229.2 mV | 0/10 |
| 5.25 V | 105.3 mV | 10/10 | 208.7 mV | 0/10 |

The rail-side failure is intermittent and line-dependent; the input-sag
failure is not. Sag runs 209-253 mV against the +3V3 converter's 85 mV of
dropout headroom, so the input node is degraded at every condition and only
sometimes deep enough to push the converter out of regulation. A test
watching only the rail would see an unexplained intermittent failure. That
contrast is why the input node is captured on CH2. Open both `report.html`
files side by side.

### The SN017 story

`--board sn017` models a board with degraded local input decoupling at U7,
the +3V3 converter. One defect, expressed as two coefficients of one
distribution: the input node sags 137 mV per amp of reflected step against
golden's 18 mV/A, with the capture-to-capture spread of that sag at 0.11
rather than 0.10. Every other parameter is golden's. The per-condition
numbers are in the table above; this is the mechanism behind them.

Almost everything on this board is fine. DC and ripple pass on every rail,
PGood never deasserts, recovery passes 10/10 at every condition, and the
+3V6 rail's own direct load step passes. The single defect is how far +3V3
dips during its own load step — and it only bites some of the time. Measured
on CH1 alone the board is an infuriating intermittent: a few captures in ten,
worse on some days than others, with nothing else on the report to explain
it.

CH2 turns that into a deterministic diagnosis. U7 needs
`3.285 V + 2.0 A x 120 mOhm = 3.525 V` at its input pins, and +3V6 sits at
3.610 V nominal — 85 mV of dropout headroom. The measured sag at those pins
is 209-253 mV on the 10->90% step, and never below 134 mV on any condition
in the run. The converter is being starved on *every* capture, not on the
ones that fail. What varies is only whether the starvation is deep enough to
push it out of regulation, which is why low line — where U19 has the least
duty margin — loses 8 captures in 10 while high line loses none. That is
failure mode F5's exact signature, and it points at local input decoupling
(F11), not at the converter.

**What this does and does not establish.** The 137 mV/A input sag coefficient
is a fitted parameter. It was chosen to reproduce the reported failure rate of
roughly 3 captures in 10, on a model that was given a degraded input node as an
input assumption. This run therefore demonstrates that a degraded input node
reproduces the observed symptom, and that the CH2 measurement discriminates
input starvation from poor converter response. It does not establish that the
real SN-017's input node is degraded. That conclusion was an input to the
simulation, not an output of it.

![sn017 3V3 10-90% at nominal line](docs/img/sn017_3V3_10-90_nominal.png)

![sn017 3V3 10-90% at low line](docs/img/sn017_3V3_10-90_lowline.png)

## Running against real hardware

```
pip install -e ".[hardware]"      # adds pyvisa
python scripts/run_test.py --serial <board-serial> --operator "<name>"
```

Points to check first:

- Update the VISA resource strings in `config/instruments.yaml`.
- **The SCPI command set has not been validated against instruments.** Every
  command lives as a named constant in `src/pdn_test/instruments/*.py` with a
  confidence note and manual reference; the ones tagged `UNVERIFIED` — the
  entire 2380 dynamic/transient block and slew command, the 2230 output-enable
  split (`CHAN:OUTP` vs master `OUTP`), the DMM6500 averaging count — must be
  checked against the manuals before first hardware use. The simulated
  transports parse the identical strings, so correcting a mnemonic is a
  constants-only change with the whole code path already covered by tests.
- The run prompts the operator to re-cable between rails (the e-load input is
  forced off first); expect 4 prompts per run.
- Instrument error queues are drained and checked after every rail; any queued
  SCPI error fails the run loudly.

## Repository layout

`ARCHITECTURE.md` is the full map: every file, the layer dependencies, the data
flow through one run, and a table of where to go to change a given behaviour.
The short version:

```
config/                 rails.yaml, instruments.yaml, uncertainty.yaml
src/pdn_test/
  instruments/          drivers (SCPI constants + confidence notes), base transport
    simulated/          SCPI-emulating transports, SimBench, virtual boards
  analysis/             transient metrics, uncertainty budgets, statistics
  sequence/             runner (safety interlocks), the T9 sequence
  reporting/            CSV, waveform figures, self-contained HTML report
scripts/run_test.py     CLI entry point
tests/                  pytest suite (analysis maths, safety, sim round-trips)
results/                two committed sample runs (golden and sn017)
docs/procedures/        long-form T4 / T8 / T9 bench procedures
docs/img/               figures used by this README
```

## Measurement caveats

Honest limits of this rig, stated up front:

- **The electronic load cannot produce a meaningful fast edge at the point of
  load.** The floor is the 2380 itself, not the fixture: its minimum rise time
  is around 20 us, and on its low current range the slew rate is capped at
  0.25 A/us. Harness inductance adds to that — the leads carry roughly 1 uH per
  metre of loop inductance, developing about 1 V per metre at 1 A/us, and the
  load regulates its own terminals rather than the board's pads — but the
  load's own dynamic response is the dominant term. The achieved di/dt is
  therefore a few tenths of an A/us regardless of the programmed slew, which is
  why the sequence records the *measured* di/dt from CH3 and never the setting
  (simulated runs report ~0.35 A/us against a programmed 2.5).
  At these edge rates this test characterises **the load and harness as much as
  the board**. For engineering characterisation of the converters' true transient
  response, the correct instrument is a board-mounted MOSFET slammer (a logic
  -driven FET and low-inductance resistor across the rail at the point of
  load, di/dt in the tens of A/us). The 2380 version here is the *repeatable
  production screen*: same fixture, same harness, same edge every time — its
  limits must be derived from a golden population measured on the same rig.
- The 20 MHz ripple convention under-reports HF content on 4 MHz converters;
  that is why both bandwidths are always recorded (see above). Ripple should
  additionally be probed with a short ground spring, not the standard
  alligator ground lead; the uncertainty budget assumes a 10:1 passive probe.
- An 8-bit scope at 50 mV/div quantises at 1.56 mV; captures that clip the
  range are flagged in the results (`CLIPPED ... value is a lower bound`)
  rather than silently reported as in-range numbers.
- The scope's built-in Vpp measurement is used for ripple; it is
  noise-inclusive and slightly pessimistic by construction.

## Known limitations / not yet implemented

- **No hardware validation.** Nothing in this repository has been run against
  a real instrument; the UNVERIFIED SCPI tags above are the work list.
- Simulation idealisations: no device current-limit foldback (a real
  TPSM82822 stepped to 2.7 A may foldback — the rig would show it, the sim
  will not), no thermal drift, no PGood start-up behaviour, AC coupling
  modelled as mean subtraction rather than a 3.5 Hz high-pass, switching
  spikes only synthesised at ripple-capture sample rates.
- The uncertainty inputs in `uncertainty.yaml` are datasheet-order-of-
  magnitude values, not calibration-certificate values. The ripple limits are
  per-rail rather than the annexure's blanket "<50 mV p-p" — ~1% of each
  rail's own nominal (1V8 18 mV, 3V3 33 mV, 3V6 36 mV), and ~0.5% for the
  +2V5 LDO (12 mV) because it feeds noise-sensitive analog loads. All four
  are inside the 50 mV figure, so the deviation can only fail a rail earlier,
  never let one through; the rationale is in `rails.yaml`. They stay
  provisional pending a derivation from downstream load sensitivity.
- The ringing-frequency signature (+/-20% of a golden reference) uses
  reference values measured on the *simulated* golden board; a hardware
  golden population must replace them. On dropout-limited captures (SN017)
  the estimator correctly reports "no measurable ring" (INFO) rather than a
  number.
- Only load-increase captures are plotted (both edges are archived in the
  `.npz` and judged in the CSV).
- T9 only: no efficiency, start-up, or short-circuit tests; line levels are
  the three annexure points, not a sweep.
- The 100 Hz repetition rate means captures are consecutive but not
  independent events; capture-to-capture correlation is not modelled or
  corrected for.

## License

MIT — see `LICENSE`.
