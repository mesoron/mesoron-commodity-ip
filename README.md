# mesoron-commodity-ip

Five plain APB peripherals, each with a cycle-exact Python model, written requirements and tests that run with open tools
only: **UART, I2C, SPI host, GPIO and timer**.

The RTL of each peripheral is OpenTitan's, unchanged (commit 96f90ea5, Apache-2.0, `third_party/opentitan/`). Mesoron adds
an APB to TileLink-UL bridge (`bridge/apb2tlul.sv`), a thin wrapper per block (`ip/<block>/rtl/`), the Python model of every
block (`model.py`), its requirements (`requirements.toml`), its tests (`tests.py`), a small test runner (`runner/`) and a VCD
toggle-coverage reader (`tools/vcd_toggle.py`).

**These are plain peripherals without safety mechanisms: the coverage shown is the baseline.**

## Evidence per block

[M] measured, with the date of the run. Each block's page gives every requirement, every test and the full fault table.

| Block | Requirements verified | Tests | Cycle-exact in two simulators (Verilator = Icarus) | Fault coverage, baseline | Page |
|---|---|---|---|---|---|
| UART | 9 of 9 | 14 | 42,737 cycles, 0 differing | 2.9 % [M, 2026-12-09] | [ip/uart/EVIDENCE.md](ip/uart/EVIDENCE.md) |
| I2C | 9 of 9 | 9 | 27,659 cycles, 0 differing | 2.3 % [M, 2026-12-24] | [ip/i2c/EVIDENCE.md](ip/i2c/EVIDENCE.md) |
| SPI host | 7 of 7 | 11 | 21,244 cycles, 0 differing | 1.6 % [M, 2026-12-11] | [ip/spi_host/EVIDENCE.md](ip/spi_host/EVIDENCE.md) |
| GPIO | 6 of 6 | 11 | 1,712 cycles, 0 differing | 7.8 % [M, 2026-12-10] | [ip/gpio/EVIDENCE.md](ip/gpio/EVIDENCE.md) |
| Timer | 5 of 5 | 12 | 11,750 cycles, 0 differing | 4.7 % [M, 2026-12-10] | [ip/timer/EVIDENCE.md](ip/timer/EVIDENCE.md) |

Requirements and tests: every test passes on the Python model, on the RTL in Icarus Verilog and on the gate-level netlist,
and every output of every cycle equals the model's. Cycle-exact: the same stimulus in Verilator gives the same outputs as
Icarus on every cycle. Fault coverage: diagnostic coverage of single faults (nets stuck at 0 or 1, flip-flop bit flips)
injected into the gate-level netlist, measured as given. It is low because the datapaths and state carry no protection of
their own; only the register bus is checked by OpenTitan's integrity codes. The fault campaign itself is not part of this
repository; its figures are shown as recorded. Each campaign ran on the tests of its date (workloads of 1,687 to 8,281
cycles); the tests have grown since (the cycle counts in the table), so a campaign on today's tests may move the figures.

Baseline and hardened, for one block: [docs/BASELINE_VS_SAFE.md](docs/BASELINE_VS_SAFE.md) puts the measured coverage of
this UART next to that of Mesoron's safe UART.

## Run it (open tools only)

Needs Python 3.11 or later and the [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) (Icarus Verilog,
Verilator, Yosys with the slang front end), plus a C++ compiler for Verilator.

```sh
export PATH=/path/to/oss-cad-suite/bin:$PATH
python3 runner/run.py all              # the five blocks: model, Icarus, Verilator, requirements
python3 runner/run.py uart             # one block: uart, i2c, spi_host, gpio, timer
python3 runner/run.py uart --model-only   # Python only, no simulator needed
python3 runner/run.py timer --vcd --no-verilator
python3 tools/vcd_toggle.py build/io_timer/count_step/dump.vcd
```

The runner writes everything it produces under `build/`. On a desktop machine, all five blocks take about one minute.

## Layout

```
bridge/apb2tlul.sv          APB to TileLink-UL bridge (Mesoron)
ip/<block>/                 block.toml (ports, operations), requirements.toml, model.py, tests.py, rtl/, diagram.svg, EVIDENCE.md
runner/                     run.py, the testbench and the Verilator harness generators
tools/vcd_toggle.py         toggle coverage from a VCD
third_party/opentitan/      OpenTitan RTL, unchanged, with its LICENSE and SOURCE.toml (file list and SHA-256)
docs/BASELINE_VS_SAFE.md    the before/after table
```

## Support

Best effort, no SLA. No safety or certification support is offered for this code. Issues are welcome; see
[CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

Apache-2.0 ([LICENSE](LICENSE), [NOTICE](NOTICE)). Copyright 2027 Mesoron; the OpenTitan files keep their own headers.

More about Mesoron: https://mesoron.com
