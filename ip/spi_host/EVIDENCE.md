# io_spi · evidence (results only)

**Plain peripheral without safety mechanisms: the coverage shown is the baseline.**

OpenTitan's SPI host: one chip select, standard, dual and quad modes, a command queue, a 72-word transmit and a 64-word receive FIFO, clock divider, polarity and phase; no pass-through (third_party/opentitan, commit 96f90ea5, Apache-2.0, unchanged), reached through our APB bridge apb2tlul (bridge/). `err` reports the bus-integrity alert (acknowledged here), a malformed alert pair, or a wrong response code. Reference: the cycle model model.py (bridge, registers, command queue, data FIFOs, byte packers, shift register and controller, written from the documentation at that commit, cycle timing settled from the RTL); the tests check the pins and registers against that documentation (hw/ip/spi_host/doc).

Tags: [M] measured, with the date of the run. Runs recorded with Icarus Verilog 14.0 (development build), Verilator 5.055 (development build) and Yosys 0.71 with the slang front end.

## Summary

| Item | Result |
|---|---|
| Requirements verified | 7 of 7 [M, 2026-12-11] |
| Tests | 11: Python model, RTL (Icarus) and gate-level netlist (Yosys) all pass [M, 2026-12-11] |
| Cycle-exact in two simulators | Verilator = Icarus on 21,244 cycles of 11 tests, 0 differing [M, 2026-12-10] |
| Fault coverage (baseline, as given) | 1.6 % diagnostic coverage, 33,929 faults injected [M, 2026-12-11] |
| Re-run from this repository (`python3 runner/run.py spi_host`) | model, Icarus and Verilator all pass; 7 of 7 requirements [M, 2026-12-25] |

## Requirements

| Id | Requirement | Tests | Verdict |
|---|---|---|---|
| SPI-001 | A transmit command of COMMAND.LEN + 1 bytes sends the TXDATA bytes on sd[0] while csb is low, most significant bit first, least significant byte of a word first, one bit per sck period of 2 x (CONFIGOPTS.CLKDIV + 1) cycles, sampled on the rising edge (CPOL = CPHA = 0); afterwards STATUS shows the host idle and the transmit FIFO empty. | `transmit`, `fifo_fill`, `tx_fifo_patterns` | pass |
| SPI-002 | A receive command stores the bits on sd[1] as RXDATA words; STATUS.RXQD counts them and RXEMPTY is set once read. | `receive`, `fifo_fill`, `rx_fifo_quad` | pass |
| SPI-003 | With CONFIGOPTS.CPOL set, sck idles high from the next command on; the clock divider sets the sck period. | `clock_polarity` | pass |
| SPI-004 | A command asking for bidirectional transfer at dual speed sets ERROR_STATUS.CMDINVAL and the error interrupt and starts no transfer. | `invalid_command`, `sw_reset_and_errors` | pass |
| SPI-005 | Register access through APB: every access ends with `pready` in its third cycle; after reset CONTROL 0x7F (receive watermark), CONFIGOPTS 0, STATUS with BYTEORDER, RXEMPTY and TXEMPTY set, chip select inactive; an access outside the register map ends with `pslverr` and changes nothing. | `reset_values`, `bus_errors`, `sw_reset_and_errors` | pass |
| SPI-006 | Without a hardware fault `err` is never raised. | `reset_values`, `transmit`, `receive`, `bus_errors`, `fifo_fill`, `sw_reset_and_errors`, `tx_fifo_patterns`, `rx_fifo_quad` | pass |
| SPI-007 | Segments and stalls: with CONFIGOPTS.CPHA set, data changes on the leading sck edge and is sampled on the trailing one, the first edge waits for CSNLEAD; a command queued before its data stalls the host (STATUS.TXSTALL, ACTIVE) until TXDATA is written; COMMAND.CSAAT keeps csb low into the next segment; a dual-speed read drives no sd line and fills an RXDATA word least significant byte first, its unused bytes 0; a read of an empty RXDATA sets ERROR_STATUS.UNDERFLOW and the error interrupt; EVENT_ENABLE.IDLE raises the spi_event interrupt when the host is idle. | `segments` | pass |

## Tests

| Test | Cycles | Model | RTL (Icarus) | Netlist | Verilator = Icarus |
|---|---|---|---|---|---|
| `reset_values` | 22 | pass | pass | pass | equal (22 cycles) |
| `transmit` | 242 | pass | pass | pass | equal (242 cycles) |
| `receive` | 473 | pass | pass | pass | equal (473 cycles) |
| `clock_polarity` | 139 | pass | pass | pass | equal (139 cycles) |
| `invalid_command` | 42 | pass | pass | pass | equal (42 cycles) |
| `bus_errors` | 19 | pass | pass | pass | equal (19 cycles) |
| `segments` | 236 | pass | pass | pass | equal (236 cycles) |
| `fifo_fill` | 15,709 | pass | pass | pass | equal (15,709 cycles) |
| `sw_reset_and_errors` | 296 | pass | pass | pass | equal (296 cycles) |
| `tx_fifo_patterns` | 870 | pass | pass | pass | equal (870 cycles) |
| `rx_fifo_quad` | 3,196 | pass | pass | pass | equal (3,196 cycles) |

## Fault coverage: the baseline [M, 2026-12-11]

Faults injected into the gate-level netlist while the tests of the campaign of 2026-12-11 run one after another (fewer than the tests listed above, which are of later dates). A fault *with an effect* changes a functional output; it counts as *detected* when the alarm output `err` rises no later than one cycle after the first wrong output. Diagnostic coverage = detected / with an effect.

| Fault model | Faults | No effect | Detected | Undetected | Diagnostic coverage |
|---|---|---|---|---|---|
| net stuck at 0 | 14,370 | 11,160 | 35 | 3,175 | 1.0 % |
| net stuck at 1 | 14,370 | 9,938 | 89 | 4,343 | 2.0 % |
| flip-flop bit flip (single-event upset) | 5,189 | 4,844 | 7 | 338 | 2.0 % |
| All | 33,929 | 25,942 | 131 | 7,856 | 1.6 % |

The low figure is expected and true: the peripheral's datapath and state carry no protection of their own; only its register bus is checked by OpenTitan's integrity codes. The fault campaign is not part of this repository; its figures are shown as recorded, with their date.

## Reproduce

```sh
python3 runner/run.py spi_host
```
