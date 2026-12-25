# Baseline UART and safe UART: measured fault coverage

One table, figures only. Both columns come from the same tests, the same fault models and the same detection rule (the alarm output rises no later than one cycle after the first wrong functional output); diagnostic coverage = detected / faults with an effect. The baseline UART is the one in this repository (`ip/uart`). The safe UART is Mesoron's hardened variant; it is not part of this repository.

| Fault model | Baseline UART, coverage [M, 2026-12-09] | Safe UART, coverage [M, 2026-12-25] |
|---|---|---|
| net stuck at 0 | 1.8 % | 96.7 % |
| net stuck at 1 | 3.8 % | 95.6 % |
| flip-flop bit flip (single-event upset) | 4.6 % | 92.0 % |
| All | 2.9 % | 96.0 % |

Faults injected into each gate-level netlist; [M] measured with the date of the run.
