# Copyright 2026 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""Run a block's tests: the Python model, the RTL in Icarus Verilog, the RTL in Verilator, cycle by cycle.

    python3 runner/run.py uart              # one block (uart, i2c, spi_host, gpio, timer)
    python3 runner/run.py all               # the five blocks
    python3 runner/run.py uart --model-only # the model and its checks only (no simulator needed)
    python3 runner/run.py uart --no-verilator
    python3 runner/run.py uart --vcd        # also dump build/<block>/<test>/dump.vcd from Icarus (tools/vcd_toggle.py)

For every test of ip/<block>/tests.py:
  1. the model runs the stimulus and the test's check judges the model's outputs;
  2. Icarus simulates the RTL (elaborated by Yosys with the slang front end) on the same stimulus; every output of every
     cycle must equal the model's, and the check must pass on the RTL's outputs;
  3. Verilator builds the RTL from the SystemVerilog sources with a C++ harness (runner/harness.py) and runs the same
     stimulus with the same cycle convention; every output of every cycle must equal Icarus's (cycle-exact in two
     independent simulators).
Then every requirement of ip/<block>/requirements.toml is traced to its tests. Exit code 0 when everything passes.
Outputs: build/<block>/ (testbench, vectors, outputs, summary.json).
"""
import argparse
import importlib.util
import json
import os
import sys
import time
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from block import ROOT, Block, RunError, have, run  # noqa: E402
import harness  # noqa: E402
import testbench  # noqa: E402

BLOCKS = ["uart", "i2c", "spi_host", "gpio", "timer"]


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_vec(path, packed, width):
    d = (width + 3) // 4
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(f"{v:0{d}x}\n" for v in packed)


def read_out(path):
    with open(path, encoding="utf-8") as f:
        return [None if line.startswith("~") or any(c in "xXzZ" for c in line) else int(line, 16)
                for line in (x.strip() for x in f) if line]


def judge(check, outs):
    try:
        if check:
            check(outs)
        return "pass", ""
    except AssertionError as e:
        return "fail", str(e) or "check failed"


def first_diff(a, b):
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return i
    return None if len(a) == len(b) else min(len(a), len(b))


def run_block(short, use_icarus=True, use_verilator=True, vcd=False, log=print):
    blk = Block(os.path.join(ROOT, "ip", short))
    model = load(os.path.join(blk.dir, "model.py"), f"{blk.name}_model")
    tests = load(os.path.join(blk.dir, "tests.py"), f"{blk.name}_tests").TESTS
    with open(os.path.join(blk.dir, "requirements.toml"), "rb") as f:
        reqs = tomllib.load(f)["req"]
    iw = blk.width(blk.inputs)

    cases = []
    for name, req_ids, fn in tests:
        stim, check = fn()
        m = model.Model()
        m.reset()
        outs = [m.step(dict(s)) for s in stim]
        verdict, msg = judge(check, outs)
        cases.append({"name": name, "reqs": req_ids, "stim": stim, "check": check, "cycles": len(stim),
                      "exp": [blk.pack(blk.outputs, o) for o in outs], "model": verdict, "model_msg": msg})
    total = max(c["cycles"] for c in cases)
    tb = os.path.join(blk.build, "tb.v")
    with open(tb, "w", encoding="utf-8") as f:
        f.write(testbench.generate(blk, total))
    for c in cases:
        c["dir"] = os.path.join(blk.build, c["name"])
        os.makedirs(c["dir"], exist_ok=True)
        c["vec"] = os.path.join(c["dir"], "in.vec")
        write_vec(c["vec"], [blk.pack(blk.inputs, s) for s in c["stim"]], iw)

    if use_icarus:
        t0 = time.time()
        vvp = os.path.join(blk.build, "icarus.vvp")
        run(["iverilog", "-g2012", "-s", "tb", "-o", vvp, tb, blk.elaborated()])
        for c in cases:
            out = os.path.join(c["dir"], "icarus.out")
            run(["vvp", "-n", vvp, f"+VEC={c['vec']}", f"+OUT={out}", f"+N={c['cycles']}"] + (["+VCD"] if vcd else []),
                cwd=c["dir"])
            got = read_out(out)
            c["icarus_out"] = got
            d = first_diff(got, c["exp"])
            verdict, msg = judge(c["check"], [blk.unpack(blk.outputs, v or 0) for v in got])
            c["icarus"] = "pass" if d is None and verdict == "pass" else "fail"
            c["icarus_msg"] = msg if verdict != "pass" else ("" if d is None else f"differs from the model at cycle {d}")
        log(f"[{short}] Icarus: {sum(c['icarus'] == 'pass' for c in cases)}/{len(cases)} tests equal to the model "
            f"({time.time() - t0:.0f} s)")

    if use_verilator and use_icarus:
        t0 = time.time()
        mdir = os.path.join(blk.build, "verilator")
        main_cpp = os.path.join(blk.build, "harness.cpp")
        with open(main_cpp, "w", encoding="utf-8") as f:
            f.write(harness.generate(blk))
        cmd = (["verilator", "--cc", "--exe", "--build", "-j", "2", "-Wno-fatal", "-Wno-lint", "-Wno-style",
                "-Wno-UNOPTFLAT", "-Wno-TIMESCALEMOD", "--top-module", blk.top, "--Mdir", mdir, "-o", "sim"]
               + [f"-D{x}" for x in blk.defines] + [f"-I{x}" for x in blk.incdirs] + blk.ordered_sources() + [main_cpp])
        run(cmd, cwd=blk.build)
        for c in cases:
            inp, out = os.path.join(c["dir"], "in.dec"), os.path.join(c["dir"], "verilator.out")
            with open(inp, "w", encoding="utf-8") as f:
                f.writelines(" ".join(str(int(s.get(p["name"], 0))) for p in blk.inputs) + "\n" for s in c["stim"])
            run([os.path.join(mdir, "sim"), inp, out], cwd=c["dir"])
            got = [blk.pack(blk.outputs, dict(zip([p["name"] for p in blk.outputs], map(int, line.split()))))
                   for line in open(out, encoding="utf-8") if line.strip()]
            d = first_diff(got, c["icarus_out"])
            c["verilator"] = "pass" if d is None else "fail"
            c["verilator_msg"] = "" if d is None else f"differs from Icarus at cycle {d}"
        cyc = sum(c["cycles"] for c in cases if c["verilator"] == "pass")
        log(f"[{short}] Verilator: {sum(c['verilator'] == 'pass' for c in cases)}/{len(cases)} tests cycle-exact with "
            f"Icarus, {cyc:,} cycles ({time.time() - t0:.0f} s)")

    steps = ["model"] + (["icarus"] if use_icarus else []) + (["verilator"] if use_verilator and use_icarus else [])
    ok_test = {c["name"]: all(c.get(s) == "pass" for s in steps) for c in cases}
    trace = []
    for r in reqs:
        names = [v.partition(":")[2] for v in r["verify"] if v.startswith("test:")]
        state = "pass" if names and all(ok_test.get(n) for n in names) else "fail"
        trace.append({"id": r["id"], "tests": names, "verdict": state})
    for c in cases:
        flags = " ".join(f"{s}={c.get(s)}" for s in steps)
        why = "; ".join(x for x in (c.get("model_msg"), c.get("icarus_msg"), c.get("verilator_msg")) if x)
        log(f"[{short}]   {c['name']:28s} {c['cycles']:7,d} cycles  {flags}" + (f"  ({why})" if why else ""))
    summary = {"block": blk.name, "steps": steps,
               "tests": [{k: c.get(k) for k in ("name", "reqs", "cycles", *steps)} for c in cases],
               "requirements": trace,
               "pass": all(ok_test.values()) and all(t["verdict"] == "pass" for t in trace)}
    with open(os.path.join(blk.build, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    log(f"[{short}] requirements verified: {sum(t['verdict'] == 'pass' for t in trace)}/{len(trace)}; "
        f"tests passed: {sum(ok_test.values())}/{len(cases)}; {'PASS' if summary['pass'] else 'FAIL'}")
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("block", choices=BLOCKS + ["all"])
    ap.add_argument("--model-only", action="store_true", help="run the models and their checks only")
    ap.add_argument("--no-verilator", action="store_true", help="skip the Verilator comparison")
    ap.add_argument("--vcd", action="store_true", help="dump a VCD of every Icarus run")
    a = ap.parse_args(argv)
    icarus = not a.model_only
    verilator = icarus and not a.no_verilator
    for tool in (["iverilog", "vvp", "yosys"] if icarus else []) + (["verilator"] if verilator else []):
        if not have(tool):
            print(f"{tool} not found on PATH (install the OSS CAD Suite, see README.md)")
            return 2
    ok = True
    for b in BLOCKS if a.block == "all" else [a.block]:
        try:
            ok &= run_block(b, icarus, verilator, a.vcd)["pass"]
        except RunError as e:
            print(f"[{b}] {e}")
            ok = False
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
