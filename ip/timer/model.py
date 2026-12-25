# Copyright 2026 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""Cycle model of io_timer: OpenTitan's rv_timer (commit 96f90ea5; one hart, one comparator) behind our APB bridge
apb2tlul (bridge/). step(i) returns this cycle's outputs, then advances the state (runner/testbench.py).

Sources (public, commit 96f90ea5ed3ecead5a32ecdb1dfc6349aa340586):
  [T] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/rv_timer/doc/theory_of_operation.md
  [R] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/rv_timer/doc/registers.md
  [U] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/tlul/doc/theory_of_operation.md
  [B] our bridge ../../bridge/apb2tlul.sv and the TL-UL register adapter, modelled in ../gpio/model.py
      (ApbTlulBridge, shared: the same bridge and adapter, AW 9 here); requirements.toml TMR-001..005.

From the documentation: the register map, fields, access types and reset values [R]; "a tick every time its internal
counter hits the CFG0.prescaler value", each tick adds CFG0.step to mtime [T]; the interrupt while mtime >= mtimecmp [T];
CTRL.active "if 1, timer operates" [R]; INTR_STATE0 rw1c, INTR_TEST0, ALERT_TEST.regwen rw0c [R].

Settled from the RTL in this repository (third_party/opentitan/rtl: timer_core.sv, rv_timer.sv, rv_timer_reg_top.sv,
prim_subreg_arb.sv, prim_intr_hw.sv), because the documents give no cycle timing:
  - the tick counter counts 0..prescale and the tick is `active & count >= prescale`; with CTRL.active 0 the counter is
    held at 0 (so the first tick comes prescale + 1 cycles after activation). If prescale is lowered below the running
    count, the tick stays high every cycle until the 12-bit counter wraps (not said in [T]).
  - mtime is the register pair TIMER_V_*; on a tick each half loads its half of mtime + step; a software write to a half
    in the same cycle wins for that half (prim_subreg_arb: software priority).
  - the expiry event `active & mtime >= mtimecmp` sets INTR_STATE every cycle while it holds (a W1C clear does not stick
    while mtime >= mtimecmp); the interrupt line is the flop of INTR_STATE & INTR_ENABLE (prim_intr_hw, FlopOutput 1).
  - a write to COMPARE_LOWER0_0 or COMPARE_UPPER0_0 clears INTR_STATE0 one cycle after the write (the compare registers'
    write strobe passes a flop, rv_timer.sv mtimecmp_update) - not said in [T] or [R].
Not modelled: the alert sender (`err` is 0 without a hardware fault, TMR-005); a write to ALERT_TEST.fatal_fault with
regwen set raises NotImplementedError."""
import importlib.util
import os

_s = importlib.util.spec_from_file_location("io_gpio_model", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gpio", "model.py"))
_g = importlib.util.module_from_spec(_s)
_s.loader.exec_module(_g)

M32, M64 = 0xFFFFFFFF, (1 << 64) - 1
PRESCALE_MASK, STEP_MASK = 0xFFF, 0xFF                 # CFG0.prescale 11:0, CFG0.step 23:16 [R]
ALERT_TEST, CTRL, INTR_ENABLE, INTR_STATE, INTR_TEST = 0x000, 0x004, 0x100, 0x104, 0x108
CFG0, V_LO, V_HI, CMP_LO, CMP_HI = 0x10C, 0x110, 0x114, 0x118, 0x11C
REGS = (ALERT_TEST, CTRL, INTR_ENABLE, INTR_STATE, INTR_TEST, CFG0, V_LO, V_HI, CMP_LO, CMP_HI)


class Timer:
    def __init__(self):
        self.reset()

    def reset(self):
        self.regwen, self.active, self.en, self.state, self.irq = 1, 0, 0, 0, 0
        self.prescale, self.step = 0, 1                  # CFG0 reset 0x10000 [R]
        self.mtime, self.cmp = 0, M64                    # TIMER_V 0, COMPARE all ones [R]
        self.count, self.cmp_upd = 0, 0

    def hit(self, a):
        return a in REGS

    def read(self, a):
        return {ALERT_TEST: self.regwen << 31, CTRL: self.active, INTR_ENABLE: self.en, INTR_STATE: self.state,
                INTR_TEST: 0, CFG0: self.prescale | (self.step << 16), V_LO: self.mtime & M32, V_HI: self.mtime >> 32,
                CMP_LO: self.cmp & M32, CMP_HI: self.cmp >> 32}[a]

    def advance(self, wr):
        a, w = wr if wr else (None, 0)
        tick = self.active and self.count >= self.prescale
        event = int(self.active and self.mtime >= self.cmp)
        test = (w & 1) if a == INTR_TEST else 0
        st = (self.state | event | test) & (0 if self.cmp_upd else 1)
        if a == INTR_STATE:
            st &= ~w & 1
        self.irq = self.state & self.en
        self.state = st
        self.cmp_upd = int(a in (CMP_LO, CMP_HI))
        if not self.active or self.count == self.prescale:
            self.count = 0
        else:
            self.count = (self.count + 1) & PRESCALE_MASK
        lo, hi = self.mtime & M32, self.mtime >> 32
        if tick:
            nxt = (self.mtime + self.step) & M64
            lo, hi = nxt & M32, nxt >> 32
        if a == V_LO:
            lo = w
        elif a == V_HI:
            hi = w
        self.mtime = (hi << 32) | lo
        if a == CTRL:
            self.active = w & 1
        elif a == INTR_ENABLE:
            self.en = w & 1
        elif a == CFG0:
            self.prescale, self.step = w & PRESCALE_MASK, (w >> 16) & STEP_MASK
        elif a == CMP_LO:
            self.cmp = (self.cmp & ~M32) | w
        elif a == CMP_HI:
            self.cmp = (self.cmp & M32) | (w << 32)
        elif a == ALERT_TEST:
            if (w & 1) and self.regwen:
                raise NotImplementedError("ALERT_TEST.fatal_fault: the alert sender is not modelled")
            self.regwen &= (w >> 31) & 1


class Model:
    def reset(self):
        self.bus = _g.ApbTlulBridge(aw=9)
        self.t = Timer()

    def step(self, i):
        out = {"irq": self.t.irq, "err": 0}
        bo, wr = self.bus.step(i, self.t)
        out.update(bo)
        self.t.advance(wr)
        return out
