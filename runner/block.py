# Copyright 2027 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""A block folder (ip/<name>/): its description block.toml, its ports and source files, and the packing of port values
into one vector per cycle (first port in the most significant bits)."""
import os
import re
import shutil
import subprocess
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class RunError(Exception):
    pass


def run(cmd, cwd=None, timeout=1800):
    """Runs a tool; raises RunError with the end of its output when it fails."""
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RunError(f"{os.path.basename(cmd[0])} failed:\n{p.stdout[-3000:]}")
    return p.stdout


def have(tool):
    return shutil.which(tool) is not None


class Block:
    def __init__(self, path):
        self.dir = os.path.abspath(path)
        with open(os.path.join(self.dir, "block.toml"), "rb") as f:
            d = tomllib.load(f)
        self.cfg = d
        self.name = d["name"]
        self.top = d.get("top", self.name)
        self.rtl = [os.path.normpath(os.path.join(self.dir, p)) for p in d["rtl"]]
        self.defines = list(d.get("defines", []))
        self.incdirs = [os.path.normpath(os.path.join(self.dir, p)) for p in d.get("include_dirs", [])]
        self.clock = d["clock"]
        self.reset = d["reset"]
        self.reset_active = int(d.get("reset_active", 0))
        self.ports = d["port"]
        self.inputs = [p for p in self.ports if p["dir"] == "in"]
        self.outputs = [p for p in self.ports if p["dir"] == "out"]
        self.build = os.path.join(ROOT, "build", self.name)
        os.makedirs(self.build, exist_ok=True)

    @staticmethod
    def width(ports):
        return sum(int(p["width"]) for p in ports)

    @staticmethod
    def pack(ports, values):
        v = 0
        for p in ports:
            w = int(p["width"])
            x = int(values.get(p["name"], 0))
            if x < 0 or x >= (1 << w):
                raise RunError(f"value {x} does not fit {p['name']}[{w}]")
            v = (v << w) | x
        return v

    @staticmethod
    def unpack(ports, v):
        out = {}
        for p in reversed(ports):
            w = int(p["width"])
            out[p["name"]] = v & ((1 << w) - 1)
            v >>= w
        return out

    def ordered_sources(self):
        """The source files with the packages first, each package after the packages it uses (Verilator reads files in
        order and needs a package declared before it is referenced)."""
        pkgs, rest = {}, []
        for f in self.rtl:
            text = open(f, encoding="utf-8", errors="ignore").read()
            m = re.search(r"^\s*package\s+(\w+)", text, re.M)
            if m:
                pkgs[m.group(1)] = (f, set(re.findall(r"\b(\w+)::", text)) - {m.group(1)})
            else:
                rest.append(f)
        done, order = set(), []

        def visit(name, stack=()):
            if name in done or name not in pkgs or name in stack:
                return
            for dep in sorted(pkgs[name][1]):
                visit(dep, stack + (name,))
            done.add(name)
            order.append(pkgs[name][0])

        for name in pkgs:
            visit(name)
        return order + rest

    def elaborated(self):
        """Icarus Verilog cannot read every SystemVerilog construct of the imported RTL: the design is elaborated by the
        slang front end in Yosys (processes converted, nothing optimized or flattened) into one Verilog file."""
        out = os.path.join(self.build, "rtl_elaborated.v")
        opts = "".join(f" -D{x}" for x in self.defines) + "".join(f" -I{x}" for x in self.incdirs)
        script = "; ".join([
            "plugin -i slang",
            f"read_slang{opts} --top {self.top} " + " ".join(self.rtl),
            f"hierarchy -top {self.top}", "proc", "bwmuxmap", "opt_clean", f"write_verilog -noattr {out}"])
        run(["yosys", "-q", "-p", script], cwd=self.build)
        return out
