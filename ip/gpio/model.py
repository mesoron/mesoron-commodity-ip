# Copyright 2027 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""Cycle model of io_gpio: OpenTitan's GPIO (the Earl Grey top's generated version, commit 96f90ea5) behind our APB bridge
apb2tlul (bridge/). step(i) returns this cycle's outputs, then advances the state (runner/testbench.py).

Sources (public, commit 96f90ea5ed3ecead5a32ecdb1dfc6349aa340586):
  [T] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/top_earlgrey/ip_autogen/gpio/doc/theory_of_operation.md
  [R] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/top_earlgrey/ip_autogen/gpio/doc/registers.md
  [U] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/tlul/doc/theory_of_operation.md (TL-UL errors)
  [B] the block's own bridge, ../../bridge/apb2tlul.sv (ours), and block.toml / requirements.toml (GPIO-001..006).

What comes from the documentation: the register map, offsets, reset values and access types [R]; DIRECT/MASKED writes and
the zero mask on masked read-back [T][R]; the two-flop input synchronizer and the 16-cycle filter on DATA_IN and on the
interrupt detection [T]; rising/falling/level interrupts, INTR_STATE rw1c, INTR_TEST forcing bits [R]; ALERT_TEST.regwen
rw0c [R]; the per-pin view aliasing the same state [T][R]; an access to no register ends with an error response [U].

What was settled from the RTL in this repository (third_party/opentitan/rtl, unchanged), because the documents do
not give cycle timing:
  - tlul_adapter_reg (AccessLatency 0): a request is accepted when no response is outstanding; the register write takes
    effect at the end of the accept cycle; the read data is sampled in that cycle; the response follows in the next cycle;
    a write's response data and any error response's data are all ones; a misaligned address (tlul_err) is an error.
  - gpio_reg_top: DATA_IN is a register loaded every cycle from the (filtered) synchronized input, so DATA_IN is three
    flops behind the pin ([T] counts the two synchronizer flops "between the chip input and the DATA_IN register");
    PER_PIN_IO.data_in reads the filtered input directly (one cycle fresher than DATA_IN: not said in [T]/[R]).
  - prim_filter_ctr (CntWidth 4, threshold 15): a counter restarts at 0 when the synchronized input differs from its
    value a cycle earlier, counts to 15 and saturates; the filtered value takes the input when the counter reaches 15.
  - prim_intr_hw ("Event", FlopOutput 1): INTR_STATE |= events | test; the interrupt line is the register
    INTR_STATE & INTR_ENABLE of the previous cycle; a software clear in the same cycle as a new event wins.
  - edge detection compares the filtered input with its value one cycle earlier (gpio.sv data_in_q).
  - HW_STRAPS_* read 0 (GpioAsHwStrapsEn = 0 in rtl/io_gpio.sv); MASKED_OE_*.mask also reads 0 ([R] lists the field rw
    but its register text says the upper half reads 0; the RTL returns 0).
Not modelled: the alert sender (`err` is 0 without a hardware fault, GPIO-006); a write to ALERT_TEST.fatal_fault with
regwen still set raises NotImplementedError so the model never claims a behaviour it does not have."""

M32 = 0xFFFFFFFF
FILTER_THRESH = 15          # prim_filter_ctr thresh_i = {CntWidth{1'b1}}, CntWidth 4 (gpio.sv): "16-cycle filter" [T]

# register offsets [R]
INTR_STATE, INTR_ENABLE, INTR_TEST, ALERT_TEST = 0x00, 0x04, 0x08, 0x0C
DATA_IN, DIRECT_OUT, MASKED_OUT_LOWER, MASKED_OUT_UPPER = 0x10, 0x14, 0x18, 0x1C
DIRECT_OE, MASKED_OE_LOWER, MASKED_OE_UPPER = 0x20, 0x24, 0x28
EN_RISING, EN_FALLING, EN_LVLHIGH, EN_LVLLOW, EN_FILTER = 0x2C, 0x30, 0x34, 0x38, 0x3C
STRAPS_VALID, STRAPS_DATA = 0x40, 0x44
PER_PIN_IO, PER_PIN_CFG = 0x100, 0x200      # PER_PIN_IO_i at 0x100 + 4i; PER_PIN_OE_i at 0x200 + 8i, PER_PIN_INTR_CTRL_i at +4


class ApbTlulBridge:
    """apb2tlul [B] in front of OpenTitan's tlul_adapter_reg (one access at a time). `dev` provides hit(a), read(a)
    and the write is returned to the caller to apply at the clock edge with the device's own update."""

    def __init__(self, aw):
        self.aw = aw
        self.reset()

    def reset(self):
        self.busy = self.done = self.err_q = 0
        self.rdata_q = 0
        self.outstanding = 0              # tlul_adapter_reg outstanding_q
        self.a_rdata, self.a_err = 0, 0   # tlul_adapter_reg rdata_q / error_q

    def step(self, i, dev):
        """Returns (APB outputs of this cycle, write (addr, data) accepted this cycle or None); advances the bridge."""
        psel, pen, pw = i["psel"], i["penable"], i["pwrite"]
        pready = psel & pen & self.done
        out = {"pready": pready, "prdata": self.rdata_q if pready else 0, "pslverr": pready & self.err_q}
        accept = psel and not self.busy and not self.done and not self.outstanding
        wr = None
        if accept:
            a = i["paddr"] & ((1 << self.aw) - 1)
            err = (a & 3) != 0 or not dev.hit(a)            # tlul_err alignment, register-top address miss [U]
            if pw and not err:
                wr = (a, i["pwdata"] & M32)
            rdata = M32 if (err or pw) else dev.read(a)      # tlul_adapter_reg: all ones for a write or an error
        # clock edge
        if self.busy and self.outstanding:                   # response (d_valid) taken by the bridge
            self.busy, self.done, self.rdata_q, self.err_q = 0, 1, self.a_rdata, self.a_err
        if pready:
            self.done = 0
        if accept:
            self.busy, self.outstanding, self.a_rdata, self.a_err = 1, 1, rdata, int(err)
        elif self.outstanding:
            self.outstanding = 0
        return out, wr


class Gpio:
    """OpenTitan gpio, 32 pins, GpioAsyncOn = 1, no straps (rtl/io_gpio.sv)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.sync1 = self.sync2 = 0           # prim_flop_2sync
        self.filt_q = self.stored = 0         # prim_filter_ctr per pin, as 32-bit vectors
        self.ctr = [0] * 32
        self.din_q = 0                        # data_in_q: previous filtered input (edge detection)
        self.din_reg = 0                      # DATA_IN register
        self.intr_state = self.intr_en = self.intr_o = 0
        self.out = self.oe = 0
        self.rise = self.fall = self.hi = self.lo = self.filt_en = 0
        self.regwen = 1                       # ALERT_TEST.regwen, reset 1 [R]

    def data_in_d(self):
        return (self.stored & self.filt_en) | (self.sync2 & ~self.filt_en & M32)

    def hit(self, a):
        return a <= STRAPS_DATA or PER_PIN_IO <= a < PER_PIN_IO + 0x80 or PER_PIN_CFG <= a < PER_PIN_CFG + 0x100

    def read(self, a):
        d = self.data_in_d()
        simple = {INTR_STATE: self.intr_state, INTR_ENABLE: self.intr_en, INTR_TEST: 0, ALERT_TEST: self.regwen << 31,
                  DATA_IN: self.din_reg, DIRECT_OUT: self.out, MASKED_OUT_LOWER: self.out & 0xFFFF,
                  MASKED_OUT_UPPER: self.out >> 16, DIRECT_OE: self.oe, MASKED_OE_LOWER: self.oe & 0xFFFF,
                  MASKED_OE_UPPER: self.oe >> 16, EN_RISING: self.rise, EN_FALLING: self.fall, EN_LVLHIGH: self.hi,
                  EN_LVLLOW: self.lo, EN_FILTER: self.filt_en, STRAPS_VALID: 0, STRAPS_DATA: 0}
        if a in simple:
            return simple[a]
        if a < PER_PIN_CFG:
            p = (a - PER_PIN_IO) >> 2
            return ((self.out >> p) & 1) | (((d >> p) & 1) << 8)
        p, sub = (a - PER_PIN_CFG) >> 3, (a >> 2) & 1
        if sub == 0:
            return (self.oe >> p) & 1
        return sum(((v >> p) & 1) << k for k, v in enumerate((self.rise, self.fall, self.hi, self.lo, self.filt_en)))

    def advance(self, gpio_i, wr):
        d = self.data_in_d()
        ev = ((d & ~self.din_q & self.rise) | (~d & self.din_q & self.fall) | (d & self.hi) | (~d & M32 & self.lo)) & M32
        a, w = wr if wr else (None, 0)
        test = w if a == INTR_TEST else 0
        clr = w if a == INTR_STATE else 0
        n_state = (self.intr_state | ev | test) & ~clr & M32
        self.intr_o = self.intr_state & self.intr_en          # prim_intr_hw output flop
        self.intr_state = n_state
        self.din_reg = self.din_q = d
        # input filter per pin (prim_filter_ctr), then the synchronizer
        s, fq = self.sync2, self.filt_q
        for p in range(32):
            b = (s >> p) & 1
            c = 0 if b != ((fq >> p) & 1) else min(self.ctr[p] + 1, FILTER_THRESH)
            if c == FILTER_THRESH:
                self.stored = (self.stored & ~(1 << p)) | (b << p)
            self.ctr[p] = c
        self.filt_q = s
        self.sync2, self.sync1 = self.sync1, gpio_i & M32
        if a is None:
            return
        lo_hi = lambda v, m, data, sh: (v & ~(m << sh) | ((m & data) << sh)) & M32
        if a == INTR_ENABLE:
            self.intr_en = w
        elif a == ALERT_TEST:
            if (w & 1) and self.regwen:
                raise NotImplementedError("ALERT_TEST.fatal_fault: the alert sender is not modelled")
            self.regwen &= (w >> 31) & 1                       # rw0c [R]
        elif a == DIRECT_OUT:
            self.out = w
        elif a == MASKED_OUT_LOWER:
            self.out = lo_hi(self.out, w >> 16, w & 0xFFFF, 0)
        elif a == MASKED_OUT_UPPER:
            self.out = lo_hi(self.out, w >> 16, w & 0xFFFF, 16)
        elif a == DIRECT_OE:
            self.oe = w
        elif a == MASKED_OE_LOWER:
            self.oe = lo_hi(self.oe, w >> 16, w & 0xFFFF, 0)
        elif a == MASKED_OE_UPPER:
            self.oe = lo_hi(self.oe, w >> 16, w & 0xFFFF, 16)
        elif a == EN_RISING:
            self.rise = w
        elif a == EN_FALLING:
            self.fall = w
        elif a == EN_LVLHIGH:
            self.hi = w
        elif a == EN_LVLLOW:
            self.lo = w
        elif a == EN_FILTER:
            self.filt_en = w
        elif PER_PIN_IO <= a < PER_PIN_CFG:
            p = (a - PER_PIN_IO) >> 2
            self.out = (self.out & ~(1 << p)) | ((w & 1) << p)
        elif a >= PER_PIN_CFG:
            p, sub = (a - PER_PIN_CFG) >> 3, (a >> 2) & 1
            m = ~(1 << p)
            if sub == 0:
                self.oe = (self.oe & m) | ((w & 1) << p)
            else:
                for name, k in (("rise", 0), ("fall", 1), ("hi", 2), ("lo", 3), ("filt_en", 4)):
                    setattr(self, name, (getattr(self, name) & m) | (((w >> k) & 1) << p))
        # INTR_STATE / INTR_TEST handled above; DATA_IN, STRAPS: read-only, the write is ignored without an error


class Model:
    def reset(self):
        self.bus = ApbTlulBridge(aw=10)
        self.gpio = Gpio()

    def step(self, i):
        g = self.gpio
        out = {"gpio_o": g.out, "gpio_en": g.oe, "irq": g.intr_o, "err": 0}
        bo, wr = self.bus.step(i, g)
        out.update(bo)
        g.advance(i["gpio_i"], wr)
        return out
