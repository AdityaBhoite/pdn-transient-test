# Test procedures

Long-form procedures for three rows of the qualification matrix in the written
submission. Each is the bench-executable version of a matrix row: what to
connect, what to set, what to record, and what makes it a pass.

| Procedure | Matrix row | Automated in this repo |
|---|---|---|
| [T4 — Power sequencing and PGood](T4_sequencing.md) | T4 | No — manual procedure |
| [T8 — Output ripple and noise](T8_ripple.md) | T8 | Yes — `_run_ripple_check` |
| [T9 — Load transient response](T9_transient.md) | T9 | Yes — the whole sequence |

## Status

**T9** is the procedure this repository implements end to end. Its limits,
channel assignments, step levels and acceptance criteria are taken directly from
`config/rails.yaml` and `src/pdn_test/sequence/load_transient.py`, so the
document and the code cannot drift apart without one of them being wrong.

**T8** is implemented as a sub-step of the automated run
(`_run_ripple_check`). The procedure covers the manual/bench-verification form
of the same measurement, including the probing requirements the automation
cannot enforce.

**T4** is **not implemented in this repository**. The code enforces
*instrument* sequencing — source current limit before output enable, load off
before source off — but it does not measure *rail* sequencing on the DUT. The
procedure below is written from the PDN topology and the annexure, and is
marked where it needs checking against the annexure text.

> **Review status.** T9 is derived from committed code and config. T8 is
> derived from committed code and config plus standard ripple-measurement
> practice. **T4 is substantially constructed** — the repository contains no
> rail-sequencing measurement to derive it from. Check T4 and the probing
> sections of T8 against the annexure before using either on hardware.

## Conventions common to all three

- **Nothing here has been run against real instruments.** Every SCPI mnemonic
  in this repository is tagged `UNVERIFIED` and must be checked against the
  instrument manuals before first use. See the main [README](../../README.md).
- Limits quoted are the **raw spec limits**. The automation judges against
  limits guard-banded inward by the expanded uncertainty `U` at k = 2; a
  manual execution should apply the same guard band or record why it did not.
- Rail nominals: +3V6 = 3.610 V, +1V8 = 1.800 V, +3V3 = 3.285 V,
  +2V5 = 2.493 V. Tolerance +/-5 % unless stated otherwise.
- Line levels: 4.75 / 5.00 / 5.25 V at the +5V_Reg input.
- Source: Keithley 2230-30-1 **CH3**, the 6 V / 5 A channel. CH1 and CH2 are
  30 V / 1.5 A and cannot supply the required current.
