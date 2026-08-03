# Architecture and file reference

A maintainer's map of this repository: every tracked file, what it is for, how the
layers depend on each other, and where to go to change a given behaviour.

`README.md` explains what the test does and how to run it. This document explains
how the code is put together. Read the README first if you have not.

**Scale.** 160 tracked files: 4540 lines of package source across 31 modules, 1076
lines of tests (99 test cases in 9 files), 268 lines of configuration, a 131-line
CLI entry point, and two committed sample runs (53 files and ~9.8 MiB each,
generated from the same commit so only `--board` separates them).

---

## 1. The one design decision that shapes everything

Instrument drivers never talk to hardware directly. They talk to a **`Transport`** —
a four-method protocol (`write`, `query`, `query_raw`, `close`). Two implementations
satisfy it:

- `VisaTransport` — wraps pyvisa, used against real instruments.
- `SimTransport` subclasses — parse the SCPI strings themselves and act on a shared
  simulated bench.

```
                    ┌──────────────────────────────┐
                    │  Psu2230  Eload2380           │  ← ONE set of drivers.
                    │  ScopeDsox6004a  Dmm6500      │    All SCPI grammar lives
                    └──────────────┬───────────────┘    here, nowhere else.
                                   │  Transport protocol
                    ┌──────────────┴───────────────┐
                    │                              │
          ┌─────────▼─────────┐        ┌───────────▼────────────┐
          │  VisaTransport    │        │  SimPsu2230 / SimEload │
          │  (pyvisa, lazy    │        │  SimScope / SimDmm     │
          │   import)         │        │  → SimBench → board    │
          └───────────────────┘        └────────────────────────┘
                 hardware                      simulation
```

Consequences that matter:

- The simulated path exercises the **real** driver code, byte for byte — including
  every command tagged `UNVERIFIED`, the IEEE 488.2 block parser, the ten-field
  preamble decode, and 8-bit quantisation. A `--simulate` run is a genuine
  integration test of the driver layer, not a stub.
- Correcting a mis-remembered SCPI mnemonic is a one-line change to a named
  constant plus the matching regex in the simulator. Nothing else moves.
- pyvisa is an **optional** dependency (`pip install -e ".[hardware]"`), imported
  lazily inside `VisaTransport.__init__`. A reviewer with no VISA stack can run
  everything.

---

## 2. Layer dependencies

Arrows point from a module to what it depends on. There are no import cycles.

Four imports sit inside a function or a `TYPE_CHECKING` block rather than at module
scope, each for a stated reason:

| Location | Why |
|---|---|
| `runner.py` → `load_transient` | The genuine cycle break: the runner drives the sequence, the sequence calls back into the runner. Commented as such. |
| `load_transient.py` → `runner.TestRunner` | `TYPE_CHECKING` only — annotation, no runtime import. |
| `sim_base.py` → `bench.SimBench` | `TYPE_CHECKING` only. |
| `load_transient.py` → `reporting.plots` | Deferred so importing the package does not pull in matplotlib. |

```mermaid
flowchart TD
    CLI["scripts/run_test.py<br/>argument parsing, exit codes"]

    subgraph orchestration["sequence/ — orchestration"]
        RUN["runner.py<br/>SafetyBudget, TestRunner"]
        SEQ["load_transient.py<br/>the T9 test plan"]
    end

    subgraph instr["instruments/ — I/O"]
        STA["__init__.py<br/>Station, build_station"]
        DRV["psu_2230, eload_2380<br/>scope_dsox6004a, dmm6500"]
        BASE["base.py<br/>Transport, VisaInstrument"]
        SIM["simulated/<br/>SCPI emulation + virtual boards"]
    end

    subgraph analysis["analysis/ — pure functions"]
        TRA["transient.py"]
        UNC["uncertainty.py"]
        STAT["statistics.py"]
    end

    subgraph report["reporting/ — output"]
        CSV["csv_logger.py"]
        PLT["plots.py"]
        HTML["html_report.py"]
    end

    CLI --> RUN
    CLI --> STA
    CLI --> CSV
    CLI --> HTML
    RUN --> SEQ
    RUN --> STA
    RUN --> UNC
    SEQ --> TRA
    SEQ --> UNC
    SEQ --> STAT
    SEQ --> PLT
    SEQ --> STA
    STA --> DRV
    STA --> SIM
    DRV --> BASE
    SIM --> BASE
```

Underneath all of it sit the **foundations** — `config.py`, `exceptions.py`,
`results.py`, `provenance.py`, `logging_setup.py` — which every layer above imports
and which import nothing from the layers above them. They are left out of the
diagram because edges from all six boxes would obscure it.

The **analysis** layer is pure: it takes numpy arrays and numbers, returns numbers.
It imports no instrument, no config loader, no I/O. That is why its tests can pin
the maths against synthetic waveforms with exactly known answers, and why a bug
there cannot hide behind hardware behaviour.

---

## 3. Data flow of one run

```
config/*.yaml
     │  load_config()          → typed frozen dataclasses, validated up front
     ▼
TestConfig ──────────────────────────────────────────────┐
     │                                                   │
     ▼                                                   ▼
build_station(simulate=…)                        provenance.collect()
     │  drivers + transports                            │ UTC time, git commit,
     ▼                                                  │ config SHA-256s, operator
  Station                                               ▼
     │                                              Provenance
     ▼                                                   │
TestRunner.run()                                         │
     │  verify_instruments() → *IDN?, drain error queues │
     │                                                   │
     ├─► run_full_sequence()   ── per rail, per line ────┤
     │      │                                            │
     │      ├─ SafetyBudget.check()  ← BEFORE any load reaches an instrument
     │      ├─ DC check      → dmm.read()      × n
     │      ├─ Ripple        → scope × {full BW, 20 MHz}
     │      └─ Transient     → 2 × 10 captures, 4 channels each
     │             │
     │             ▼
     │        analyse_step() · analyse_input_sag() · measure_di_dt()
     │             │
     │             ▼
     │        UncertaintyModel → U at k=2 → check_limits() → guard-banded verdict
     │             │
     │             ▼
     │        MeasurementRow / ConditionSummary / CaptureWaveforms → RunResult
     │
     └─► finally: safe_shutdown()   ← load off, THEN source off. Always runs.
                    │
                    ▼
         write_measurements() · write_summary() · write_run_info()
         plot_transient_condition() · write_report() · .npz archives
                    │
                    ▼
         results/<run_id>_<board>_<serial>/
```

Results are written **even when the run aborts** — partial data carrying provenance
is worth more than nothing, and the exit code (`4`) tells you it is partial.

---

## 4. Complete file tree

```
pdn-transient-test/
│
├── README.md                      327 lines  What the test is, how to run it, caveats
├── ARCHITECTURE.md                           This document
├── LICENSE                                   MIT
├── pyproject.toml                  37 lines  Packaging, optional extras, ruff + pytest config
├── .gitignore                                Excludes .venv, caches, results/scratch/
│
├── .github/
│   └── workflows/
│       └── ci.yml                  35 lines  ruff → pytest → full simulated run, py3.11 + 3.14
│
├── config/                                   ── All tunable numbers live here ──
│   ├── rails.yaml                 179 lines  Rails, budget, steps, limits (heavily commented)
│   ├── instruments.yaml            41 lines  VISA resources, channel map, transducer gains
│   └── uncertainty.yaml            38 lines  Accuracy inputs for the MU budgets
│
├── docs/
│   ├── procedures/                           Long-form bench procedures, 3 matrix rows
│   │   ├── README.md                         Index and review status of the three
│   │   ├── T4_sequencing.md                  Power sequencing and PGood — NOT implemented here
│   │   ├── T8_ripple.md                      Output ripple and noise — automated as a sub-step
│   │   └── T9_transient.md                   Load transient — what this repository automates
│   └── img/                                  Figures embedded in the README
│       ├── golden_3V3_10-90_nominal.png      Golden board, passing
│       ├── sn017_3V3_10-90_nominal.png       SN017 at nominal line — intermittent failure
│       └── sn017_3V3_10-90_lowline.png       SN017 at 4.75 V — failure mode at its worst
│
├── scripts/
│   └── run_test.py                131 lines  CLI: flags, exit codes, output wiring
│
├── src/pdn_test/                             ── The package (31 modules) ──
│   ├── __init__.py                  2 lines  Version string
│   ├── config.py                  576 lines  Typed loaders + validation for all three YAMLs
│   ├── exceptions.py               23 lines  PdnTestError hierarchy
│   ├── logging_setup.py            43 lines  Console INFO + rotating DEBUG file
│   ├── provenance.py               92 lines  Run identity: time, git, config hashes, operator
│   ├── results.py                 154 lines  Result containers shared by sequence and reporting
│   │
│   ├── instruments/                          ── Everything that talks to an instrument ──
│   │   ├── __init__.py             99 lines  Station, build_station(), re-cable prompts
│   │   ├── base.py                189 lines  Transport protocol, VisaTransport, VisaInstrument,
│   │   │                                       logged I/O, error-queue drain, IEEE block parser
│   │   ├── psu_2230.py             68 lines  Keithley 2230-30-1 driver
│   │   ├── eload_2380.py           87 lines  Keithley 2380 driver (transient block UNVERIFIED)
│   │   ├── scope_dsox6004a.py     147 lines  Keysight DSOX6004A driver + Waveform container
│   │   ├── dmm6500.py              46 lines  Keithley DMM6500 driver
│   │   │
│   │   └── simulated/                        ── The simulation backend ──
│   │       ├── __init__.py         41 lines  make_sim_transports() factory
│   │       ├── sim_base.py         79 lines  SCPI parser base: regex dispatch, error queue
│   │       ├── bench.py           253 lines  SimBench: bench state, cabling, acquisition glue
│   │       ├── board_models.py    421 lines  ★ The virtual DUTs: golden and sn017 physics
│   │       ├── sim_psu.py          55 lines  2230 SCPI emulation
│   │       ├── sim_eload.py        81 lines  2380 SCPI emulation
│   │       ├── sim_scope.py       138 lines  DSOX6004A emulation: preamble, block data, 8-bit
│   │       └── sim_dmm.py          38 lines  DMM6500 SCPI emulation
│   │
│   ├── analysis/                             ── Pure maths, no I/O ──
│   │   ├── __init__.py              1 line
│   │   ├── transient.py           313 lines  ★ Undershoot, overshoot, recovery, ringing, sag
│   │   ├── uncertainty.py         203 lines  ★ MU budgets → expanded U → guard-banded limits
│   │   └── statistics.py           42 lines  Per-condition summaries, mean+3σ limit proposal
│   │
│   ├── sequence/                             ── Orchestration and safety ──
│   │   ├── __init__.py              1 line
│   │   ├── runner.py              183 lines  ★ SafetyBudget, TestRunner, safe_shutdown, abort
│   │   └── load_transient.py      666 lines  The T9 plan: DC, dual-BW ripple, transients
│   │
│   └── reporting/                            ── Output serialisation ──
│       ├── __init__.py              1 line
│       ├── csv_logger.py          137 lines  measurements.csv, summary.csv, run_info.json
│       ├── plots.py               120 lines  Per-condition 3-panel overlay figures
│       └── html_report.py         208 lines  Self-contained report, base64-embedded PNGs
│
├── tests/                                    ── 99 test cases ──
│   ├── conftest.py                  9 lines  config_dir fixture
│   ├── test_transient_analysis.py 165 lines  21 tests — analysis maths vs known answers
│   ├── test_sim_instruments.py    133 lines  14 tests — drivers through the simulator
│   ├── test_config.py              76 lines  12 tests — loader vs malformed configs
│   ├── test_reporting.py          177 lines  11 tests — CSV schema, HTML, plots
│   ├── test_board_models.py       101 lines  10 tests — golden passes, sn017 fails correctly
│   ├── test_runner_safety.py      167 lines  10 tests — budget, refusals, shutdown ordering
│   ├── test_uncertainty.py         73 lines  10 tests — budgets vs hand calculations
│   ├── test_provenance.py          46 lines   6 tests — traceability contract
│   └── test_judging.py            129 lines   5 tests — verdict notes (zero recovery)
│
└── results/                                  ── Two committed sample runs (53 files each) ──
    ├── 20260731T222806Z_golden_SIM-GOLDEN/   golden board, seed 20260731: 1620 pass, 0 fail
    │   ├── measurements.csv       217 KB  2436 rows, one per (condition, capture, metric)
    │   ├── summary.csv             17 KB  192 rows, per-condition statistics
    │   ├── run_info.json            1 KB  Provenance + verdict, machine-readable
    │   ├── report.html            2.9 MB  Self-contained; open this first
    │   ├── run.log                1.9 MB  DEBUG log: every SCPI write and query
    │   ├── plots/                          24 PNGs — {rail}_{line}V_{step}.png
    │   │     3V6, 1V8, 3V3, 2V5  ×  4.75V, 5.00V, 5.25V  ×  10-90pct, 50-100pct
    │   └── waveforms/                      24 NPZs — same naming, raw arrays + metadata
    │         3V6, 1V8, 3V3, 2V5  ×  4.75V, 5.00V, 5.25V  ×  10-90pct, 50-100pct
    └── 20260731T222826Z_sn017_SIM-SN017/     sn017 board, seed 42: 1533 pass, 71 fail
          Identical file layout. Same code and config as the golden run — only
          --board differs. All 71 failures are on +3V3 (undershoot and input sag);
          read the two report.html files side by side.
```

★ marks the four files that carry the substance of the assessment: the virtual
boards, the transient metrics, the uncertainty propagation, and the safety
interlocks.

---

## 5. Module reference

### Foundations

| Module | Exposes | Notes |
|---|---|---|
| `config.py` | 20 frozen dataclasses, `load_rails`, `load_instruments`, `load_uncertainty`, `load_config` | Every value is range- and type-checked at load. Errors name the file and key path (`…rails['3V3'].transient.max_step_a: must be > 0`) so a bad config fails at start-up, never halfway through a run with a live load. |
| `exceptions.py` | `PdnTestError` → `ConfigError`, `InstrumentError` (→ `ConnectionError`, `AcquisitionError`), `SafetyLimitExceeded` | One base class so callers can catch the family without a bare `except`. `SafetyLimitExceeded` is raised *before* an operation reaches hardware. |
| `results.py` | `MeasurementRow`, `ConditionSummary`, `CaptureWaveforms`, `PlotRef`, `RunResult` | The seam between measurement and reporting. `MeasurementRow` carries value, raw limits, guard-banded limits, U, and both verdicts — one row is self-contained evidence. |
| `provenance.py` | `Provenance`, `collect()` | UTC timestamp, git commit (with a `-dirty` flag that ignores `results/`), SHA-256 of each config file, operator, board, simulated flag, versions, host. |
| `logging_setup.py` | `configure_logging()` | Console at INFO, rotating file at DEBUG in the run's own results directory. Idempotent — safe to call from tests. |

### `instruments/` — the I/O boundary

| Module | Exposes | Notes |
|---|---|---|
| `base.py` | `Transport`, `VisaTransport`, `VisaInstrument`, `parse_ieee_block` | `VisaInstrument` gives every driver logged I/O, `*IDN?`, `*RST`, and `check_errors()` which drains the SCPI error queue and raises on anything non-zero. |
| `psu_2230.py` | `Psu2230` | `configure_channel()` deliberately writes the **current limit before the voltage**, so an output can never be enabled with a stale limit. |
| `eload_2380.py` | `Eload2380` | The whole dynamic/transient block is tagged `UNVERIFIED`. `set_slew_max()` carries a docstring reminder that the *measured* di/dt is what gets recorded. |
| `scope_dsox6004a.py` | `ScopeDsox6004a`, `Waveform` | `get_waveform()` decodes the ten-field preamble and the IEEE block, and returns the representable voltage range so the analysis can detect clipping. |
| `dmm6500.py` | `Dmm6500` | Fixed range, never autorange — a fixed range keeps the accuracy spec, and therefore the uncertainty budget, well defined. |
| `instruments/__init__.py` | `Station`, `build_station()` | `Station.select_rail()` re-routes the simulated bench, or prompts a human operator on hardware. `close()` logs per-instrument failures rather than aborting shutdown. |

### `instruments/simulated/` — the simulation backend

| Module | Exposes | Notes |
|---|---|---|
| `sim_base.py` | `SimTransport`, `as_bool` | Regex-dispatch SCPI parser. Unrecognised commands queue `-113 Undefined header`, exactly as an instrument would, so typos surface through `check_errors()`. |
| `bench.py` | `SimBench` + state dataclasses | Owns PSU/load/scope/DMM state, cabling, and `acquire()`. Applies AC coupling and the 20 MHz limit as real signal conditioning. Raises on a trigger that could never fire (the simulated `:DIGitize` timeout). Appends every safety-relevant state change to `event_log`, which the shutdown-ordering tests assert against. |
| `board_models.py` | `RailModel`, `VirtualBoard`, `make_board()`, `available_boards()` | **The virtual DUTs.** `golden`: all rails nominal. `sn017`: one parameter changed — degraded local input decoupling at the +3V3 converter. Its input node sags ~230 mV against 85 mV of dropout headroom, so the converter is ceiling-limited to `V_in − I·R_do` whenever the sag runs deep. Failure is emergent from that physics, not a counter. |
| `sim_psu/eload/scope/dmm.py` | Four `SimTransport` subclasses | Per-instrument SCPI grammar. `sim_scope` does the real work: 8-bit quantisation, preamble synthesis, IEEE 488.2 block framing. |

### `analysis/` — pure functions

| Module | Exposes | Notes |
|---|---|---|
| `transient.py` | `analyse_step`, `analyse_input_sag`, `find_edge_time`, `measure_di_dt`, `pgood_deasserted`, `is_clipped`, `moving_average`, `StepAnalysis`, `SagAnalysis` | Every metric definition, with its rationale, is in the module docstring. Recovery time is to the **last** sample outside the band. Ringing uses Schmitt-trigger crossings with interpolated zero times and a gap-consistency cut; where there is no trustworthy ring it returns `NaN` rather than a number it cannot defend. |
| `uncertainty.py` | `UncertaintyModel`, `UncertaintyResult`, `UncertaintyComponent`, `LimitCheck`, `check_limits` | Rectangular specs at `a/√3`, quantisation at `LSB/√12`, Type A from the repeats, combined in quadrature, expanded at k=2. `LimitCheck` exposes both `passed` (guard-banded) and `passed_raw` so a report can show where guard-banding changed a verdict. |
| `statistics.py` | `SummaryStats`, `summarize`, `recommended_limit` | NaN-tolerant summaries; `recommended_limit()` is the mean + 3σ helper for replacing provisional limits from a real population. |

### `sequence/` — orchestration and safety

| Module | Exposes | Notes |
|---|---|---|
| `runner.py` | `SafetyBudget`, `TestRunner` | `SafetyBudget.check()` computes reflected +3V6 current and raises with the full per-rail breakdown before anything is applied. `check_device_rating()` warns and records but **never clamps**. `run()` wraps the sequence in `try/finally`; `safe_shutdown()` drives load-off then source-off with each step individually guarded; `abort()` is the same path, called deliberately. |
| `load_transient.py` | `run_full_sequence` | The T9 plan — written up long-form in [`docs/procedures/T9_transient.md`](docs/procedures/T9_transient.md), with the ripple sub-step in [`T8_ripple.md`](docs/procedures/T8_ripple.md). Ripple is captured at full bandwidth **and** 20 MHz, always. Transient conditions re-check the budget immediately before each step. Rail-side and input-side verdicts are tracked separately so the figures can colour each panel by its own criterion. |

The test matrix this implements is one row (T9) of the qualification matrix in
the written submission. Long-form procedures for T9 and two neighbouring rows
live in [`docs/procedures/`](docs/procedures/); T4 (power sequencing and PGood)
is a manual procedure with no implementation here, and its acceptance numbers
still need checking against the annexure.

### `reporting/`

| Module | Exposes | Notes |
|---|---|---|
| `csv_logger.py` | `write_measurements`, `write_summary`, `write_run_info` | Long format, provenance as `#` header comments plus `run_info.json` for machines. `summary.csv` separates `n_judged` from `n_total` so a partially-measurable metric is never presented as a clean sweep. |
| `plots.py` | `plot_transient_condition` | Matplotlib on the `Agg` backend (headless by construction). Three stacked panels, guard-banded limit lines drawn in place, failing captures in the reserved status red. |
| `html_report.py` | `render_report`, `write_report` | One self-contained file — PNGs base64-embedded, no external assets. Simulated runs carry a prominent banner. Full uncertainty budget tables are printed, component by component. |

---

## 6. Where to change things

| To change… | Edit | Then |
|---|---|---|
| A pass/fail limit | `config/rails.yaml` | Nothing. Limits are read, guard-banded, and applied. |
| The reflected-current budget or its coefficients | `config/rails.yaml` → `budget:` | Nothing. The runner recomputes per step. |
| Uncertainty inputs (after calibration) | `config/uncertainty.yaml` | Nothing. Budgets rebuild from the file. |
| VISA addresses, scope channel map | `config/instruments.yaml` | Nothing. |
| A SCPI command that turns out to be wrong | The named constant in `instruments/<driver>.py` | Update the matching regex in the corresponding `simulated/sim_*.py`. Tests cover the path. |
| Add a rail | `config/rails.yaml` (rail entry **and** a reflection coefficient) | Add a `RailModel` to both board dicts in `board_models.py` for simulation. |
| Add a virtual board | `board_models.py` → `_BOARDS` | It becomes a `--board` choice automatically. |
| Add a measurement | `analysis/transient.py` | Call it in `_capture_event`, judge it in `_judge_condition`. |
| Add an instrument | New driver on `VisaInstrument` + a `SimTransport` subclass | Wire both into `build_station()`. |

---

## 7. Conventions

- **Type hints throughout; Google-style docstrings on every public function.**
- **No bare `except` anywhere.** There are seven `except Exception` clauses, in two
  deliberate groups, and nothing is ever swallowed silently:
  - *Five in `VisaTransport`* (`base.py`) — pyvisa raises backend-specific exception
    classes that vary by installed VISA implementation, so they are caught broadly
    and **re-raised** as `ConnectionError` with the resource string attached. This is
    exception translation at the I/O boundary, not suppression; the original is
    chained with `from exc`.
  - *Two in shutdown paths* (`runner.safe_shutdown`, `Station.close`) — each step is
    individually guarded and the failure is logged with a full traceback, so one
    broken instrument cannot stop the remaining instruments from being made safe.
    These are the only places an exception is caught and not re-raised, and that is
    the point of them.
- **All SCPI in named constants**, one module per instrument, each with a
  confidence note and a manual reference. `UNVERIFIED` marks a command whose exact
  syntax has not been checked against an instrument.
- **Config validated at start-up**, never trusted mid-run.
- **Every SCPI write and query logged at DEBUG**, in the run's own results directory.
- **Line length 100**, enforced by ruff (`E`, `W`, `F`, `I`, `UP`, `B`).
- **Simulation is deterministic under `--seed`**, which is why CI can assert on a
  full run rather than just importing the package.
