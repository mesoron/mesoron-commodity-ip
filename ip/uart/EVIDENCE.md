# io_uart · evidence (results only)

**Plain peripheral without safety mechanisms: the coverage shown is the baseline.**

OpenTitan's UART (third_party/opentitan, commit 96f90ea5, Apache-2.0, unchanged): 8 data bits, optional even or odd parity, one stop bit, a 16-bit baud-rate NCO with 16 times oversampling, a 32-byte transmit and a 64-byte receive FIFO, nine interrupts. Reached through our APB bridge (apb2tlul: APB to TileLink-UL with OpenTitan's command and data integrity codes added and the response code checked). `err` reports the UART's bus-integrity alert (acknowledged here), a malformed alert pair, or a wrong response code. Reference: the cycle model model.py (bridge, registers, FIFOs, transmitter, receiver and interrupts, written from the UART documentation at that commit, cycle timing settled from the RTL); the tests check the line and the registers against that documentation.

Tags: [M] measured, with the date of the run. Runs recorded with Icarus Verilog 14.0 (development build), Verilator 5.055 (development build) and Yosys 0.71 with the slang front end.

## Summary

| Item | Result |
|---|---|
| Requirements verified | 9 of 9 [M, 2026-12-09] |
| Tests | 14: Python model, RTL (Icarus) and gate-level netlist (Yosys) all pass [M, 2026-12-09] |
| Cycle-exact in two simulators | Verilator = Icarus on 42,737 cycles of 14 tests, 0 differing [M, 2026-12-10] |
| Fault coverage (baseline, as given) | 2.9 % diagnostic coverage, 9,277 faults injected [M, 2026-12-09] |
| Re-run from this repository (`python3 runner/run.py uart`) | model, Icarus and Verilator all pass; 9 of 9 requirements [M, 2026-12-25] |

## Requirements

| Id | Requirement | Tests | Verdict |
|---|---|---|---|
| UART-001 | With CTRL.TX set, each byte written to WDATA leaves on `tx` as a frame: a start bit 0, the 8 data bits least significant first, a stop bit 1; one bit lasts 16 x 2^16 / CTRL.NCO clock cycles (32 at NCO 0x8000, 64 at 0x4000). | `line_tx`, `bit_time`, `txfifo_patterns` | pass |
| UART-002 | With CTRL.PARITY_EN set, a parity bit follows the data bits: odd parity with CTRL.PARITY_ODD set, even parity otherwise. | `parity_tx` | pass |
| UART-003 | With CTRL.RX set, frames arriving on `rx` at the programmed rate are stored in the receive FIFO and read from RDATA in the order received; FIFO_STATUS.RXLVL counts the stored bytes and STATUS.RXEMPTY is set once all are read. | `line_rx`, `fifo_fill` | pass |
| UART-004 | A received frame whose stop bit is low sets INTR_STATE.RX_FRAME_ERR (and its interrupt line when enabled) and is not stored; with parity enabled, a frame with a wrong parity bit sets INTR_STATE.RX_PARITY_ERR and is not stored, while a following correct frame is. | `frame_error`, `parity_error` | pass |
| UART-005 | With CTRL.SLPBK set, bytes written to WDATA are received by the same UART and read back from RDATA in order. | `loopback`, `fifo_fill` | pass |
| UART-006 | Register access through APB: every access ends with `pready` in its third cycle (setup, one wait, ready); after reset CTRL, FIFO_STATUS, FIFO_CTRL and INTR_ENABLE read 0 and STATUS reads 0x3C (TXEMPTY, TXIDLE, RXIDLE, RXEMPTY); an access to an address outside the register map ends with `pslverr` and changes nothing. | `reset_values`, `bus_errors`, `reg_patterns` | pass |
| UART-007 | Without a hardware fault `err` is never raised, and `tx` stays at its idle level 1 while the transmitter is off. | `reset_values`, `line_tx`, `line_rx`, `loopback`, `bus_errors`, `fifo_fill`, `txfifo_patterns` | pass |
| UART-008 | The transmit FIFO holds 32 bytes: FIFO_STATUS.TXLVL counts them while the transmitter is off and nothing leaves on `tx`; FIFO_CTRL.TXRST and RXRST empty both FIFOs (levels 0, STATUS.TXEMPTY and RXEMPTY set). | `fifo_init`, `fifo_fill`, `txfifo_patterns` | pass |
| UART-009 | Interrupts: rx_watermark is set while RXLVL reaches the FIFO_CTRL.RXILVL threshold (2 at RXILVL 1); rx_timeout after TIMEOUT_CTRL.VAL bit times with bytes waiting and no change; two consecutive all-zero frames with a low stop bit (a break, CTRL.RXBLVL 0) set rx_break_err and rx_frame_err and store nothing; tx_done when the last frame has left; INTR_TEST sets an event bit; writing 1 to INTR_STATE clears the event bits while the status bits (tx_watermark, rx_watermark, tx_empty) follow their condition; an enabled bit drives its `irq` line. OVRD.TXEN drives `tx` with OVRD.TXVAL; VAL holds the receiver's last 16 samples (all 1 on an idle line). | `interrupts`, `reg_patterns` | pass |

## Tests

| Test | Cycles | Model | RTL (Icarus) | Netlist | Verilator = Icarus |
|---|---|---|---|---|---|
| `reset_values` | 82 | pass | pass | pass | equal (82 cycles) |
| `line_tx` | 847 | pass | pass | pass | equal (847 cycles) |
| `bit_time` | 841 | pass | pass | pass | equal (841 cycles) |
| `parity_tx` | 1,394 | pass | pass | pass | equal (1,394 cycles) |
| `line_rx` | 854 | pass | pass | pass | equal (854 cycles) |
| `frame_error` | 531 | pass | pass | pass | equal (531 cycles) |
| `parity_error` | 915 | pass | pass | pass | equal (915 cycles) |
| `loopback` | 1,243 | pass | pass | pass | equal (1,243 cycles) |
| `bus_errors` | 79 | pass | pass | pass | equal (79 cycles) |
| `fifo_init` | 175 | pass | pass | pass | equal (175 cycles) |
| `interrupts` | 1,976 | pass | pass | pass | equal (1,976 cycles) |
| `fifo_fill` | 32,449 | pass | pass | pass | equal (32,449 cycles) |
| `reg_patterns` | 325 | pass | pass | pass | equal (325 cycles) |
| `txfifo_patterns` | 1,026 | pass | pass | pass | equal (1,026 cycles) |

## Fault coverage: the baseline [M, 2026-12-09]

Faults injected into the gate-level netlist while the tests of the campaign of 2026-12-09 run one after another (fewer than the tests listed above, which are of later dates). A fault *with an effect* changes a functional output; it counts as *detected* when the alarm output `err` rises no later than one cycle after the first wrong output. Diagnostic coverage = detected / with an effect.

| Fault model | Faults | No effect | Detected | Undetected | Diagnostic coverage |
|---|---|---|---|---|---|
| net stuck at 0 | 4,091 | 2,378 | 31 | 1,682 | 1.8 % |
| net stuck at 1 | 4,091 | 2,090 | 77 | 1,924 | 3.8 % |
| flip-flop bit flip (single-event upset) | 1,095 | 946 | 7 | 142 | 4.6 % |
| All | 9,277 | 5,414 | 115 | 3,748 | 2.9 % |

The low figure is expected and true: the peripheral's datapath and state carry no protection of their own; only its register bus is checked by OpenTitan's integrity codes. The fault campaign is not part of this repository; its figures are shown as recorded, with their date.

## Reproduce

```sh
python3 runner/run.py uart
```
