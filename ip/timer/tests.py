# Copyright 2027 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""Scenarios of io_timer: OpenTitan's rv_timer behind our APB bridge. The checks follow the timer's
documentation at commit 96f90ea5 (hw/ip/rv_timer/doc): a tick every CFG0.prescale + 1 cycles adds CFG0.step to mtime; the
interrupt is raised while mtime >= mtimecmp. The APB sequencer and the access checks are io_uart's (../uart/tests.py)."""
import importlib.util
import os

_s = importlib.util.spec_from_file_location("io_uart_tests", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uart", "tests.py"))
U = importlib.util.module_from_spec(_s)
_s.loader.exec_module(U)

A = {"CTRL": 0x004, "INTR_ENABLE": 0x100, "INTR_STATE": 0x104, "CFG": 0x10C, "VAL_LO": 0x110, "VAL_HI": 0x114,
     "CMP_LO": 0x118, "CMP_HI": 0x11C, "UNMAPPED": 0x120, "INTR_TEST": 0x108}


def seq():
    return U.Seq(amap=A, pins={})


def counting(prescale, step):
    s = seq()
    s.write("CFG", (step << 16) | prescale)
    s.write("CTRL", 1)
    t_on = len(s.stim) - 1
    s.idle(300)
    s.read("VAL_LO")
    t_rd = len(s.stim) - 1
    s.read("VAL_HI")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        n = (t_rd - t_on) // (prescale + 1)
        assert v[0] in (step * (n - 2), step * (n - 1), step * n), \
            f"mtime {v[0]} after {t_rd - t_on} cycles, want about {step * n} (prescale {prescale}, step {step})"
        assert v[1] == 0 and not any(x["irq"] for x in o), "upper half or interrupt without a compare value reached"
    return stim, check


def count_prescale():
    return counting(3, 1)


def count_step():
    return counting(4, 3)


def reset_values():
    s = seq()
    for n in ("CTRL", "CFG", "VAL_LO", "VAL_HI", "CMP_LO", "CMP_HI", "INTR_ENABLE", "INTR_STATE"):
        s.read(n)
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        # registers.md: inactive, step 1 and prescale 0, mtime 0, mtimecmp all ones, interrupt disabled and clear
        assert v == [0, 0x10000, 0, 0, 0xFFFFFFFF, 0xFFFFFFFF, 0, 0], f"reset values {[hex(x) for x in v]}"
        assert not any(x["irq"] for x in o)
    return stim, check


def compare_irq():
    P, C = 3, 25
    s = seq()
    s.write("CFG", (1 << 16) | P)
    s.write("CMP_HI", 0)
    s.write("CMP_LO", C)
    s.write("INTR_ENABLE", 1)
    s.write("CTRL", 1)
    t_on = len(s.stim) - 1
    s.idle(C * (P + 1) + 40)
    s.read("INTR_STATE")
    s.write("CTRL", 0)
    s.write("CMP_LO", 0xFFFFFFFF)
    s.write("CMP_HI", 0xFFFFFFFF)
    s.write("INTR_STATE", 1)
    t_clr = len(s.stim) - 1
    s.idle(20)
    s.read("INTR_STATE")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        rise = next((t for t in range(len(o)) if o[t]["irq"]), None)
        want = t_on + C * (P + 1)
        assert rise is not None and want - 8 <= rise <= want + 8, f"interrupt at cycle {rise}, want about {want}"
        assert v[0] == 1, "INTR_STATE not set once mtime reached mtimecmp"
        assert all(x["irq"] == 0 for x in o[t_clr + 3:]) and v[1] == 0, "the interrupt stayed after raising mtimecmp and clearing it"
    return stim, check


def inactive():
    s = seq()
    s.write("CMP_HI", 0)
    s.write("CMP_LO", 2)
    s.write("INTR_ENABLE", 1)
    s.idle(100)
    s.read("VAL_LO")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert v[0] == 0 and not any(x["irq"] for x in o), "the timer counted or interrupted while CTRL.ACTIVE was 0"
    return stim, check


def bus_errors():
    s = seq()
    s.read("UNMAPPED")
    s.write("UNMAPPED", 5)
    s.write("CFG", 0x20007)
    s.read("CFG")
    stim = s.done()

    def check(o):
        r = U.results(s, o)
        assert r[0][2] == 1, "a read of an unmapped address did not end with pslverr"
        wr = [t for t, k, n in s.acc if k == "w" and n == "UNMAPPED"][0]
        assert o[wr]["pslverr"] == 1, "a write to an unmapped address did not end with pslverr"
        assert r[3][1:] == (0x20007, 0), "CFG not written and read back after the errors"
    return stim, check


def compare_rearm():
    """The timer as an RTOS tick uses it: expire, then a new deadline in mtimecmp; mtime written by software; INTR_TEST.
    Checks from [T]/[R]: the interrupt while mtime >= mtimecmp, rw TIMER_V, INTR_TEST forces INTR_STATE0."""
    s = seq()
    s.write("VAL_HI", 0)
    s.write("VAL_LO", 100)
    s.write("CMP_HI", 0)
    s.write("CMP_LO", 110)
    s.write("CFG", (2 << 16) | 1)          # step 2, a tick every 2 cycles
    s.write("INTR_ENABLE", 1)
    s.write("CTRL", 1)
    s.idle(20)
    s.read("INTR_STATE")                   # mtime >= 110 by now
    s.write("CMP_LO", 400)                 # new deadline far ahead
    s.write("INTR_STATE", 1)
    t_q = len(s.stim)
    s.idle(10)
    s.read("INTR_STATE")
    s.write("CTRL", 0)
    t_w = len(s.stim)
    s.write("INTR_TEST", 1)
    t_t = len(s.stim)
    s.idle(3)
    s.read("INTR_STATE")
    s.read("VAL_LO")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert v[0] == 1, "INTR_STATE0 not set once mtime passed mtimecmp"
        assert v[1] == 0 and all(x["irq"] == 0 for x in o[t_q + 2:t_w + 2]), "the interrupt stayed after a later deadline and a clear"
        assert v[2] == 1 and o[t_t + 2]["irq"] == 1, "INTR_TEST0 did not set INTR_STATE0 and the line"
        assert 100 < v[3] < 400 and v[3] % 2 == 0, f"mtime {v[3]}: counted by 2 from 100, below the new deadline"
    return stim, check


def wrap_64():
    """TMR-001/002 across the 64-bit carry: mtime written to just below 2^64 (all 64 bits set by software), step 0xFF and
    prescale 0: mtime wraps to a small value (every bit of both halves falls); the compare value 0x1000 was passed before
    the wrap (INTR_STATE0 set, sticky), and after the clear the line stays low (mtime below mtimecmp again)."""
    START = (1 << 64) - 0x800
    s = seq()
    s.write("VAL_LO", 0xFFFFFFFF)
    s.write("VAL_HI", 0xFFFFFFFF)
    s.read("VAL_LO")
    s.read("VAL_HI")
    s.write("VAL_LO", START & 0xFFFFFFFF)
    s.write("CMP_HI", 0)
    s.write("CMP_LO", 0x1000)
    s.write("CFG", (0xFF << 16) | 0)
    s.write("INTR_ENABLE", 1)
    s.write("CTRL", 1)
    t_on = len(s.stim) - 1
    s.idle(30)
    s.write("CTRL", 0)
    t_off = len(s.stim) - 1
    s.read("VAL_LO")
    s.read("VAL_HI")
    s.read("INTR_STATE")
    s.write("INTR_STATE", 1)
    t_clr = len(s.stim)
    s.idle(4)
    s.read("INTR_STATE")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert v[0:2] == [0xFFFFFFFF] * 2, f"mtime not written as all ones {v[0:2]}"
        m = v[2] | v[3] << 32
        n = t_off - t_on
        ok = [(START + 0xFF * k) % (1 << 64) for k in range(n - 3, n + 2)]
        assert m in ok and v[3] == 0, f"mtime {m:#x} after {n} cycles at step 0xFF: want one of {[hex(x) for x in ok]}"
        assert v[4] == 1 and any(x["irq"] for x in o[t_on:t_off]), "the compare value passed before the wrap not flagged"
        assert v[5] == 0 and all(x["irq"] == 0 for x in o[t_clr + 2:]), "INTR_STATE0 set again below mtimecmp"
    return stim, check


def long_prescale():
    """TMR-001 at the largest prescale: CFG0 prescale 0xFFF, step 0xFF: one tick every 4096 cycles; after 2 x 4096 + 100
    cycles mtime is 2 x 0xFF (the prescaler's 12 bits all used)."""
    P, ST = 0xFFF, 0xFF
    s = seq()
    s.write("CFG", (ST << 16) | P)
    s.write("CTRL", 1)
    t_on = len(s.stim) - 1
    s.idle(P + 1 - 50)
    s.read("VAL_LO")
    s.idle(2 * (P + 1) - (P + 1 - 50) + 100 - 3)
    s.read("VAL_LO")
    t_rd = len(s.stim) - 1
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert v[0] == 0, f"mtime {v[0]} before the first tick (prescale + 1 = {P + 1} cycles)"
        assert v[1] == 2 * ST, f"mtime {v[1]} after {t_rd - t_on} cycles, want two ticks of {ST}"
    return stim, check


def prescale_full():
    """TMR-001 (coverage scenario, M2): every prescaler and step bit used. CFG0 prescale 0xFFF, step 0xFF: no tick in the
    first 2100 cycles (the tick counter passes 2048, so its upper bits rise), mtime still 0; CTRL.active 0 holds the counter
    at 0; then step 0 / prescale 0 and back to the reset value 0x10000, each read back."""
    s = seq()
    s.write("CFG", (0xFF << 16) | 0xFFF)
    s.write("CTRL", 1)
    s.idle(2100)
    s.read("VAL_LO")
    s.read("CFG")
    s.write("CTRL", 0)
    s.write("CFG", 0)
    s.read("CFG")
    s.write("CFG", 0x10000)
    s.read("CFG")
    s.read("VAL_LO")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert v[0] == 0, f"mtime {v[0]} before the first tick of prescale 0xFFF (4096 cycles)"
        assert v[1:4] == [0xFF0FFF, 0, 0x10000], f"CFG0 read back {[hex(x) for x in v[1:4]]}"
        assert v[4] == 0 and not any(x["irq"] for x in o), "mtime moved or an interrupt rose with no tick"
    return stim, check


def irq_mask():
    """TMR-002 (coverage scenario, M2): INTR_ENABLE0 masks the line, not INTR_STATE0. mtimecmp 6 is passed with the
    interrupt disabled: INTR_STATE0 is set and `irq` stays low; enabling raises `irq` within 3 cycles, disabling lowers it
    while INTR_STATE0 stays set; then mtimecmp raised to all ones and INTR_STATE0 cleared."""
    s = seq()
    s.write("CFG", (1 << 16) | 0)
    s.write("CMP_HI", 0)
    s.write("CMP_LO", 6)
    s.write("CTRL", 1)
    s.idle(20)
    s.read("INTR_STATE")
    s.write("INTR_ENABLE", 1)
    t_en = len(s.stim) - 1
    s.idle(6)
    s.write("INTR_ENABLE", 0)
    t_dis = len(s.stim) - 1
    s.idle(6)
    s.read("INTR_STATE")
    s.read("INTR_ENABLE")
    s.write("CTRL", 0)
    s.write("CMP_LO", 0xFFFFFFFF)
    s.write("CMP_HI", 0xFFFFFFFF)
    s.write("INTR_STATE", 1)
    s.idle(3)
    s.read("INTR_STATE")
    s.read("CMP_LO")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert v[0] == 1, "INTR_STATE0 not set with the interrupt disabled"
        assert not any(x["irq"] for x in o[:t_en - 2]), "irq rose while INTR_ENABLE0 was 0"
        assert all(x["irq"] for x in o[t_en + 1:t_dis - 2]), "irq did not rise within 3 cycles of enabling"
        assert not any(x["irq"] for x in o[t_dis + 1:]), "irq stayed after disabling"
        assert v[1:3] == [1, 0], f"INTR_STATE0 / INTR_ENABLE0 after disabling {v[1:3]}"
        assert v[3:5] == [0, 0xFFFFFFFF], f"INTR_STATE0 / COMPARE_LOWER after the clear {v[3:5]}"
    return stim, check


def bus_misaligned():
    """TMR-004 (coverage scenario, M2): misaligned addresses (byte offsets 1, 2, 3) and an unmapped address in the gap
    0x020-0x0FC end with `pslverr` and change nothing; ALERT_TEST.regwen (rw0c) cleared by writing 0 reads back 0."""
    s = seq()
    s.read(A["CFG"] + 1)
    s.write(A["CFG"] + 2, 0x55)
    s.write(A["CTRL"] + 3, 1)
    s.read(0x0E0)
    s.write(0x0E0, 0xFFFFFFFF)
    s.read("CFG")
    s.read("CTRL")
    s.read(0x000)
    s.write(0x000, 0)
    s.read(0x000)
    stim = s.done()

    def check(o):
        r = U.results(s, o)
        assert r[0][2] == 1 and r[3][2] == 1, "a misaligned or unmapped read did not end with pslverr"
        for t, k, n in s.acc:
            if k == "w" and n not in (0x000,):
                assert o[t]["pslverr"] == 1, f"write to {n:#x} did not end with pslverr"
        v = U.reads(r)
        assert v[2:4] == [0x10000, 0], f"CFG0 / CTRL changed by rejected writes {[hex(x) for x in v[2:4]]}"
        assert v[4] == 1 << 31 and r[7][2] == 0, f"ALERT_TEST after reset {v[4]:#x}, want regwen 1"
        assert v[5] == 0 and r[9][2] == 0, f"ALERT_TEST {v[5]:#x} after writing 0: regwen not cleared"
    return stim, check


TESTS = [
    ("reset_values", ["TMR-004", "TMR-005"], reset_values),
    ("count_prescale", ["TMR-001", "TMR-005"], count_prescale),
    ("count_step", ["TMR-001"], count_step),
    ("compare_irq", ["TMR-002", "TMR-005"], compare_irq),
    ("inactive", ["TMR-003"], inactive),
    ("bus_errors", ["TMR-004", "TMR-005"], bus_errors),
    ("compare_rearm", ["TMR-001", "TMR-002", "TMR-005"], compare_rearm),
    ("wrap_64", ["TMR-001", "TMR-002", "TMR-005"], wrap_64),
    ("long_prescale", ["TMR-001"], long_prescale),
    ("prescale_full", ["TMR-001", "TMR-005"], prescale_full),
    ("irq_mask", ["TMR-002", "TMR-005"], irq_mask),
    ("bus_misaligned", ["TMR-004", "TMR-005"], bus_misaligned),
]
