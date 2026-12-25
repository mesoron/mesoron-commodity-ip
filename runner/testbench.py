# Copyright 2027 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""The testbench every simulator runs: it reads one input vector per cycle from a file and writes the outputs it samples.

Cycle convention (the Python models follow the same one): reset over two rising edges, then in each cycle the inputs are
applied 1 ns after the rising edge and the outputs are sampled at the falling edge. A model's step(inputs) therefore
returns this cycle's outputs and then advances its state by one edge.

Plusargs: +VEC=<file> (hex, one vector a line), +OUT=<file>, +N=<cycles>, +VCD (dump.vcd of the design, for tools/vcd_toggle.py).
"""


def generate(block, max_cycles):
    iw, ow = block.width(block.inputs), block.width(block.outputs)

    def slices(ports, vec):
        hi, out = sum(int(p["width"]) for p in ports), {}
        for p in ports:
            w = int(p["width"])
            out[p["name"]] = f"{vec}[{hi - 1}:{hi - w}]" if w > 1 else f"{vec}[{hi - 1}]"
            hi -= w
        return out

    si, so = slices(block.inputs, "cur"), slices(block.outputs, "obs")
    conns = [f".{block.clock}(clk)", f".{block.reset}(rst)"]
    conns += [f".{p['name']}({si[p['name']]})" for p in block.inputs]
    conns += [f".{p['name']}({so[p['name']]})" for p in block.outputs]
    return "\n".join([
        "`timescale 1ns/1ps",
        "module tb;",
        "  reg clk = 1'b0;",
        f"  reg rst = 1'b{block.reset_active};",
        f"  reg [{iw - 1}:0] cur = {iw}'d0;",
        f"  reg [{iw - 1}:0] vec [0:{max_cycles - 1}];",
        f"  wire [{ow - 1}:0] obs;",
        "  reg [8*512-1:0] vecfile, outfile;",
        "  integer i, n, fd;",
        f"  {block.top} dut (" + ", ".join(conns) + ");",
        "  always #5 clk = ~clk;",
        "  initial begin",
        '    if (!$value$plusargs("VEC=%s", vecfile)) begin $display("no +VEC"); $finish; end',
        '    if (!$value$plusargs("OUT=%s", outfile)) begin $display("no +OUT"); $finish; end',
        '    if (!$value$plusargs("N=%d", n)) n = 0;',
        '    if ($test$plusargs("VCD")) begin $dumpfile("dump.vcd"); $dumpvars(0, tb.dut); end',
        "    $readmemh(vecfile, vec, 0, n - 1);",
        '    fd = $fopen(outfile, "w");',
        "    repeat (2) @(posedge clk);",
        f"    #1 rst = 1'b{1 - block.reset_active};",
        "    for (i = 0; i < n; i = i + 1) begin",
        "      cur = vec[i];",
        "      @(negedge clk);",
        '      if (^obs === 1\'bx) $fdisplay(fd, "~%b", obs); else $fdisplay(fd, "%h", obs);',
        "      @(posedge clk);",
        "      #1;",
        "    end",
        "    $fclose(fd);",
        "    $finish;",
        "  end",
        "endmodule",
    ]) + "\n"
