# Copyright 2026 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""Scenarios of io_uart: OpenTitan's UART behind our APB bridge. The checks compare the serial line
and the register values with OpenTitan's UART documentation at commit 96f90ea5 (hw/ip/uart/doc: theory_of_operation.md,
registers.md). Every APB access takes three cycles (setup, one wait, ready); the checks require `pready` exactly there."""

A = {"INTR_STATE": 0x00, "INTR_ENABLE": 0x04, "INTR_TEST": 0x08, "CTRL": 0x10, "STATUS": 0x14, "RDATA": 0x18, "WDATA": 0x1C,
     "FIFO_CTRL": 0x20, "FIFO_STATUS": 0x24, "OVRD": 0x28, "VAL": 0x2C, "TIMEOUT_CTRL": 0x30, "UNMAPPED": 0x34}
NCO = 0x8000                      # f_baud = f_clk / 16 * NCO / 2^16 (theory_of_operation.md): 16 x-ticks of 2 cycles
BIT = (1 << 16) // NCO * 16       # 32 clock cycles a bit
TX, RX, NF, SLPBK, PAR, ODD = 1 << 0, 1 << 1, 1 << 2, 1 << 4, 1 << 6, 1 << 7


def parity(b, odd):
    p = bin(b).count("1") & 1
    return p ^ 1 if odd else p


class Seq:
    """Builds the stimulus: APB accesses one after the other, and frames on the receive line at given cycles."""

    def __init__(self, amap=None, pins=None):
        self.amap = A if amap is None else amap          # register name -> byte address (other blocks pass their own)
        self.pins = {"rx": 1} if pins is None else pins  # the block's other inputs at their idle values
        self.stim = []
        self.acc = []                 # (cycle of pready, kind, name)
        self.frames = []              # (start cycle, bits)
        self.idle(3)

    def _c(self, **k):
        d = {"psel": 0, "penable": 0, "pwrite": 0, "paddr": 0, "pwdata": 0}
        d.update(self.pins)
        d.update(k)
        self.stim.append(d)

    def idle(self, n=1, **pins):
        """n idle bus cycles; given pins are set from now on."""
        self.pins.update(pins)
        for _ in range(n):
            self._c()

    def access(self, name, data=None):
        w = int(data is not None)
        a = dict(psel=1, pwrite=w, paddr=self.amap[name] if isinstance(name, str) else name, pwdata=data or 0)
        self._c(**a)
        self._c(penable=1, **a)
        self._c(penable=1, **a)
        self.acc.append((len(self.stim) - 1, "w" if w else "r", name))

    def write(self, name, data):
        self.access(name, data)

    def read(self, name):
        self.access(name)

    def frame(self, byte, par=None, stop=1, at=None):
        """A frame on rx from cycle `at` (default: now): start bit, 8 data bits LSB first, parity bit if given, stop bit."""
        bits = [0] + [(byte >> i) & 1 for i in range(8)] + ([par] if par is not None else []) + [stop]
        t = len(self.stim) if at is None else at
        self.frames.append((t, bits))
        return t + len(bits) * BIT

    def low(self, at, cycles):
        self.frames.append((at, [0] * (cycles // BIT)))

    def done(self):
        end = max([len(self.stim)] + [t + len(b) * BIT for t, b in self.frames])
        self.idle(end - len(self.stim) + (2 * BIT if self.frames or "rx" in self.pins else 4))
        for t, bits in self.frames:
            for i, v in enumerate(bits):
                for k in range(BIT):
                    self.stim[t + i * BIT + k]["rx"] = v
        return self.stim


def results(seq, o):
    """The value of every read in order; every access must end with pready in its third cycle, and err must stay low."""
    for t, kind, name in seq.acc:
        assert o[t]["pready"] == 1, f"{kind} {name}: no pready in the access's third cycle ({t})"
        assert o[t - 1]["pready"] == 0, f"{kind} {name}: pready one cycle early"
    bad = [t for t, x in enumerate(o) if x["err"]]
    assert not bad, f"err without a fault at cycles {bad[:5]}"
    return {i: (name, o[t]["prdata"], o[t]["pslverr"]) for i, (t, kind, name) in enumerate(seq.acc) if kind == "r"}


def decode(o, start, nbits):
    """Frames on the tx line from cycle `start`: a falling edge starts a frame; each bit is sampled in its middle."""
    out, t = [], start
    while t < len(o) - 1:
        if o[t - 1]["tx"] == 1 and o[t]["tx"] == 0:
            bits = [o[t + BIT // 2 + i * BIT]["tx"] if t + BIT // 2 + i * BIT < len(o) else None for i in range(nbits)]
            out.append(bits)
            t += nbits * BIT
        else:
            t += 1
    return out


def reads(r):
    return [v for _, v, _ in r.values()]


def reset_values():
    s = Seq()
    for n in ("CTRL", "STATUS", "FIFO_STATUS", "INTR_ENABLE", "FIFO_CTRL"):
        s.read(n)
    stim = s.done()

    def check(o):
        v = reads(results(s, o))
        # registers.md: CTRL 0; STATUS: TXEMPTY, TXIDLE, RXIDLE, RXEMPTY set (bits 2-5); FIFO levels 0; interrupts disabled
        assert v == [0, 0x3C, 0, 0, 0], f"reset values {[hex(x) for x in v]}"
        assert all(x["tx"] == 1 for x in o), "the tx line left its idle level with the transmitter off"
    return stim, check


def line_tx():
    s = Seq()
    s.write("CTRL", (NCO << 16) | TX)
    s.write("WDATA", 0xA5)
    s.write("WDATA", 0x3C)
    t0 = len(s.stim)
    s.idle(2 * 10 * BIT + 4 * BIT)
    s.read("STATUS")
    stim = s.done()

    def check(o):
        v = reads(results(s, o))
        fr = decode(o, t0 - 12, 10)
        want = [[0] + [(b >> i) & 1 for i in range(8)] + [1] for b in (0xA5, 0x3C)]
        assert fr == want, f"tx frames {fr}, want {want}"
        assert v[0] & 0x0C == 0x0C, f"STATUS {v[0]:#x}: TXEMPTY and TXIDLE not set after sending"
    return stim, check


def bit_time():
    """The bit time follows the NCO: half the NCO, twice the bit time."""
    s = Seq()
    s.write("CTRL", ((NCO // 2) << 16) | TX)
    s.write("WDATA", 0x01)
    s.idle(10 * 2 * BIT + 4 * BIT)
    stim = s.done()

    def check(o):
        results(s, o)
        edges = [t for t in range(1, len(o)) if o[t]["tx"] != o[t - 1]["tx"]]
        # 0x01: start 0, d0 1, d1-d7 0, stop 1 -> edges at the start, after 1, 2 and 9 bit times
        d = [e - edges[0] for e in edges]
        assert d == [0, 2 * BIT, 4 * BIT, 18 * BIT], f"edge times {d}, want {[0, 2 * BIT, 4 * BIT, 18 * BIT]}"
    return stim, check


def parity_tx():
    s = Seq()
    s.write("CTRL", (NCO << 16) | TX | PAR | ODD)
    s.write("WDATA", 0xA5)
    s.write("WDATA", 0x01)
    t0 = len(s.stim)
    s.idle(2 * 11 * BIT + 4 * BIT)
    s.write("CTRL", (NCO << 16) | TX | PAR)
    s.write("WDATA", 0x01)
    s.idle(11 * BIT + 4 * BIT)
    stim = s.done()

    def check(o):
        results(s, o)
        fr = decode(o, t0 - 12, 11)
        want = [[0] + [(b >> i) & 1 for i in range(8)] + [parity(b, odd)] + [1] for b, odd in ((0xA5, 1), (0x01, 1), (0x01, 0))]
        assert fr == want, f"tx frames with parity {fr}, want {want}"
    return stim, check


def line_rx():
    s = Seq()
    s.write("CTRL", (NCO << 16) | RX)
    s.idle(4)
    t = s.frame(0x5A)
    s.frame(0xC3, at=t + BIT)
    s.idle(2 * 10 * BIT + 4 * BIT)
    s.read("FIFO_STATUS")
    s.read("RDATA")
    s.read("RDATA")
    s.read("STATUS")
    stim = s.done()

    def check(o):
        v = reads(results(s, o))
        assert (v[0] >> 16) & 0xFF == 2, f"FIFO_STATUS {v[0]:#x}: RXLVL is not 2"
        assert v[1:3] == [0x5A, 0xC3], f"RDATA {[hex(x) for x in v[1:3]]}, want 0x5a 0xc3"
        assert v[3] & 0x20, f"STATUS {v[3]:#x}: RXEMPTY not set after reading both bytes"
    return stim, check


def frame_error():
    s = Seq()
    s.write("CTRL", (NCO << 16) | RX)
    s.write("INTR_ENABLE", 1 << 4)
    s.idle(4)
    s.frame(0x81, stop=0)
    s.idle(10 * BIT + 4 * BIT)
    s.read("INTR_STATE")
    s.read("FIFO_STATUS")
    stim = s.done()

    def check(o):
        v = reads(results(s, o))
        assert v[0] & (1 << 4), f"INTR_STATE {v[0]:#x}: rx_frame_err not set by a low stop bit"
        assert (v[1] >> 16) & 0xFF == 0, f"FIFO_STATUS {v[1]:#x}: a frame with a low stop bit was stored"
        assert any(x["irq"] & (1 << 4) for x in o), "the enabled rx_frame_err interrupt line did not rise"
    return stim, check


def parity_error():
    s = Seq()
    s.write("CTRL", (NCO << 16) | RX | PAR)
    s.idle(4)
    t = s.frame(0x07, par=parity(0x07, 0) ^ 1)
    s.frame(0x07, par=parity(0x07, 0), at=t + BIT)
    s.idle(2 * 11 * BIT + 4 * BIT)
    s.read("INTR_STATE")
    s.read("FIFO_STATUS")
    s.read("RDATA")
    stim = s.done()

    def check(o):
        v = reads(results(s, o))
        assert v[0] & (1 << 7), f"INTR_STATE {v[0]:#x}: rx_parity_err not set by a wrong parity bit"
        assert (v[1] >> 16) & 0xFF == 1 and v[2] == 0x07, f"FIFO_STATUS {v[1]:#x}, RDATA {v[2]:#x}: want only the good frame"
    return stim, check


def loopback():
    s = Seq()
    s.write("CTRL", (NCO << 16) | TX | RX | SLPBK)
    for b in (0x11, 0xEE, 0x5A):
        s.write("WDATA", b)
    s.idle(3 * 10 * BIT + 6 * BIT)
    s.read("FIFO_STATUS")
    for _ in range(3):
        s.read("RDATA")
    stim = s.done()

    def check(o):
        v = reads(results(s, o))
        assert (v[0] >> 16) & 0xFF == 3, f"FIFO_STATUS {v[0]:#x}: RXLVL is not 3"
        assert v[1:] == [0x11, 0xEE, 0x5A], f"looped back {[hex(x) for x in v[1:]]}"
    return stim, check


def bus_errors():
    s = Seq()
    s.read("UNMAPPED")
    s.write("UNMAPPED", 0x1234)
    s.write("CTRL", (NCO << 16) | TX)
    s.read("CTRL")
    stim = s.done()

    def check(o):
        r = results(s, o)
        ends = {i: (n, e) for i, (n, v, e) in r.items()}
        assert ends[0] == ("UNMAPPED", 1), "a read of an unmapped address did not end with pslverr"
        wr = [t for t, k, n in s.acc if k == "w" and n == "UNMAPPED"][0]
        assert o[wr]["pslverr"] == 1, "a write to an unmapped address did not end with pslverr"
        assert r[3][1:] == ((NCO << 16) | TX, 0), "CTRL not written and read back after the errors"
    return stim, check


def fifo_init():
    """Start-up: with the transmitter off, the transmit FIFO is written full (32 bytes), then both FIFOs are reset
    (FIFO_CTRL.TXRST, RXRST). Afterwards the FIFO storage holds known values (it has no reset of its own)."""
    s = Seq()
    for k in range(32):
        s.write("WDATA", (0x5A + 37 * k) & 0xFF)
    s.read("FIFO_STATUS")
    s.write("FIFO_CTRL", 0x3)
    s.read("FIFO_STATUS")
    s.read("STATUS")
    stim = s.done()

    def check(o):
        v = reads(results(s, o))
        assert v[0] & 0xFF == 32, f"FIFO_STATUS {v[0]:#x}: TXLVL is not 32 after 32 writes"
        assert v[1] == 0, f"FIFO_STATUS {v[1]:#x} after FIFO_CTRL.TXRST and RXRST, want 0"
        assert v[2] & 0x24 == 0x24, f"STATUS {v[2]:#x}: TXEMPTY and RXEMPTY not set after the reset"
        assert all(x["tx"] == 1 for x in o), "a byte left on tx with the transmitter off"
    return stim, check


def interrupts():
    """The interrupts the other scenarios leave unobserved (registers.md, theory_of_operation.md): rx_watermark at the
    RXILVL threshold, rx_timeout, rx_break_err after two all-zero frames (RXBLVL 0), tx_done, INTR_TEST, write-1-to-clear,
    the irq lines; with the noise filter (CTRL.NF) on. Then OVRD drives tx, and VAL shows the idle line."""
    s = Seq()
    s.write("INTR_ENABLE", 0x1FF)
    s.write("CTRL", (NCO << 16) | TX | RX | NF)
    s.write("FIFO_CTRL", 1 << 2)                      # RXILVL 1: rx_watermark at 2 bytes
    s.write("TIMEOUT_CTRL", (1 << 31) | 4)             # time-out after 4 bit times without a change
    s.write("WDATA", 0x55)
    s.idle(4)
    t = s.frame(0x11)
    s.frame(0x22, at=t + BIT)
    s.idle(2 * 10 * BIT + 8 * BIT)
    s.read("INTR_STATE")                               # 0: rx_watermark, rx_timeout, tx_done, tx_empty, tx_watermark
    s.write("TIMEOUT_CTRL", 0)
    s.write("INTR_STATE", 0x1FF)
    s.read("INTR_STATE")                               # 1: only the status-type bits remain
    t_brk = len(s.stim) + 4                            # a break: the line low for 19 3/8 bit times, i.e. two all-zero frames
    s.idle(22 * BIT + 8 * BIT)                         # with a low stop bit; it rises within half a bit of the second
                                                       # frame's stop sample, so the third start is rejected in its middle
    s.read("INTR_STATE")                               # 2: rx_frame_err and rx_break_err
    s.read("FIFO_STATUS")                              # 3: the all-zero frames were not stored
    s.write("INTR_TEST", 1 << 3)
    s.read("INTR_STATE")                               # 4: rx_overflow set by the test register
    s.write("OVRD", 0x1)                               # tx forced to OVRD.TXVAL = 0
    t_ovrd = len(s.stim)
    s.idle(4)
    s.read("VAL")                                      # 5: the line idle: all samples 1
    stim = s.done()
    for k in range(19 * BIT + 3 * BIT // 8):
        stim[t_brk + k]["rx"] = 0

    def check(o):
        v = reads(results(s, o))
        want0 = (1 << 1) | (1 << 6) | (1 << 2) | (1 << 8) | (1 << 0)
        assert v[0] & want0 == want0, f"INTR_STATE {v[0]:#x}: want rx_watermark, rx_timeout, tx_done, tx_empty, tx_watermark"
        assert v[1] == (1 << 1) | (1 << 8) | (1 << 0), f"INTR_STATE {v[1]:#x} after clearing: want only the status bits"
        assert v[2] & 0x30 == 0x30, f"INTR_STATE {v[2]:#x}: rx_frame_err and rx_break_err not set by a break"
        assert (v[3] >> 16) & 0xFF == 2, f"FIFO_STATUS {v[3]:#x}: want the two bytes received before, the break's frames not stored"
        assert v[4] & (1 << 3), f"INTR_STATE {v[4]:#x}: INTR_TEST did not set rx_overflow"
        assert v[5] == 0xFFFF, f"VAL {v[5]:#x} with the line idle"
        assert all(o[t]["tx"] == 0 for t in range(t_ovrd + 1, len(o))), "OVRD.TXEN did not force tx to TXVAL"
        for b in (1, 2, 4, 5, 6):
            assert any(x["irq"] >> b & 1 for x in o), f"irq line {b} never rose with the interrupt enabled"
    return stim, check


def fifo_fill():
    """UART-003/005/008 at the FIFOs' full depth: in system loopback at the fastest rate (NCO 0xFFFF, about 16 cycles a
    bit), three rounds each send 64 bytes through the 32-byte transmit FIFO (two fills) into the 64-byte receive FIFO
    (FIFO_STATUS.RXLVL 64, STATUS.RXFULL bit 1), then read all 64 back from RDATA in the order sent; the second round sends the
    first round's bytes inverted and the third the first's again, so every storage bit of both FIFOs is written both ways."""
    s = Seq()
    s.write("CTRL", (0xFFFF << 16) | TX | RX | SLPBK)
    base = [(0x5A + 37 * k) & 0xFF for k in range(64)]
    rounds = []
    for r in range(3):
        data = [b ^ (0xFF if r == 1 else 0) for b in base]
        for half in (data[:32], data[32:]):
            for b in half:
                s.write("WDATA", b)
            s.idle(32 * 10 * 16 + 80)
        lvl = len(s.acc)
        s.read("FIFO_STATUS")
        s.read("STATUS")
        first = len(s.acc)
        for _ in range(64):
            s.read("RDATA")
        s.read("FIFO_STATUS")
        rounds.append((data, lvl, first))
    stim = s.done()

    def check(o):
        r = results(s, o)
        for data, lvl, first in rounds:
            assert (r[lvl][1] >> 16) & 0xFF == 64 and r[lvl + 1][1] & 0x02, f"FIFO_STATUS {r[lvl][1]:#x}, STATUS {r[lvl + 1][1]:#x}: not full"
            got = [r[first + k][1] for k in range(64)]
            assert got == data, f"read back {[hex(x) for x in got[:8]]}..., want {[hex(x) for x in data[:8]]}..."
            assert r[first + 64][1] == 0, f"FIFO_STATUS {r[first + 64][1]:#x} after reading all"
        assert all(x["tx"] == 1 for x in o), "tx left idle in system loopback"
    return stim, check


def reg_patterns():
    """UART-006 and UART-009 over every writable register field, for the fault workload: with the transmitter
    and receiver off, CTRL, INTR_ENABLE, FIFO_CTRL (thresholds), TIMEOUT_CTRL and OVRD are written with alternating bit
    patterns (each field 0 -> 1 -> 0) and read back (registers.md field masks); the receiver runs on an idle line at
    NCO 0x5555 and 0xAAAA and receives nothing (STATUS 0x3C); INTR_TEST sets every interrupt, write-1-to-
    clear clears the event bits, INTR_TEST 0 releases the status bits; every `irq` line rises and falls with INTR_ENABLE;
    OVRD.TXEN drives `tx` with OVRD.TXVAL; misaligned reads and writes end with `pslverr` and change nothing."""
    s = Seq()
    masks = {"CTRL": 0xFFFF03F4, "INTR_ENABLE": 0x1FF, "FIFO_CTRL": 0xFC, "TIMEOUT_CTRL": 0x80FFFFFF}
    pats = (0x55555555, 0xAAAAAAAA, 0x55555555, 0)
    for name, m in masks.items():
        for p in pats:
            s.write(name, p & m)
            s.read(name)
    for nco in (0x5555, 0xAAAA):                       # the receiver on (idle line) at two rates: the baud
        s.write("CTRL", (nco << 16) | RX)              # accumulator runs through all its bits
        s.idle(40)
    s.write("CTRL", 0)
    s.read("STATUS")                                   # receiver idle, FIFOs empty, nothing received
    s.write("INTR_ENABLE", 0x1FF)
    s.write("INTR_TEST", 0x1FF)
    s.read("INTR_STATE")                               # all nine set
    s.write("INTR_TEST", 0)
    s.write("INTR_STATE", 0x1FF)
    s.read("INTR_STATE")                               # the status bits follow their conditions again
    s.write("INTR_ENABLE", 0)
    t_ov = []
    for v in (0x2, 0x1, 0x3, 0x1, 0x0):                # OVRD: TXEN bit 0, TXVAL bit 1
        s.write("OVRD", v)
        t_ov.append((len(s.stim), v))
        s.idle(2)
        s.read("OVRD")
    s.access(A["CTRL"] | 1, None)                      # misaligned read: refused
    s.access(A["CTRL"] | 2, 0xFFFF0003)                # misaligned write: refused, CTRL unchanged
    s.read("CTRL")
    stim = s.done()

    def check(o):
        r = results(s, o)
        v = reads(r)
        k = 0
        for name, m in masks.items():
            for p in pats:
                assert v[k] == p & m, f"{name} read {v[k]:#x}, wrote {p & m:#x}"
                k += 1
        assert v[k] == 0x3C, f"STATUS {v[k]:#x} after the receiver ran on an idle line, want 0x3c"
        k += 1
        assert v[k] == 0x1FF, f"INTR_STATE {v[k]:#x} after INTR_TEST 0x1ff"
        assert v[k + 1] == (1 << 0) | (1 << 8), f"INTR_STATE {v[k + 1]:#x} after clearing: want tx_watermark and tx_empty"
        for j, (t, val) in enumerate(t_ov):
            assert v[k + 2 + j] == val, f"OVRD read {v[k + 2 + j]:#x}, wrote {val:#x}"
            want = (val >> 1) & 1 if val & 1 else 1
            assert o[t + 3]["tx"] == want, f"tx {o[t + 3]['tx']} with OVRD {val:#x}"
        mis = [i for i, (n, _, _) in r.items() if not isinstance(n, str)]
        assert all(r[i][2] == 1 for i in mis), "a misaligned read did not end with pslverr"
        wr = [t for t, kind, n in s.acc if kind == "w" and not isinstance(n, str)][0]
        assert o[wr]["pslverr"] == 1, "a misaligned write did not end with pslverr"
        assert v[-1] == 0, f"CTRL {v[-1]:#x} after a misaligned write, want 0"
        for b in range(9):
            assert any(x["irq"] >> b & 1 for x in o) and o[-1]["irq"] >> b & 1 == 0, f"irq line {b} did not rise and fall"
    return stim, check


def txfifo_patterns():
    """UART-008 and UART-001 over the transmit FIFO's storage (fault workload): with the transmitter off, the
    32 entries are written with a pattern, emptied by TXRST, written with the inverted pattern, emptied, and written with the
    pattern again (every storage bit 0 -> 1 -> 0 or 1 -> 0 -> 1; TXLVL 32 each time); then the transmitter starts at the
    fastest rate (NCO 0xFFFF, 16 cycles a bit) and the first four bytes leave on `tx` in order; TXRST empties the rest."""
    s = Seq()
    base = [(0x96 + 0x3B * k) & 0xFF for k in range(32)]
    lv = []
    for r in range(3):
        for b in base:
            s.write("WDATA", b ^ (0xFF if r == 1 else 0))
        lv.append(len(s.acc))
        s.read("FIFO_STATUS")
        if r < 2:
            s.write("FIFO_CTRL", 0x2)
    s.write("CTRL", (0xFFFF << 16) | TX)
    t0 = len(s.stim)
    s.idle(4 * 10 * 16 + 4)
    s.write("CTRL", 0)
    s.write("FIFO_CTRL", 0x2)
    s.read("FIFO_STATUS")
    stim = s.done()

    def check(o):
        r = results(s, o)
        for i in lv:
            assert r[i][1] & 0xFF == 32, f"FIFO_STATUS {r[i][1]:#x}: TXLVL is not 32"
        assert r[len(s.acc) - 1][1] == 0, f"FIFO_STATUS {r[len(s.acc) - 1][1]:#x} after TXRST"
        assert all(x["tx"] == 1 for x in o[:t0]), "tx left idle with the transmitter off"
        edges = [t for t in range(t0, len(o)) if o[t - 1]["tx"] == 1 and o[t]["tx"] == 0]
        fr, t = [], t0
        while len(fr) < 4:
            t = next(e for e in range(t, len(o)) if o[e - 1]["tx"] == 1 and o[e]["tx"] == 0)
            bits = [o[t + 8 + 16 * i]["tx"] for i in range(10)]
            fr.append(bits)
            t += 10 * 16 - 4
        want = [[0] + [(b >> i) & 1 for i in range(8)] + [1] for b in base[:4]]
        assert fr == want and edges, f"tx frames {fr}, want {want}"
    return stim, check


TESTS = [
    ("reset_values", ["UART-006", "UART-007"], reset_values),
    ("line_tx", ["UART-001", "UART-007"], line_tx),
    ("bit_time", ["UART-001"], bit_time),
    ("parity_tx", ["UART-002"], parity_tx),
    ("line_rx", ["UART-003", "UART-007"], line_rx),
    ("frame_error", ["UART-004"], frame_error),
    ("parity_error", ["UART-004"], parity_error),
    ("loopback", ["UART-005", "UART-007"], loopback),
    ("bus_errors", ["UART-006", "UART-007"], bus_errors),
    ("fifo_init", ["UART-008", "UART-007"], fifo_init),
    ("interrupts", ["UART-009"], interrupts),
    ("fifo_fill", ["UART-003", "UART-005", "UART-007", "UART-008"], fifo_fill),
    ("reg_patterns", ["UART-006", "UART-009"], reg_patterns),
    ("txfifo_patterns", ["UART-001", "UART-007", "UART-008"], txfifo_patterns),
]
