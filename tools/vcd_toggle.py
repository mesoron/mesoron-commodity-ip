# Copyright 2026 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""Toggle coverage from a value-change dump: the single-bit signals of a scope that changed both ways (0 to 1 and 1 to 0).

    python3 tools/vcd_toggle.py build/io_uart/line_tx/dump.vcd            # scope "dut" (the testbench's instance)
    python3 tools/vcd_toggle.py dump.vcd --scope u_uart --list             # also list the signals not fully toggled
"""
import argparse
import re
import sys


def toggle(vcd_path, scope="dut"):
    """Returns (bits that toggled both ways, single-bit signals in the scope, names not fully toggled)."""
    ids, in_scope, depth, scope_depth = {}, False, 0, None
    seen = {}
    with open(vcd_path, encoding="utf-8", errors="replace") as f:
        header = True
        for line in f:
            line = line.strip()
            if header:
                if line.startswith("$scope"):
                    depth += 1
                    if line.split()[2] == scope and scope_depth is None:
                        in_scope, scope_depth = True, depth
                elif line.startswith("$upscope"):
                    if in_scope and depth == scope_depth:
                        in_scope = False
                    depth -= 1
                elif line.startswith("$var") and in_scope:
                    parts = line.split()
                    if parts[2] == "1":
                        ids.setdefault(parts[3], re.sub(r"^\\", "", parts[4]))
                elif line.startswith("$enddefinitions"):
                    header = False
                continue
            if line and line[0] in "01" and line[1:] in ids:
                s = seen.setdefault(line[1:], [None, False, False])
                v = line[0]
                if s[0] == "0" and v == "1":
                    s[1] = True
                if s[0] == "1" and v == "0":
                    s[2] = True
                s[0] = v
    full = [i for i, s in seen.items() if s[1] and s[2]]
    missing = sorted(ids[i] for i in ids if i not in full)
    return len(full), len(ids), missing


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("vcd")
    ap.add_argument("--scope", default="dut")
    ap.add_argument("--list", action="store_true", help="list the signals not toggled both ways")
    a = ap.parse_args(argv)
    full, total, missing = toggle(a.vcd, a.scope)
    print(f"toggle coverage: {full}/{total} single-bit signals" + (f" ({100 * full / total:.1f} %)" if total else ""))
    if a.list:
        print("\n".join(missing))
    return 0


if __name__ == "__main__":
    sys.exit(main())
