# io_i2c · evidence (results only)

**Plain peripheral without safety mechanisms: the coverage shown is the baseline.**

OpenTitan's I2C: controller and target modules, format, receive, transmit and acquisition FIFOs, programmable timing, clock stretching, NACK handling, 15 interrupts (third_party/opentitan, commit 96f90ea5, Apache-2.0, unchanged), reached through our APB bridge apb2tlul (bridge/). `err` reports the bus-integrity alert (acknowledged here), a malformed alert pair, or a wrong response code. Reference: the cycle model model.py (bridge, registers, the four SRAM-backed FIFOs and their RAM arbiter, controller and target state machines, bus monitor, interrupts), written from the I2C documentation at that commit and the I2C specification, cycle timing settled from the RTL; the tests check the pins and registers against that documentation.

Tags: [M] measured, with the date of the run. Runs recorded with Icarus Verilog 14.0 (development build), Verilator 5.055 (development build) and Yosys 0.71 with the slang front end.

## Summary

| Item | Result |
|---|---|
| Requirements verified | 9 of 9 [M, 2026-12-24] |
| Tests | 9: Python model, RTL (Icarus) and gate-level netlist (Yosys) all pass [M, 2026-12-24] |
| Cycle-exact in two simulators | Verilator = Icarus on 27,659 cycles of 9 tests, 0 differing [M, 2026-12-10] |
| Fault coverage (baseline, as given) | 2.3 % diagnostic coverage, 57,431 faults injected [M, 2026-12-24] |
| Re-run from this repository (`python3 runner/run.py i2c`) | model, Icarus and Verilator all pass; 9 of 9 requirements [M, 2026-12-25] |

## Requirements

| Id | Requirement | Tests | Verdict |
|---|---|---|---|
| IIC-001 | The controller sends what the format FIFO (FDATA) holds: a START, the address byte, the data bytes, a STOP, at the timing set in TIMING0-TIMING4, and releases both lines afterwards. | `write_to_own_target` | pass |
| IIC-002 | The target acknowledges its address (TARGET_ID, address and mask) and stores the address byte, marked as following a START, and the data bytes in the ACQ FIFO in order. | `write_to_own_target` | pass |
| IIC-003 | A controller read of one byte (FDATA.READB) from the block's own target returns the byte the target was given in TXDATA, in RDATA. | `read_from_own_target`, `read_two_bytes` | pass |
| IIC-004 | An address that no target acknowledges halts the controller: INTR_STATE.CONTROLLER_HALT and its interrupt line rise and CONTROLLER_EVENTS records the NACK. | `nack_halts`, `nack_then_stop` | pass |
| IIC-005 | Register access through APB: every access ends with `pready` in its third cycle; after reset CTRL 0, STATUS with FMTEMPTY, HOSTIDLE, TARGETIDLE, RXEMPTY, TXEMPTY and ACQEMPTY set, the FIFOs empty and both lines released; the whole 7-bit address space is mapped. | `reset_values`, `last_register` | pass |
| IIC-006 | Without a hardware fault `err` is never raised. | `reset_values`, `write_to_own_target`, `read_from_own_target`, `nack_halts`, `last_register`, `read_two_bytes`, `nack_then_stop` | pass |
| IIC-007 | A controller read of R bytes (FDATA.READB) ACKs all but the last byte, which it NACKs, and the target's ACQ FIFO records the read address after START and then the STOP; cmd_complete rises at the STOP; INTR_STATE event bits clear on writing 1 and INTR_TEST sets them; FIFO_CTRL resets empty their FIFO; after an unexpected NACK, clearing CTRL.ENABLEHOST and CONTROLLER_EVENTS makes the controller end the transaction with a STOP and release both lines. | `read_two_bytes`, `nack_then_stop` | pass |
| IIC-008 | With the controller and the target disabled, the format FIFO and the TX FIFO each take 64 entries and send nothing; FIFO_CTRL.FMTRST and TXRST empty them; fmt_threshold is set while FMTLVL < FMT_THRESH and tx_threshold while TXLVL < TX_THRESH (status type), with their interrupt lines when enabled. | `fifo_fill_reset` | pass |
| IIC-009 | A controller read of 64 bytes (FDATA.READB, R = 64) from the block's own target returns the 64 bytes of the target's TX FIFO in order in RDATA (the RX FIFO full, RXLVL 64); rx_threshold is set while RXLVL > RX_THRESH; afterwards the TX FIFO is empty and the ACQ FIFO holds the read address after START and the STOP. | `bulk_read_own_target` | pass |

## Tests

| Test | Cycles | Model | RTL (Icarus) | Netlist | Verilator = Icarus |
|---|---|---|---|---|---|
| `reset_values` | 22 | pass | pass | pass | equal (22 cycles) |
| `write_to_own_target` | 1,555 | pass | pass | pass | equal (1,555 cycles) |
| `read_from_own_target` | 1,243 | pass | pass | pass | equal (1,243 cycles) |
| `nack_halts` | 840 | pass | pass | pass | equal (840 cycles) |
| `last_register` | 16 | pass | pass | pass | equal (16 cycles) |
| `read_two_bytes` | 1,897 | pass | pass | pass | equal (1,897 cycles) |
| `nack_then_stop` | 755 | pass | pass | pass | equal (755 cycles) |
| `fifo_fill_reset` | 1,249 | pass | pass | pass | equal (1,249 cycles) |
| `bulk_read_own_target` | 20,082 | pass | pass | pass | equal (20,082 cycles) |

## Fault coverage: the baseline [M, 2026-12-24]

Faults injected into the gate-level netlist while the tests of the campaign of 2026-12-24 run one after another (fewer than the tests listed above, which are of later dates). A fault *with an effect* changes a functional output; it counts as *detected* when the alarm output `err` rises no later than one cycle after the first wrong output. Diagnostic coverage = detected / with an effect.

| Fault model | Faults | No effect | Detected | Undetected | Diagnostic coverage |
|---|---|---|---|---|---|
| net stuck at 0 | 25,164 | 21,385 | 66 | 3,713 | 1.7 % |
| net stuck at 1 | 25,164 | 19,174 | 167 | 5,823 | 2.7 % |
| flip-flop bit flip (single-event upset) | 7,103 | 6,717 | 7 | 379 | 1.8 % |
| All | 57,431 | 47,276 | 240 | 9,915 | 2.3 % |

The low figure is expected and true: the peripheral's datapath and state carry no protection of their own; only its register bus is checked by OpenTitan's integrity codes. The fault campaign is not part of this repository; its figures are shown as recorded, with their date.

## Reproduce

```sh
python3 runner/run.py i2c
```
