# io_gpio · evidence (results only)

**Plain peripheral without safety mechanisms: the coverage shown is the baseline.**

OpenTitan's GPIO (the Earl Grey top's generated version): 32 pins with output and output-enable registers (direct and masked writes), synchronized inputs, a 16-cycle input filter per pin, interrupts on rising and falling edges and on levels (third_party/opentitan, commit 96f90ea5, Apache-2.0, unchanged), reached through our APB bridge apb2tlul (bridge/). `err` reports the bus-integrity alert (acknowledged here), a malformed alert pair, or a wrong response code. A cycle model (model.py, written from that documentation, with the cycle timing taken from the RTL) is the reference; the tests check the pins and registers against the documentation at that commit (hw/top_earlgrey/ip_autogen/gpio/doc).

Tags: [M] measured, with the date of the run. Runs recorded with Icarus Verilog 14.0 (development build), Verilator 5.055 (development build) and Yosys 0.71 with the slang front end.

## Summary

| Item | Result |
|---|---|
| Requirements verified | 6 of 6 [M, 2026-12-10] |
| Tests | 11: Python model, RTL (Icarus) and gate-level netlist (Yosys) all pass [M, 2026-12-10] |
| Cycle-exact in two simulators | Verilator = Icarus on 1,712 cycles of 11 tests, 0 differing [M, 2026-12-10] |
| Fault coverage (baseline, as given) | 7.8 % diagnostic coverage, 13,877 faults injected [M, 2026-12-10] |
| Re-run from this repository (`python3 runner/run.py gpio`) | model, Icarus and Verilator all pass; 6 of 6 requirements [M, 2026-12-25] |

## Requirements

| Id | Requirement | Tests | Verdict |
|---|---|---|---|
| GPIO-001 | DIRECT_OUT and DIRECT_OE set the pins' levels and output enables; MASKED_OUT_LOWER and MASKED_OUT_UPPER change only the bits whose mask (upper 16 bits of the write) is set, and DIRECT_OUT reads back the result. | `outputs`, `all_pins_out`, `per_pin_all`, `per_pin_view` | pass |
| GPIO-002 | DATA_IN shows the pins' levels a few cycles after they change (input synchronizer). | `inputs`, `all_pins_irq` | pass |
| GPIO-003 | A rising edge on a pin enabled in INTR_CTRL_EN_RISING and a falling edge on a pin enabled in INTR_CTRL_EN_FALLING set their INTR_STATE bits and, when enabled, their interrupt lines; other pins raise nothing; writing 1 clears them. | `irq_edges`, `all_pins_irq`, `levels_and_test` | pass |
| GPIO-004 | With CTRL_EN_INPUT_FILTER set for a pin, a pulse shorter than 16 cycles does not reach DATA_IN, a level held longer does. | `filter_glitch`, `all_pins_irq` | pass |
| GPIO-005 | Register access through APB: every access ends with `pready` in its third cycle; after reset all registers read 0 and no pin is driven; an access outside the register map ends with `pslverr` and changes nothing. | `reset_values`, `bus_errors`, `per_pin_all`, `per_pin_view` | pass |
| GPIO-006 | Without a hardware fault `err` is never raised. | `reset_values`, `outputs`, `inputs`, `irq_edges`, `bus_errors`, `all_pins_out`, `all_pins_irq`, `per_pin_all` | pass |

## Tests

| Test | Cycles | Model | RTL (Icarus) | Netlist | Verilator = Icarus |
|---|---|---|---|---|---|
| `reset_values` | 25 | pass | pass | pass | equal (25 cycles) |
| `outputs` | 22 | pass | pass | pass | equal (22 cycles) |
| `inputs` | 29 | pass | pass | pass | equal (29 cycles) |
| `irq_edges` | 55 | pass | pass | pass | equal (55 cycles) |
| `filter_glitch` | 114 | pass | pass | pass | equal (114 cycles) |
| `bus_errors` | 19 | pass | pass | pass | equal (19 cycles) |
| `per_pin_view` | 58 | pass | pass | pass | equal (58 cycles) |
| `levels_and_test` | 55 | pass | pass | pass | equal (55 cycles) |
| `all_pins_out` | 127 | pass | pass | pass | equal (127 cycles) |
| `all_pins_irq` | 382 | pass | pass | pass | equal (382 cycles) |
| `per_pin_all` | 826 | pass | pass | pass | equal (826 cycles) |

## Fault coverage: the baseline [M, 2026-12-10]

Faults injected into the gate-level netlist while the tests of the campaign of 2026-12-10 run one after another (fewer than the tests listed above, which are of later dates). A fault *with an effect* changes a functional output; it counts as *detected* when the alarm output `err` rises no later than one cycle after the first wrong output. Diagnostic coverage = detected / with an effect.

| Fault model | Faults | No effect | Detected | Undetected | Diagnostic coverage |
|---|---|---|---|---|---|
| net stuck at 0 | 6,578 | 1,244 | 171 | 5,163 | 3.2 % |
| net stuck at 1 | 6,578 | 1,183 | 689 | 4,706 | 12.7 % |
| flip-flop bit flip (single-event upset) | 721 | 335 | 7 | 379 | 1.8 % |
| All | 13,877 | 2,762 | 867 | 10,248 | 7.8 % |

The low figure is expected and true: the peripheral's datapath and state carry no protection of their own; only its register bus is checked by OpenTitan's integrity codes. The fault campaign is not part of this repository; its figures are shown as recorded, with their date.

## Reproduce

```sh
python3 runner/run.py gpio
```
