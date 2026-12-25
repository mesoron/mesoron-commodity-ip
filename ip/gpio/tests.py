# Copyright 2027 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""Scenarios of io_gpio: OpenTitan's GPIO behind our APB bridge. The checks follow the GPIO's
documentation at commit 96f90ea5 (hw/top_earlgrey/ip_autogen/gpio/doc). The APB sequencer and the access checks are
io_uart's (../uart/tests.py)."""
import importlib.util
import os

_s = importlib.util.spec_from_file_location("io_uart_tests", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uart", "tests.py"))
U = importlib.util.module_from_spec(_s)
_s.loader.exec_module(U)

A = {"INTR_STATE": 0x00, "INTR_ENABLE": 0x04, "DATA_IN": 0x10, "DIRECT_OUT": 0x14, "MASKED_OUT_LOWER": 0x18,
     "MASKED_OUT_UPPER": 0x1C, "DIRECT_OE": 0x20, "EN_RISING": 0x2C, "EN_FALLING": 0x30, "EN_LVLHIGH": 0x34,
     "FILTER": 0x3C, "UNMAPPED": 0x300,
     "INTR_TEST": 0x08, "MASKED_OE_LOWER": 0x24, "EN_LVLLOW": 0x38, "MASKED_OE_UPPER": 0x28}
M32 = 0xFFFFFFFF
PATS = [M32, 0, 0xAAAAAAAA, 0x55555555, 0xDEADBEEF, 0x21524110]     # every pin seen at 1 and at 0, and changing both ways


def seq(gpio_i=0):
    return U.Seq(amap=A, pins={"gpio_i": gpio_i})


def reset_values():
    s = seq()
    for n in ("DATA_IN", "DIRECT_OUT", "DIRECT_OE", "INTR_ENABLE", "INTR_STATE", "FILTER"):
        s.read(n)
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert v == [0] * 6, f"reset values {[hex(x) for x in v]}"
        assert all(x["gpio_en"] == 0 and x["irq"] == 0 for x in o), "a pin driven or an interrupt after reset"
    return stim, check


def outputs():
    s = seq()
    s.write("DIRECT_OE", 0xFFFF00FF)
    s.write("DIRECT_OUT", 0x12345678)
    t1 = len(s.stim)                  # the next access's setup cycle: the earlier writes have taken effect
    s.write("MASKED_OUT_LOWER", (0x00F0 << 16) | 0x00A0)
    s.write("MASKED_OUT_UPPER", (0x8000 << 16) | 0x0000)
    t2 = len(s.stim)
    s.read("DIRECT_OUT")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert o[t1]["gpio_o"] == 0x12345678 and o[t1]["gpio_en"] == 0xFFFF00FF, \
            f"pins {o[t1]['gpio_o']:#x} enable {o[t1]['gpio_en']:#x} after DIRECT_OUT and DIRECT_OE"
        # masked writes change only the bits whose mask bit is set: bits 7:4 to 0xA, bit 31 to 0
        assert o[t2]["gpio_o"] == 0x123456A8 and v[0] == 0x123456A8, f"after masked writes {o[t2]['gpio_o']:#x}, read {v[0]:#x}"
    return stim, check


def inputs():
    s = seq()
    s.idle(2, gpio_i=0xCAFEF00D)
    s.idle(6)
    s.read("DATA_IN")
    s.idle(2, gpio_i=0x0F0F1234)
    s.idle(6)
    s.read("DATA_IN")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert v == [0xCAFEF00D, 0x0F0F1234], f"DATA_IN {[hex(x) for x in v]}"
    return stim, check


def irq_edges():
    s = seq(gpio_i=1 << 9)
    s.write("EN_RISING", 1 << 3)
    s.write("EN_FALLING", 1 << 9)
    s.write("INTR_ENABLE", (1 << 3) | (1 << 9) | (1 << 12))
    s.idle(10)
    t0 = len(s.stim)
    s.idle(10, gpio_i=1 << 3)
    s.read("INTR_STATE")
    s.write("INTR_STATE", (1 << 3) | (1 << 9))
    t_clr = len(s.stim)
    s.idle(10)
    s.read("INTR_STATE")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert all(x["irq"] == 0 for x in o[:t0]), "an interrupt before any edge"
        assert v[0] == (1 << 3) | (1 << 9), f"INTR_STATE {v[0]:#x}: want the rising edge on pin 3 and the falling one on 9 only"
        assert any(x["irq"] == (1 << 3) | (1 << 9) for x in o[t0:t_clr]), "the interrupt lines did not follow"
        assert v[1] == 0 and all(x["irq"] == 0 for x in o[t_clr + 2:]), "the interrupts stayed after being cleared"
    return stim, check


def filter_glitch():
    s = seq()
    s.write("FILTER", 1 << 5)
    s.idle(20)
    s.idle(8, gpio_i=1 << 5)
    s.idle(30, gpio_i=0)
    s.read("DATA_IN")
    t_long = len(s.stim)
    s.idle(40, gpio_i=1 << 5)
    s.read("DATA_IN")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert v == [0, 1 << 5], f"DATA_IN {[hex(x) for x in v]}: an 8-cycle pulse must be filtered, a 40-cycle level passed"
    return stim, check


def bus_errors():
    s = seq()
    s.read("UNMAPPED")
    s.write("UNMAPPED", 5)
    s.write("DIRECT_OUT", 0x55AA)
    s.read("DIRECT_OUT")
    stim = s.done()

    def check(o):
        r = U.results(s, o)
        assert r[0][2] == 1, "a read of an unmapped address did not end with pslverr"
        wr = [t for t, k, n in s.acc if k == "w" and n == "UNMAPPED"][0]
        assert o[wr]["pslverr"] == 1, "a write to an unmapped address did not end with pslverr"
        assert r[3][1:] == (0x55AA, 0), "DIRECT_OUT not written and read back after the errors"
    return stim, check


def per_pin_view():
    """The per-pin view aliases the same state as the whole-register view ([T] "Both views alias the same state");
    masked OE writes; a misaligned access is refused."""
    s = seq(gpio_i=1 << 7)
    s.write("DIRECT_OUT", 0x0000FFFF)
    s.write(0x100 + 4 * 20, 1)              # PER_PIN_IO_20.data_out = 1
    s.write(0x100 + 4 * 3, 0)               # PER_PIN_IO_3.data_out = 0
    s.write(0x200 + 8 * 31, 1)              # PER_PIN_OE_31 = 1
    s.write("MASKED_OE_LOWER", (0x0003 << 16) | 0x0002)   # OE bit 1 on, bit 0 off
    s.write(0x204 + 8 * 5, 0b10011)         # PER_PIN_INTR_CTRL_5: rising, falling, filter
    t1 = len(s.stim)
    s.read("DIRECT_OUT")
    s.read("DIRECT_OE")
    s.read("MASKED_OE_LOWER")
    s.read("EN_RISING")
    s.read("EN_FALLING")
    s.read("FILTER")
    s.read(0x100 + 4 * 7)                   # PER_PIN_IO_7: data_in (bit 8) is 1, data_out 1
    s.read(0x204 + 8 * 5)
    s.read(0x16)                            # misaligned
    s.write(0x16, 0)
    s.read("DIRECT_OUT")
    stim = s.done()

    def check(o):
        r = list(U.results(s, o).values())
        v = [x[1] for x in r]
        want = 0x0010FFF7
        assert o[t1]["gpio_o"] == want and v[0] == want, f"DIRECT_OUT {v[0]:#x}, pins {o[t1]['gpio_o']:#x}, want {want:#x}"
        assert o[t1]["gpio_en"] == 0x80000002 and v[1] == 0x80000002, f"DIRECT_OE {v[1]:#x}"
        assert v[2] == 0x0002, f"MASKED_OE_LOWER reads {v[2]:#x}: the lower half of DATA_OE, upper half 0"
        assert v[3] == 1 << 5 and v[4] == 1 << 5 and v[5] == 1 << 5, f"per-pin interrupt control not aliased {v[3:6]}"
        assert v[6] == 0x101, f"PER_PIN_IO_7 {v[6]:#x}: data_out 1 (bit 0), data_in 1 (bit 8)"
        assert v[7] == 0b10011, f"PER_PIN_INTR_CTRL_5 {v[7]:#x}"
        assert r[8][2] == 1, "a misaligned read did not end with pslverr"
        wr = [t for t, k, n in s.acc if k == "w" and n == 0x16][0]
        assert o[wr]["pslverr"] == 1 and v[9] == want, "a misaligned write ended without pslverr or changed DATA_OUT"
    return stim, check


def levels_and_test():
    """Level interrupts follow the filtered input while it holds; INTR_TEST forces a bit; INTR_ENABLE masks the line."""
    s = seq()
    s.write("EN_LVLHIGH", 1 << 0)
    s.write("EN_LVLLOW", 1 << 1)             # pin 1 low raises
    s.write("INTR_ENABLE", 0b0101)
    s.idle(6)
    t0 = len(s.stim)
    s.read("INTR_STATE")                    # pin 1 low: bit 1 set, line masked
    s.idle(4, gpio_i=1 << 1)
    s.write("INTR_STATE", 0xF)              # clear: pin 1 now high, so it stays clear
    s.idle(4)
    s.read("INTR_STATE")
    s.write("INTR_TEST", 1 << 2)
    s.idle(3)
    t2 = len(s.stim)
    s.read("INTR_STATE")
    s.idle(4, gpio_i=(1 << 1) | 1)
    t3 = len(s.stim)
    s.read("INTR_STATE")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert v[0] == 1 << 1 and all(x["irq"] == 0 for x in o[:t0 + 3]), f"low-level interrupt {v[0]:#x}, or a masked line raised"
        assert v[1] == 0, f"INTR_STATE {v[1]:#x} after clearing with no level held"
        assert v[2] == 1 << 2 and o[t2]["irq"] == 1 << 2, f"INTR_TEST: state {v[2]:#x}, line {o[t2]['irq']:#x}"
        assert v[3] == 0b101 and o[t3 + 2]["irq"] == 0b101, f"high-level interrupt on pin 0: state {v[3]:#x}"
    return stim, check


def all_pins_out():
    """GPIO-001 on all 32 pins: DIRECT_OUT / DIRECT_OE patterns that set and clear every pin (the pins and the read-back),
    then masked writes to both halves of DATA_OUT and DATA_OE: only the bits under the mask change; the masked registers
    read back their half of the state with the mask field 0 ([R], as the documentation's register text says)."""
    s = seq()
    pins = []
    for p in PATS:
        s.write("DIRECT_OUT", p)
        s.write("DIRECT_OE", ~p & M32)
        pins.append((len(s.stim), p))
        s.read("DIRECT_OUT")
        s.read("DIRECT_OE")
    steps = [("MASKED_OUT_LOWER", 0xFFFF0000 | 0xFFFF), ("MASKED_OUT_UPPER", 0xFFFF0000 | 0xA5A5),
             ("MASKED_OUT_UPPER", 0x0F0F0000), ("MASKED_OUT_LOWER", 0x00FF0000 | 0x1234),
             ("MASKED_OE_UPPER", 0xFFFF0000 | 0x1234), ("MASKED_OE_LOWER", 0xFFFF0000 | 0xFFFF),
             ("MASKED_OE_LOWER", 0xFF000000), ("MASKED_OE_UPPER", 0x0000FFFF)]      # the last: mask 0, nothing changes
    s.write("DIRECT_OUT", 0)
    s.write("DIRECT_OE", 0)
    marks = []
    for n, w in steps:
        s.write(n, w)
        marks.append(len(s.stim))
    for n in ("MASKED_OUT_LOWER", "MASKED_OUT_UPPER", "MASKED_OE_LOWER", "MASKED_OE_UPPER", "DIRECT_OUT", "DIRECT_OE"):
        s.read(n)
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        for k, (t, p) in enumerate(pins):
            assert (o[t]["gpio_o"], o[t]["gpio_en"]) == (p, ~p & M32), f"pattern {p:#x}: pins {o[t]['gpio_o']:#x}/{o[t]['gpio_en']:#x}"
            assert v[2 * k: 2 * k + 2] == [p, ~p & M32], f"pattern {p:#x} read back {v[2 * k: 2 * k + 2]}"
        out = oe = 0
        for (n, w), t in zip(steps, marks):
            m, d = w >> 16, w & 0xFFFF
            sh = 16 if n.endswith("UPPER") else 0
            if "OUT" in n:
                out = (out & ~(m << sh) | (m & d) << sh) & M32
            else:
                oe = (oe & ~(m << sh) | (m & d) << sh) & M32
            assert (o[t]["gpio_o"], o[t]["gpio_en"]) == (out, oe), f"after {n} {w:#x}: {o[t]['gpio_o']:#x}/{o[t]['gpio_en']:#x}"
        assert out == 0xA0A0FF34 and oe == 0x123400FF, "the masked steps as worked out by hand"
        assert v[-6:] == [out & 0xFFFF, out >> 16, oe & 0xFFFF, oe >> 16, out, oe], f"masked read-back {[hex(x) for x in v[-6:]]}"
    return stim, check


def all_pins_irq():
    """GPIO-002/003/004 on all 32 pins: inputs read through DATA_IN; rising and falling edges on every pin set their
    INTR_STATE bits and lines, cleared by writing 1s; with the filter on every pin a pulse of 8 cycles is dropped, levels
    held 40 cycles pass; level-high and level-low interrupts follow the held level (re-set after a clear while it holds);
    INTR_TEST forces bits; INTR_ENABLE selects the lines."""
    s = seq()
    s.write("INTR_ENABLE", M32)
    s.write("EN_RISING", M32)
    s.write("EN_FALLING", M32)
    want = []                                   # (read index, expected value, what)

    def rd(n, v, what):
        want.append((len(s.acc), v, what))
        s.read(n)
    lines = []                                  # (cycle, expected irq)
    prev = 0
    for p in (M32, 0, 0xA5A5A5A5, 0x5A5A5A5A):
        s.idle(10, gpio_i=p)
        rd("DATA_IN", p, f"DATA_IN after {p:#x}")
        st = (p & ~prev | ~p & prev) & M32
        lines.append((len(s.stim), st))
        rd("INTR_STATE", st, f"edges {prev:#x} -> {p:#x}")
        s.write("INTR_STATE", M32)
        s.idle(3)
        lines.append((len(s.stim), 0))
        rd("INTR_STATE", 0, "cleared")
        prev = p
    s.write("EN_RISING", 0)
    s.write("EN_FALLING", 0)
    s.idle(10, gpio_i=0)
    s.write("FILTER", M32)
    s.idle(30)
    rd("DATA_IN", 0, "filter: settled at 0")
    s.idle(8, gpio_i=M32)
    s.idle(30, gpio_i=0)
    rd("DATA_IN", 0, "filter: an 8-cycle pulse dropped")
    for p in (M32, 0x0F0F0F0F):
        s.idle(40, gpio_i=p)
        rd("DATA_IN", p, f"filter: {p:#x} held 40 cycles")
    s.write("INTR_STATE", M32)
    s.idle(3)
    rd("INTR_STATE", 0, "no edge interrupt with edges disabled")
    s.write("EN_LVLHIGH", M32)
    s.idle(3)
    rd("INTR_STATE", 0x0F0F0F0F, "level high")
    s.write("EN_LVLHIGH", 0)
    s.write("EN_LVLLOW", M32)
    s.write("INTR_STATE", M32)
    s.idle(3)
    rd("INTR_STATE", 0xF0F0F0F0, "level low, re-set after the clear")
    s.write("EN_LVLLOW", 0)
    s.write("INTR_STATE", M32)
    s.idle(3)
    rd("INTR_STATE", 0, "levels disabled and cleared")
    s.write("INTR_TEST", M32)
    s.idle(3)
    lines.append((len(s.stim), M32))
    rd("INTR_STATE", M32, "INTR_TEST")
    for e in (0xAAAAAAAA, 0x55555555, 0):
        s.write("INTR_ENABLE", e)
        s.idle(3)
        lines.append((len(s.stim), e))
    s.write("INTR_STATE", M32)
    s.write("FILTER", 0)
    s.idle(3)
    rd("INTR_STATE", 0, "cleared")
    rd("FILTER", 0, "filter off")
    stim = s.done()

    def check(o):
        r = U.results(s, o)
        for k, v, what in want:
            assert r[k][1] == v, f"{what}: read {r[k][1]:#x}, want {v:#x}"
        for t, v in lines:
            assert o[t]["irq"] == v, f"irq {o[t]['irq']:#x} at {t}, want {v:#x}"
    return stim, check


def per_pin_all():
    """GPIO-001/005, the per-pin view on all 32 pins ([T] "Both views alias the same state"): PER_PIN_IO_i sets each output
    bit, PER_PIN_OE_i each enable, PER_PIN_INTR_CTRL_i each pin's five interrupt and filter bits; each written to 1 and
    back to 0, seen in the whole registers and read back per pin (PER_PIN_IO data_in in bit 8)."""
    s = seq(gpio_i=0x3C3C3C3C)
    want = []

    def rd(a, v, what):
        want.append((len(s.acc), v, what))
        s.read(a)
    for val in (1, 0):
        for i in range(32):
            s.write(0x100 + 4 * i, val)
            s.write(0x200 + 8 * i, val)
            s.write(0x204 + 8 * i, 0b11111 * val)
        all_ = M32 * val
        rd("DIRECT_OUT", all_, "DIRECT_OUT")
        rd("DIRECT_OE", all_, "DIRECT_OE")
        for n in ("EN_RISING", "EN_FALLING", "EN_LVLHIGH", "EN_LVLLOW", "FILTER"):
            rd(n, all_, n)
        for i in range(0, 32, 3):
            rd(0x100 + 4 * i, val | ((0x3C3C3C3C >> i) & 1) << 8, f"PER_PIN_IO_{i}")
            rd(0x200 + 8 * i, val, f"PER_PIN_OE_{i}")
            rd(0x204 + 8 * i, 0b11111 * val, f"PER_PIN_INTR_CTRL_{i}")
        if val:
            s.write("INTR_STATE", M32)       # the level interrupts set bits meanwhile; INTR_ENABLE is 0: no line
    stim = s.done()

    def check(o):
        r = U.results(s, o)
        for k, v, what in want:
            assert r[k][1] == v and r[k][2] == 0, f"{what}: read {r[k][1]:#x}, want {v:#x}"
        assert all(x["irq"] == 0 for x in o), "a line raised with INTR_ENABLE 0"
    return stim, check


TESTS = [
    ("reset_values", ["GPIO-005", "GPIO-006"], reset_values),
    ("outputs", ["GPIO-001", "GPIO-006"], outputs),
    ("inputs", ["GPIO-002", "GPIO-006"], inputs),
    ("irq_edges", ["GPIO-003", "GPIO-006"], irq_edges),
    ("filter_glitch", ["GPIO-004"], filter_glitch),
    ("bus_errors", ["GPIO-005", "GPIO-006"], bus_errors),
    ("per_pin_view", ["GPIO-001", "GPIO-005", "GPIO-006"], per_pin_view),
    ("levels_and_test", ["GPIO-003", "GPIO-006"], levels_and_test),
    ("all_pins_out", ["GPIO-001", "GPIO-006"], all_pins_out),
    ("all_pins_irq", ["GPIO-002", "GPIO-003", "GPIO-004", "GPIO-006"], all_pins_irq),
    ("per_pin_all", ["GPIO-001", "GPIO-005", "GPIO-006"], per_pin_all),
]
