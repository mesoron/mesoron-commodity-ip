# io_timer · evidence (results only)

**Plain peripheral without safety mechanisms: the coverage shown is the baseline.**

OpenTitan's timer rv_timer: one hart, a 64-bit counter `mtime` advanced by CFG0.step every CFG0.prescale + 1 cycles, one 64-bit comparator raising the interrupt while mtime >= mtimecmp (third_party/opentitan, commit 96f90ea5, Apache-2.0, unchanged), reached through our APB bridge apb2tlul (bridge/). `err` reports the bus-integrity alert (acknowledged here), a malformed alert pair, or a wrong response code. A cycle model (model.py, written from that documentation, with the cycle timing taken from the RTL) is the reference; the tests check the pins and registers against the documentation at that commit (hw/ip/rv_timer/doc).

Tags: [M] measured, with the date of the run. Runs recorded with Icarus Verilog 14.0 (development build), Verilator 5.055 (development build) and Yosys 0.71 with the slang front end.

## Summary

| Item | Result |
|---|---|
| Requirements verified | 5 of 5 [M, 2026-12-10] |
| Tests | 12: Python model, RTL (Icarus) and gate-level netlist (Yosys) all pass [M, 2026-12-10] |
| Cycle-exact in two simulators | Verilator = Icarus on 11,750 cycles of 12 tests, 0 differing [M, 2026-12-10] |
| Fault coverage (baseline, as given) | 4.7 % diagnostic coverage, 3,811 faults injected [M, 2026-12-10] |
| Re-run from this repository (`python3 runner/run.py timer`) | model, Icarus and Verilator all pass; 5 of 5 requirements [M, 2026-12-25] |

## Requirements

| Id | Requirement | Tests | Verdict |
|---|---|---|---|
| TMR-001 | With CTRL.ACTIVE set, mtime (TIMER_V_LOWER, TIMER_V_UPPER) grows by CFG0.step every CFG0.prescale + 1 clock cycles. | `count_prescale`, `count_step`, `wrap_64`, `long_prescale`, `prescale_full` | pass |
| TMR-002 | With the interrupt enabled, the interrupt line rises once mtime reaches mtimecmp (COMPARE_LOWER, COMPARE_UPPER) and INTR_STATE is set; raising mtimecmp above mtime and clearing INTR_STATE lowers it. | `compare_irq`, `wrap_64`, `compare_rearm`, `irq_mask` | pass |
| TMR-003 | With CTRL.ACTIVE clear, mtime stays and no interrupt is raised, even with a compare value already passed. | `inactive` | pass |
| TMR-004 | Register access through APB: every access ends with `pready` in its third cycle; after reset CTRL 0, CFG0 0x10000 (step 1, prescale 0), mtime 0, mtimecmp all ones, interrupts disabled; an access outside the register map ends with `pslverr` and changes nothing. | `reset_values`, `bus_errors`, `bus_misaligned` | pass |
| TMR-005 | Without a hardware fault `err` is never raised. | `reset_values`, `count_prescale`, `compare_irq`, `bus_errors`, `wrap_64`, `prescale_full`, `irq_mask`, `bus_misaligned` | pass |

## Tests

| Test | Cycles | Model | RTL (Icarus) | Netlist | Verilator = Icarus |
|---|---|---|---|---|---|
| `reset_values` | 31 | pass | pass | pass | equal (31 cycles) |
| `count_prescale` | 319 | pass | pass | pass | equal (319 cycles) |
| `count_step` | 319 | pass | pass | pass | equal (319 cycles) |
| `compare_irq` | 200 | pass | pass | pass | equal (200 cycles) |
| `inactive` | 119 | pass | pass | pass | equal (119 cycles) |
| `bus_errors` | 19 | pass | pass | pass | equal (19 cycles) |
| `compare_rearm` | 85 | pass | pass | pass | equal (85 cycles) |
| `wrap_64` | 89 | pass | pass | pass | equal (89 cycles) |
| `long_prescale` | 8,308 | pass | pass | pass | equal (8,308 cycles) |
| `prescale_full` | 2,137 | pass | pass | pass | equal (2,137 cycles) |
| `irq_mask` | 87 | pass | pass | pass | equal (87 cycles) |
| `bus_misaligned` | 37 | pass | pass | pass | equal (37 cycles) |

## Fault coverage: the baseline [M, 2026-12-10]

Faults injected into the gate-level netlist while the tests of the campaign of 2026-12-10 run one after another (fewer than the tests listed above, which are of later dates). A fault *with an effect* changes a functional output; it counts as *detected* when the alarm output `err` rises no later than one cycle after the first wrong output. Diagnostic coverage = detected / with an effect.

| Fault model | Faults | No effect | Detected | Undetected | Diagnostic coverage |
|---|---|---|---|---|---|
| net stuck at 0 | 1,782 | 496 | 43 | 1,243 | 3.3 % |
| net stuck at 1 | 1,782 | 369 | 83 | 1,330 | 5.8 % |
| flip-flop bit flip (single-event upset) | 247 | 146 | 7 | 94 | 6.9 % |
| All | 3,811 | 1,011 | 133 | 2,667 | 4.7 % |

The low figure is expected and true: the peripheral's datapath and state carry no protection of their own; only its register bus is checked by OpenTitan's integrity codes. The fault campaign is not part of this repository; its figures are shown as recorded, with their date.

## Reproduce

```sh
python3 runner/run.py timer
```
