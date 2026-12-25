# Copyright 2027 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""Cycle model of io_i2c: OpenTitan's I2C (commit 96f90ea5) behind our APB to TileLink-UL bridge (apb2tlul).

step(i) returns this cycle's outputs (the runner's convention: registered state, plus the combinational paths from this
cycle's inputs: `pready`, `prdata`, `pslverr`), then advances every register by one clock edge.

Public sources (OpenTitan at commit 96f90ea5ed3ecead5a32ecdb1dfc6349aa340586, Apache-2.0):
  [TOO] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/i2c/doc/theory_of_operation.md
        controller module (format FIFO entries with START / STOP / READB / RCONT / NAKOK flags, the timing parameters
        and how they set each phase of START, data bits, ACK and STOP, clock stretching, halting on an unexpected NACK),
        target module (address and mask matching, ACK, ACQ FIFO entries with their signal, TX FIFO, stretching when the
        ACQ FIFO is nearly full or the TX FIFO empty), bus monitor (START / STOP detection, bus free after t_buf).
  [REG] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/i2c/doc/registers.md
        register map 0x00-0x7C, field positions, access types and reset values (INTR_STATE status-type bits
        fmt_threshold, rx_threshold, acq_threshold, controller_halt, tx_stretch, tx_threshold, acq_stretch; the others
        W1C), FIFO depths (64; ACQ 268), FDATA, ACQDATA.SIGNAL codes, CONTROLLER_EVENTS, TARGET_EVENTS.
  [PG]  https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/i2c/doc/programmers_guide.md
        how TIMING0-4 map to the I2C specification's tHIGH, tLOW, tr, tf, tSU;STA, tHD;STA, tSU;DAT, tHD;DAT, tSU;STO, tBUF.
  [IF]  https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/i2c/doc/interfaces.md
        the 15 interrupts and their order, open-drain pads (cio_*_o = 0, the enable pulls the line low).
  [INTR] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/doc/contributing/hw/comportability/README.md
        event-type interrupts latch until cleared, status-type follow their condition, irq = INTR_STATE AND INTR_ENABLE.
  [UM]  NXP UM10204, I2C-bus specification and user manual, rev. 7 (https://www.nxp.com/docs/en/user-guide/UM10204.pdf):
        START (SDA falls while SCL high), STOP (SDA rises while SCL high), data valid while SCL high, MSB first,
        ACK = SDA low on the ninth clock, the 7-bit address followed by R/W (1 = read), clock stretching.
  [APB] AMBA APB protocol specification (Arm IHI 0024, https://developer.arm.com/documentation/ihi0024/latest/).

Points settled from the RTL in this repository (the documents do not fix them to the cycle):
  - bridge and register adapter: as io_uart (../uart/model.py, ApbTlulBridge): the register file is read and
    written in the APB setup cycle, `pready` in the third cycle; a write answers 0xFFFFFFFF (no TL-UL socket in front
    of i2c_reg_top); a misaligned address is refused; all 32 word addresses are mapped (i2c_reg_top.sv).
  - FDATA, TXDATA and FIFO_CTRL act one cycle after the write (their `qe` passes a flop in i2c_reg_top.sv); INTR_TEST,
    TARGET_ACK_CTRL act in the write's cycle (external registers); RDATA and ACQDATA pop at the end of the read's setup
    cycle; TARGET_NACK_COUNT clears on read.
  - the four FIFOs (i2c_fifos.sv, i2c_fifo_sync_sram_adapter.sv): each is a 2-entry input buffer, a share of one
    single-port RAM (Depth - 2 entries) and a 2-entry output buffer, both buffers pass-through (an entry written into
    an empty FIFO is readable in the same cycle); the RAM is shared through a round-robin arbiter (prim_arbiter_tree),
    a RAM read lands in the output buffer the next cycle; the level is the sum of all four places; both buffers refuse
    writes and reads in the first cycle after reset (prim_fifo_sync `under_rst`).
  - both lines pass a 2-flop synchronizer (reset 1); the controller's and the target's drive are ANDed and registered
    (scl_out_fsm, sda_out_fsm); the line the block sees is the pin AND its own drive (rtl/io_i2c.sv).
  - the controller (i2c_controller_fsm.sv): states and their counter loads (tSetupStart = t_r + tsu_sta, tHoldStart =
    t_f + thd_sta, tClockStart = thd_dat, tClockLow = tlow - thd_dat, tClockPulse = t_r + thigh, tClockHigh = thigh,
    tHoldBit = t_f + thd_dat, tClockStop = t_f + tlow - thd_dat, tSetupStop = t_r + tsu_sto), the counter runs while
    enabled and leaves a state at 1; SDA sampled in the last cycle of the clock pulse; stretch prediction after
    2 + t_r cycles of SCL held low; an unexpected NACK sets CONTROLLER_EVENTS.NACK, which halts it in Idle with SCL
    held low while a transaction is open.
  - the target (i2c_target_fsm.sv): bit counter on SCL falling edges, input byte on rising edges, ACK driven thd_dat
    cycles after SCL falls, ACQ entries written at the end of the ACK's hold, the address entry signal START (1) or
    RESTART (3), STOP (2) written when the STOP is detected (only if addressed); stretches while the ACQ FIFO has two or
    fewer free places, and in a read while the TX FIFO is empty or the ACQ FIFO holds more than one entry.
  - the bus monitor (i2c_bus_monitor.sv): START / STOP need the lines stable for thd_dat cycles after the edge; the bus
    is busy from a low line to the STOP, then free after t_buf (single-controller mode: busy only during t_buf).
  - SDA interference / arbitration loss checked once the line had t_r + 2 cycles to settle since the block's own
    drive changed (bus_event_detect_cnt, reset 2047).
  - interrupt lines are registered (prim_intr_hw); a status-type INTR_STATE bit is its condition registered once.
  - where the RTL and [TOO] differ or [TOO] is silent: after a read that the controller ends with a NACK, the
    target's STOP entry is signal STOP (2), not NACK_STOP (6), although [TOO] says the ACK/NACK bit of the last byte
    sits in the STOP entry's MSB (the RTL sets it only for the target's own NACK or a bus timeout; read_two_bytes,
    ACQDATA 0x244); the STOP entry's byte is the target's input register (0x44 there), which [REG] leaves undefined.
  - not modelled (no scenario reaches them; the fault campaign compares the functional outputs): line loopback
    (CTRL.LLPBK), ALERT_TEST and integrity faults (`err` is 0).
"""
import importlib.util
import os

_s = importlib.util.spec_from_file_location("io_uart_model", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uart", "model.py"))
_u = importlib.util.module_from_spec(_s)
_s.loader.exec_module(_u)
ApbTlulBridge, ONES = _u.ApbTlulBridge, _u.ONES

FIFO_DEPTH, ACQ_DEPTH = 64, 268          # i2c_reg_pkg.sv FifoDepth / AcqFifoDepth ([REG] HOST/TARGET_FIFO_STATUS)
BUF = 2                                  # i2c_fifo_sync_sram_adapter.sv InpBufDepth / OupBufDepth
M16, M31, M30 = 0xFFFF, 0x7FFFFFFF, 0x3FFFFFFF
REGS = {0x00: "INTR_STATE", 0x04: "INTR_ENABLE", 0x08: "INTR_TEST", 0x0C: "ALERT_TEST", 0x10: "CTRL", 0x14: "STATUS",
        0x18: "RDATA", 0x1C: "FDATA", 0x20: "FIFO_CTRL", 0x24: "HOST_FIFO_CONFIG", 0x28: "TARGET_FIFO_CONFIG",
        0x2C: "HOST_FIFO_STATUS", 0x30: "TARGET_FIFO_STATUS", 0x34: "OVRD", 0x38: "VAL", 0x3C: "TIMING0",
        0x40: "TIMING1", 0x44: "TIMING2", 0x48: "TIMING3", 0x4C: "TIMING4", 0x50: "TIMEOUT_CTRL", 0x54: "TARGET_ID",
        0x58: "ACQDATA", 0x5C: "TXDATA", 0x60: "HOST_TIMEOUT_CTRL", 0x64: "TARGET_TIMEOUT_CTRL",
        0x68: "TARGET_NACK_COUNT", 0x6C: "TARGET_ACK_CTRL", 0x70: "ACQ_FIFO_NEXT_DATA",
        0x74: "HOST_NACK_HANDLER_TIMEOUT", 0x78: "CONTROLLER_EVENTS", 0x7C: "TARGET_EVENTS"}       # [REG] offsets
# software read/write registers and their writable bits ([REG] field positions)
RW = {"INTR_ENABLE": 0x7FFF, "CTRL": 0x7F, "HOST_FIFO_CONFIG": 0x0FFF0FFF, "TARGET_FIFO_CONFIG": 0x0FFF0FFF,
      "OVRD": 0x7, "TIMING0": 0x1FFF1FFF, "TIMING1": 0x01FF03FF, "TIMING2": 0x1FFF1FFF, "TIMING3": 0x1FFF01FF,
      "TIMING4": 0x1FFF1FFF, "TIMEOUT_CTRL": 0xFFFFFFFF, "TARGET_ID": 0x0FFFFFFF, "HOST_TIMEOUT_CTRL": 0xFFFFF,
      "TARGET_TIMEOUT_CTRL": 0xFFFFFFFF, "HOST_NACK_HANDLER_TIMEOUT": 0xFFFFFFFF}
STATUS_INTR = (0, 1, 2, 4, 10, 11, 12)   # [REG] INTR_STATE read-only (status-type) bits
# ACQDATA.SIGNAL codes ([REG], i2c_pkg.sv)
ACQ_DATA, ACQ_START, ACQ_STOP, ACQ_RESTART, ACQ_NACK, ACQ_NACK_START, ACQ_NACK_STOP = range(7)

# controller states (i2c_controller_fsm.sv)
(C_IDLE, C_ACTIVE, C_POP, C_SETUPSTART, C_HOLDSTART, C_CLOCKSTART, C_SETUPSTOP, C_HOLDSTOP, C_CLOCKSTOP, C_CLOCKLOW,
 C_CLOCKPULSE, C_HOLDBIT, C_CLOCKLOWACK, C_CLOCKPULSEACK, C_HOLDDEVACK, C_READCLOCKLOW, C_READCLOCKPULSE,
 C_READHOLDBIT, C_HOSTCLOCKLOWACK, C_HOSTCLOCKPULSEACK, C_HOSTHOLDBITACK) = range(21)
# target states (i2c_target_fsm.sv)
(T_IDLE, T_ACQSTART, T_ADDRREAD, T_ADDRACKWAIT, T_ADDRACKSETUP, T_ADDRACKPULSE, T_ADDRACKHOLD, T_TXWAIT, T_TXSETUP,
 T_TXPULSE, T_TXHOLD, T_TXACK, T_TXACKPULSE, T_WAITSTOP, T_ACQBYTE, T_ACQACKWAIT, T_ACQACKSETUP, T_ACQACKPULSE,
 T_ACQACKHOLD, T_STRADDRACK, T_STRADDRACKSETUP, T_STRADDR, T_STRTX, T_STRTXSETUP, T_STRACQFULL, T_STRACQSETUP) = range(26)
# bus monitor states
B_FREE, B_LOW, B_HIGH, B_STOP = range(4)


class Buf:
    """prim_fifo_sync, Pass 1, OutputZeroIfEmpty 1, Depth >= 2."""

    def __init__(self, depth):
        self.depth, self.q = depth, []

    def front(self, wvalid, wdata, under_rst):
        full = len(self.q) == self.depth
        wready = not full and not under_rst
        rvalid = (len(self.q) > 0 or wvalid) and not under_rst
        rdata = self.q[0] if self.q else (wdata if wvalid else 0)
        return wready, rvalid, rdata, full

    def commit(self, wvalid, wdata, rready, clr, under_rst):
        wready, rvalid, _, _ = self.front(wvalid, wdata, under_rst)
        if clr:
            self.q = []
            return
        if wvalid and wready:
            self.q.append(wdata)
        if rvalid and rready and not under_rst:
            self.q.pop(0)


class SramFifo:
    """i2c_fifo_sync_sram_adapter: input buffer, RAM share (depth - 2), output buffer."""

    def __init__(self, depth):
        self.inp, self.oup = Buf(BUF), Buf(BUF)
        self.cap = depth - BUF
        self.sram = []
        self.read_prev, self.ram_out = 0, 0

    def front(self, wvalid, wdata, ur):
        """The cycle's combinational view before the reader's `rready`; returns (wready, rvalid, rdata, depth)."""
        self.ur = ur
        sram_full, sram_empty = len(self.sram) == self.cap, not self.sram
        inp_wready = len(self.inp.q) < BUF and not ur
        oup_full = len(self.oup.q) == BUF
        self.wready = inp_wready and not (sram_full and oup_full)
        self.inp_wvalid, self.wdata = bool(wvalid and self.wready), wdata
        _, self.inp_rvalid, self.inp_rdata, _ = self.inp.front(self.inp_wvalid, wdata, ur)
        oup_wready = not oup_full and not ur
        self.oup_almost_full = len(self.oup.q) >= BUF - 1
        self.oup_full = oup_full
        self.oup_wvalid, self.oup_wdata = 0, self.inp_rdata
        if self.read_prev:
            self.oup_wvalid, self.oup_wdata = 1, self.ram_out
        if not sram_empty:
            self.mode = "A"
        elif oup_wready and not self.read_prev:
            self.mode = "B"
            self.oup_wvalid, self.oup_wdata = self.inp_rvalid, self.inp_rdata
            self.inp_rready_b = oup_wready
        else:
            self.mode = "C"
        _, self.rvalid, self.rdata, _ = self.oup.front(self.oup_wvalid, self.oup_wdata, ur)
        self.sram_full = sram_full
        depth = len(self.inp.q) + len(self.sram) + len(self.oup.q) + self.read_prev
        return self.wready, self.rvalid, self.rdata, depth

    def request(self, rready):
        self.rready = rready
        self.req, self.write = 0, 0
        if self.mode == "A":
            if not ((self.oup_almost_full and self.oup_wvalid) or self.oup_full) or (self.rvalid and rready):
                self.req, self.write = 1, 0
            else:
                self.req, self.write = int(not self.sram_full and self.inp_rvalid), 1
        elif self.mode == "C":
            self.req, self.write = int(not self.sram_full and self.inp_rvalid), 1
        return self.req

    def commit(self, gnt, clr):
        ur = self.ur
        access = self.req and gnt
        if self.mode == "B":
            inp_rready = self.inp_rready_b
        elif self.write:
            inp_rready = not self.sram_full and gnt
        else:
            inp_rready = 0
        inp_rdata = self.inp_rdata
        rd_val = None
        if access and not self.write:
            rd_val = self.sram[0]
        self.inp.commit(self.inp_wvalid, self.wdata, inp_rready, clr, ur)
        self.oup.commit(self.oup_wvalid, self.oup_wdata, self.rready, clr, ur)
        if clr:
            self.sram = []
        else:
            if access and self.write:
                self.sram.append(inp_rdata)
            if access and not self.write:
                self.sram.pop(0)
        if rd_val is not None:
            self.ram_out = rd_val
        self.read_prev = 0 if clr else int(bool(access and not self.write))


class Arbiter:
    """prim_arbiter_tree, N = 4, ready_i = 1: round robin over a binary tree."""

    def __init__(self):
        self.mask = [0, 0, 0, 0]

    def grant(self, req):
        req_t, prio_t, idx_t = [0] * 7, [0] * 7, [0] * 7
        for k in range(4):
            req_t[3 + k], prio_t[3 + k], idx_t[3 + k] = req[k], req[k] & self.mask[k], k
        sel = {}
        for pa in (2, 1, 0):
            c0, c1 = 2 * pa + 1, 2 * pa + 2
            s = (1 - req_t[c0]) | ((1 - prio_t[c0]) & prio_t[c1])
            sel[pa] = s
            req_t[pa], prio_t[pa] = req_t[c0] | req_t[c1], prio_t[c0] | prio_t[c1]
            idx_t[pa] = idx_t[c1] if s else idx_t[c0]
        sel_t, mask_t = [0] * 7, [0] * 7
        sel_t[0], mask_t[0] = 1, 0
        for pa in (0, 1, 2):
            c0, c1 = 2 * pa + 1, 2 * pa + 2
            sel_t[c0] = sel_t[pa] & (1 - sel[pa])
            sel_t[c1] = sel_t[pa] & sel[pa]
            mask_t[c0] = mask_t[pa]
            mask_t[c1] = mask_t[pa] | sel_t[c0]
        gnt = [req[k] & sel_t[3 + k] for k in range(4)]
        if any(req):
            self.mask = [mask_t[3 + k] for k in range(4)]
        return gnt


class Model:
    def reset(self):
        self.bus = ApbTlulBridge()
        self.r = {n: 0 for n in RW}
        self.intr_state, self.test_q, self.irq = 0, 0, 0
        self.alert_regwen = 1
        self.fdata_q, self.fdata_qe = 0, 0
        self.fifo_ctrl_q, self.fifo_ctrl_qe = 0, 0
        self.txdata_q, self.txdata_qe = 0, 0
        self.ctrl_events, self.tgt_events, self.nack_count = 0, 0, 0
        self.fmt, self.rx, self.tx, self.acq = SramFifo(FIFO_DEPTH), SramFifo(FIFO_DEPTH), SramFifo(FIFO_DEPTH), SramFifo(ACQ_DEPTH)
        self.arb = Arbiter()
        self.under_rst = 1
        # core
        self.scl_out, self.sda_out = 1, 1
        self.scl_s1 = self.scl_s2 = self.sda_s1 = self.sda_s2 = 1
        self.scl_rx_val = self.sda_rx_val = 0
        self.scl_fsm_q = self.sda_fsm_q = 1
        self.evt_cnt = 0x7FF
        # bus monitor
        self.b = dict(me_q=0, scl_q=1, sda_q=1, cnt=0, start_p=0, stop_p=0, rel=0, det_q=0, st=B_FREE)
        # controller
        self.c = dict(st=C_IDLE, tc=M16, stretch=0, pred=0, nakc=0, nake=0, bit=7, rbyte=0, byte=0, scl_q=1, sda_q=1,
                      started=0, pend=0, auto_stop=0)
        # target
        self.t = dict(st=T_IDLE, tc=M16, sact=0, aack=0, nack=0, scl_q=1, restart=0, xact=0, xfer=0, bit=0, ibyte=0,
                      hack=0, rw=0, sda_q=1)

    # ------------------------------------------------------------------ controller (i2c_controller_fsm.sv)
    def _controller(self, x):
        c = self.c
        st, tc, scl, sda, scl_q, sda_q = c["st"], c["tc"], x["scl"], x["sda"], c["scl_q"], c["sda_q"]
        started, pend = c["started"], c["pend"]
        rv = x["fmt_rvalid"]
        fb = x["fmt_rdata"] & 0xFF if rv else 0
        f_start, f_stop, f_readb, f_rcont, f_nakok = [((x["fmt_rdata"] >> b) & 1) if rv else 0 for b in (8, 9, 10, 11, 12)]
        host_en = x["host_en"]
        bit, byte = c["bit"], c["byte"]
        o = dict(idle=1, sda=1, scl=1, tx=0, log_start=0, log_stop=0, pop=0, rx_w=0, rx_d=0, nak=0, scl_int=0,
                 sym_fail=0, unstable=0, done=0, stretch_en=0)
        if st == C_IDLE:
            if started:
                o.update(idle=0, scl=0)
        elif st == C_SETUPSTART:
            o.update(idle=0, sda=1, scl=1, tx=1, stretch_en=started)
            if started and not scl and scl_q:
                o["sym_fail"] = 1
            elif tc == 1:
                o["log_start"], o["done"] = 1, pend
        elif st == C_HOLDSTART:
            o.update(idle=0, sda=0, scl=1, tx=1)
            if scl_q and not scl:
                o["scl_int"] = 1
        elif st == C_CLOCKSTART:
            o.update(idle=0, sda=0, scl=0, tx=1)
        elif st == C_CLOCKLOW:
            o.update(idle=0, sda=1 if pend else (fb >> bit) & 1, scl=0, tx=1)
        elif st in (C_CLOCKPULSE, C_CLOCKPULSEACK, C_READCLOCKPULSE, C_HOSTCLOCKPULSEACK):
            o.update(idle=0, scl=1, stretch_en=1)
            if st == C_CLOCKPULSE:
                o.update(sda=(fb >> bit) & 1, tx=1)
            elif st == C_CLOCKPULSEACK:
                o["sda"] = 1
                if not scl_q and scl and sda and not f_nakok:
                    o["nak"] = 1
            elif st == C_HOSTCLOCKPULSEACK:
                o.update(sda=0 if f_rcont else (1 if byte == 1 else 0), tx=1)
            if scl_q and not scl:
                o["scl_int"] = 1
            if scl_q and scl and sda_q != sda:
                o["unstable"] = 1
        elif st == C_HOLDBIT:
            o.update(idle=0, sda=(fb >> bit) & 1, scl=0, tx=1)
        elif st in (C_CLOCKLOWACK, C_HOLDDEVACK, C_READCLOCKLOW):
            o.update(idle=0, sda=1, scl=0)
        elif st == C_READHOLDBIT:
            o.update(idle=0, scl=0)
            if bit == 0 and tc == 1:
                o["rx_w"], o["rx_d"] = 1, c["rbyte"]
        elif st in (C_HOSTCLOCKLOWACK, C_HOSTHOLDBITACK):
            o.update(idle=0, scl=0, tx=1, sda=0 if f_rcont else (1 if byte == 1 else 0))
        elif st == C_CLOCKSTOP:
            o.update(idle=0, sda=0, scl=0, tx=1)
        elif st == C_SETUPSTOP:
            o.update(idle=0, sda=0, scl=1, tx=1, stretch_en=1)
            if not scl and scl_q:
                o["sym_fail"] = 1
        elif st == C_HOLDSTOP:
            o.update(idle=0, sda=1, scl=1, done=1)
            if not sda and not scl:
                o["sym_fail"] = 1
            elif sda:
                o["log_stop"] = 1
        elif st == C_ACTIVE:
            o.update(idle=0, scl=int(bool(f_start and not started)))
        elif st == C_POP:
            o.update(idle=0, scl=1 if f_stop else 0, pop=1)
        o.update(fb=fb, f_start=f_start, f_stop=f_stop, f_readb=f_readb)
        return o

    def _controller_next(self, x, o, sda_interference):
        c = self.c
        st, tc, scl, sda, scl_q, sda_q = c["st"], c["tc"], x["scl"], x["sda"], c["scl_q"], c["sda_q"]
        started, pend, pred = c["started"], c["pend"], c["pred"]
        host_en = x["host_en"]
        fb, f_start, f_stop, f_readb = o["fb"], o["f_start"], o["f_stop"], o["f_readb"]
        unexp_nak, nak_to = x["unexp_nak"], x["nak_timeout"]
        tm = x["tm"]
        load, sel = 0, None
        bit_decr = bit_clr = byte_decr = byte_clr = rbyte_clr = shift = req_restart = 0
        auto_stop = c["auto_stop"]
        nst = st
        if st == C_IDLE:
            if host_en:
                if unexp_nak or nak_to or x["halt"]:
                    if started and c["nake"]:
                        auto_stop, nst, load, sel = 1, C_CLOCKSTOP, 1, "ClockStop"
                elif x["fmt_rvalid"]:
                    if started or x["bus_free"]:
                        nst = C_ACTIVE
            elif started and not host_en:
                auto_stop, nst, load, sel = 1, C_CLOCKSTOP, 1, "ClockStop"
        elif st == C_SETUPSTART:
            if not started and not scl:
                nst = C_IDLE
            elif started and not scl and not scl_q and pred:
                load, sel = 1, "SetupStart"
            elif started and not scl and scl_q:
                nst = C_IDLE
            elif tc == 1:
                nst, load, sel = C_HOLDSTART, 1, "HoldStart"
        elif st == C_HOLDSTART:
            if tc == 1 or (not scl and scl_q):
                nst, load, sel = C_CLOCKSTART, 1, "ClockStart"
        elif st == C_CLOCKSTART:
            if tc == 1:
                nst, load, sel = C_CLOCKLOW, 1, "ClockLow"
        elif st == C_CLOCKLOW:
            if tc == 1:
                load = 1
                if pend:
                    nst, sel = C_SETUPSTART, "SetupStart"
                else:
                    nst, sel = C_CLOCKPULSE, "ClockPulse"
        elif st == C_CLOCKPULSE:
            if not scl and not scl_q and pred:
                load, sel = 1, "ClockHigh"
            elif scl_q and scl and sda_q != sda:
                nst = C_IDLE
            elif tc == 1 or (not scl and scl_q):
                nst, load, sel = C_HOLDBIT, 1, "HoldBit"
        elif st == C_HOLDBIT:
            if tc == 1:
                load, sel = 1, "ClockLow"
                if c["bit"] == 0:
                    nst, bit_clr = C_CLOCKLOWACK, 1
                else:
                    nst, bit_decr = C_CLOCKLOW, 1
        elif st == C_CLOCKLOWACK:
            if tc == 1:
                nst, load, sel = C_CLOCKPULSEACK, 1, "ClockPulse"
        elif st == C_CLOCKPULSEACK:
            if not scl and not scl_q and pred:
                load, sel = 1, "ClockHigh"
            elif scl_q and scl and sda_q != sda:
                nst = C_IDLE
            elif tc == 1 or (not scl and scl_q):
                nst, load, sel = C_HOLDDEVACK, 1, "HoldBit"
        elif st == C_HOLDDEVACK:
            if tc == 1:
                if f_stop:
                    nst, load, sel = C_CLOCKSTOP, 1, "ClockStop"
                else:
                    nst, load, sel = C_POP, 1, "NoDelay"
        elif st == C_READCLOCKLOW:
            if tc == 1:
                nst, load, sel = C_READCLOCKPULSE, 1, "ClockPulse"
        elif st == C_READCLOCKPULSE:
            if not scl and not scl_q and pred:
                load, sel = 1, "ClockHigh"
            elif scl_q and scl and sda_q != sda:
                nst = C_IDLE
            elif tc == 1 or (not scl and scl_q):
                nst, load, sel, shift = C_READHOLDBIT, 1, "HoldBit", 1
        elif st == C_READHOLDBIT:
            if tc == 1:
                load, sel = 1, "ClockLow"
                if c["bit"] == 0:
                    nst, bit_clr, rbyte_clr = C_HOSTCLOCKLOWACK, 1, 1
                else:
                    nst, bit_decr = C_READCLOCKLOW, 1
        elif st == C_HOSTCLOCKLOWACK:
            if tc == 1:
                nst, load, sel = C_HOSTCLOCKPULSEACK, 1, "ClockPulse"
        elif st == C_HOSTCLOCKPULSEACK:
            if not scl and not scl_q and pred:
                load, sel = 1, "ClockHigh"
            elif scl_q and scl and sda_q != sda:
                nst = C_IDLE
            elif tc == 1 or (not scl and scl_q):
                nst, load, sel = C_HOSTHOLDBITACK, 1, "HoldBit"
        elif st == C_HOSTHOLDBITACK:
            if tc == 1:
                if c["byte"] == 1:
                    if f_stop:
                        nst, load, sel = C_CLOCKSTOP, 1, "ClockStop"
                    else:
                        nst, load, sel = C_POP, 1, "NoDelay"
                else:
                    nst, load, sel, byte_decr = C_READCLOCKLOW, 1, "ClockLow", 1
        elif st == C_CLOCKSTOP:
            if tc == 1:
                nst, load, sel = C_SETUPSTOP, 1, "SetupStop"
        elif st == C_SETUPSTOP:
            if not scl and not scl_q and pred:
                load, sel = 1, "SetupStop"
            elif not scl and scl_q:
                nst = C_IDLE
            elif tc == 1:
                nst = C_HOLDSTOP
        elif st == C_HOLDSTOP:
            if not sda and not scl:
                nst, auto_stop = C_IDLE, 0
            elif sda:
                auto_stop = 0
                nst, load, sel = (C_IDLE if c["auto_stop"] else C_POP), 1, "NoDelay"
        elif st == C_ACTIVE:
            if f_readb:
                byte_clr, nst, load, sel = 1, C_READCLOCKLOW, 1, "ClockLow"
            elif f_start and not started:
                nst, load, sel = C_SETUPSTART, 1, "SetupStart"
            else:
                nst, load, sel, req_restart = C_CLOCKLOW, 1, "ClockLow", f_start
        elif st == C_POP:
            if not host_en and started:
                auto_stop, nst, load, sel = 1, C_CLOCKSTOP, 1, "ClockStop"
            elif not host_en or x["fmt_depth"] == 1 or unexp_nak or not started:
                nst, load, sel = C_IDLE, 1, "NoDelay"
            else:
                nst, load, sel = C_ACTIVE, 1, "NoDelay"
        if started and (sda_interference or o["sym_fail"]):
            nst = C_IDLE
        arb_lost = o["unstable"] or sda_interference or o["sym_fail"]
        # ---- sequential
        if load:
            tc = {"SetupStart": tm["t_r"] + tm["tsu_sta"], "HoldStart": tm["t_f"] + tm["thd_sta"],
                  "ClockStart": tm["thd_dat"], "ClockLow": tm["tlow"] - tm["thd_dat"],
                  "ClockPulse": tm["t_r"] + tm["thigh"], "ClockHigh": tm["thigh"], "HoldBit": tm["t_f"] + tm["thd_dat"],
                  "ClockStop": tm["t_f"] + tm["tlow"] - tm["thd_dat"], "SetupStop": tm["t_r"] + tm["tsu_sto"],
                  "NoDelay": 1}[sel] & M16
        elif host_en or (not o["idle"] and not host_en):
            tc = (tc - 1) & M16
        stretch = (c["stretch"] + 1) & M31 if (o["stretch_en"] and not scl) else 0
        if c["stretch"] == 2 + tm["t_r"]:
            c["pred"] = 1
        elif not o["stretch_en"]:
            c["pred"] = 0
        c["stretch"] = stretch
        incr_nak = unexp_nak and host_en and st == C_IDLE and x["hnh_en"] and not nak_to
        if incr_nak:
            if c["nakc"] > x["hnh_to"]:
                c["nake"] = 1
            c["nakc"] = (c["nakc"] + 1) & M31
        else:
            c["nakc"], c["nake"] = 0, 0
        if bit_clr:
            c["bit"] = 7
        elif bit_decr:
            c["bit"] = (c["bit"] - 1) & 7
        if rbyte_clr:
            c["rbyte"] = 0
        elif shift:
            c["rbyte"] = ((c["rbyte"] << 1) | sda) & 0xFF
        if byte_clr:
            c["byte"] = (256 if fb == 0 else fb) if f_readb else 0
        elif byte_decr:
            c["byte"] = (c["byte"] - 1) & 0x1FF
        c["scl_q"], c["sda_q"] = scl, sda
        if started and (not host_en or arb_lost):
            c["started"] = 0
        elif o["log_start"]:
            c["started"] = 1
        elif o["log_stop"]:
            c["started"] = 0
        if pend and not host_en:
            c["pend"] = 0
        elif req_restart:
            c["pend"] = 1
        elif o["log_start"]:
            c["pend"] = 0
        c["auto_stop"] = auto_stop
        c["st"], c["tc"] = nst, tc
        return arb_lost, (o["stretch_en"] and x["to_en"] and self.c_stretch_prev > x["stretch_to"]), c["nake"]

    # ------------------------------------------------------------------ target (i2c_target_fsm.sv)
    def _target(self, x):
        t = self.t
        st, tc, scl, sda, scl_q = t["st"], t["tc"], x["scl"], x["sda"], t["scl_q"]
        bit_ack = t["bit"] == 8
        ib = t["ibyte"]
        m0 = ((ib >> 1) & x["mask0"]) == x["addr0"] and x["mask0"] != 0
        m1 = ((ib >> 1) & x["mask1"]) == x["addr1"] and x["mask1"] != 0
        match = m0 or m1
        rem = ACQ_DEPTH - x["acq_depth"]
        plenty, full_or_last = rem > 2, rem <= 1
        can_auto_ack = not x["ack_ctrl"] or t["aack"] > 0
        stretch_rx = not plenty or not can_auto_ack
        stretch_addr = not plenty
        nack_to = x["nack_to_en"] and t["sact"] >= x["nack_to"]
        stretch_tx = not x["tx_rvalid"] or x["tx_stretch_evt"] or x["acq_depth"] > 1
        txbit = (x["tx_rdata"] >> (7 - (t["bit"] & 7))) & 1
        o = dict(idle=1, sda=1, scl=1, tx=0, tx_pop=0, acq_w=0, acq_d=0, done=0, rw=t["rw"], expect_stop=0,
                 restart=t["restart"], xact=t["xact"], xfer=t["xfer"], aack=t["aack"], ack_str=0, nack=t["nack"],
                 act_str=0, ev_arb=0, ev_bto=0, ev_rdcmd=0)
        if st == T_IDLE:
            o.update(restart=0, xact=0, xfer=0, nack=0)
        elif st == T_ACQSTART:
            o.update(idle=0, xfer=0, aack=0)
        elif st == T_ADDRREAD:
            o.update(idle=0, rw=ib & 1)
            if bit_ack and match:
                o.update(xact=1, xfer=1)
        elif st in (T_ADDRACKWAIT, T_ACQACKWAIT):
            o["idle"] = 0
            if scl:
                o["nack"] = 1
        elif st in (T_ADDRACKSETUP, T_ADDRACKPULSE, T_ACQACKSETUP, T_ACQACKPULSE):
            o.update(idle=0, sda=0, tx=1)
        elif st == T_ADDRACKHOLD:
            o.update(idle=0, sda=0, tx=1)
            if tc == 1:
                if t["nack"]:
                    pass
                elif not stretch_addr:
                    o["acq_w"], o["ev_rdcmd"] = 1, t["rw"]
                o["acq_d"] = ((ACQ_RESTART if t["restart"] else ACQ_START) << 8) | ib
        elif st in (T_TXWAIT, T_TXACK, T_ACQBYTE):
            o["idle"] = 0
        elif st == T_TXSETUP:
            o.update(idle=0, sda=txbit, tx=1)
        elif st in (T_TXPULSE, T_TXHOLD):
            o.update(idle=0, sda=t["sda_q"], tx=1)
        elif st == T_TXACKPULSE:
            o["idle"] = 0
            if not scl:
                o["tx_pop"] = 1
        elif st == T_WAITSTOP:
            o.update(idle=0, expect_stop=1, sda=1)
        elif st == T_ACQACKHOLD:
            o.update(idle=0, sda=0, tx=1)
            if tc == 1:
                o["aack"] = (t["aack"] - 1) & 0x1FF
                o["acq_w"], o["acq_d"] = int(not stretch_rx), (ACQ_DATA << 8) | ib
        elif st in (T_STRADDRACK, T_STRADDR):
            o.update(idle=0, scl=0, act_str=stretch_addr)
            if nack_to:
                o["nack"] = 1
                o["acq_w"], o["acq_d"] = int(not full_or_last), (ACQ_NACK_START << 8) | ib
            elif st == T_STRADDR and not stretch_addr:
                o["acq_w"] = 1
                o["acq_d"] = ((ACQ_RESTART if t["restart"] else ACQ_START) << 8) | ib
        elif st == T_STRADDRACKSETUP:
            o.update(idle=0, sda=0, scl=0, tx=1)
        elif st == T_STRTX:
            o.update(idle=0, scl=0, act_str=stretch_tx)
            if nack_to:
                o["nack"] = 1
        elif st == T_STRTXSETUP:
            o.update(idle=0, scl=0, sda=txbit, tx=1)
        elif st == T_STRACQFULL:
            o.update(idle=0, scl=0, ack_str=int(not can_auto_ack), act_str=stretch_rx)
            if nack_to or (x["sw_nack"] and not can_auto_ack):
                o["nack"] = 1
                o["acq_w"], o["acq_d"] = int(not full_or_last), (ACQ_NACK << 8) | ib
        elif st == T_STRACQSETUP:
            o.update(idle=0, scl=0, sda=0, tx=1)
        o.update(bit_ack=bit_ack, match=match, stretch_rx=stretch_rx, stretch_addr=stretch_addr, nack_to=nack_to,
                 stretch_tx=stretch_tx, can_auto_ack=can_auto_ack)
        return o

    def _target_next(self, x, o, arb_lost):
        t = self.t
        st, tc, scl, sda, scl_q = t["st"], t["tc"], x["scl"], x["sda"], t["scl_q"]
        en, start, stop, bto = x["tgt_en"], x["start"], x["stop"], x["bus_timeout"]
        # overrides at the end of state_outputs
        if en and (stop or bto):
            o["done"] = t["xfer"]
            o["ev_bto"] = int(bto and t["rw"])
            o["acq_w"] = t["xact"]
            o["acq_d"] = ((ACQ_NACK_STOP if (t["nack"] or bto) else ACQ_STOP) << 8) | t["ibyte"]
        elif en and start:
            o["restart"] = int(not o["idle"])
            o["done"] = t["xfer"]
        elif arb_lost:
            o["nack"] = 1
            o["done"] = t["xfer"]
            o["ev_arb"] = t["rw"]
        o["unexp_stop"] = int(en and t["xfer"] and t["rw"] and stop and not o["expect_stop"])
        o["tgt_nack"] = int(not t["nack"] and o["nack"])
        # state_functions
        nst, load, sel, ib_clr, ev_tx_str = st, 0, None, 0, 0
        bit_ack = o["bit_ack"]
        if st == T_ACQSTART:
            if not scl:
                nst, ib_clr = T_ADDRREAD, 1
        elif st == T_ADDRREAD:
            if bit_ack:
                if o["match"]:
                    nst, load, sel = T_ADDRACKWAIT, 1, "Hold"
                else:
                    nst = T_WAITSTOP
        elif st == T_ADDRACKWAIT:
            if scl:
                nst = T_WAITSTOP
            elif tc == 1:
                if not x["nack_addr_after_to"]:
                    nst = T_ADDRACKSETUP
                elif t["nack"]:
                    nst = T_WAITSTOP
                elif o["stretch_addr"]:
                    nst = T_STRADDRACK
                else:
                    nst = T_ADDRACKSETUP
        elif st == T_ADDRACKSETUP:
            if scl:
                nst = T_ADDRACKPULSE
        elif st == T_ADDRACKPULSE:
            if not scl:
                nst, load, sel = T_ADDRACKHOLD, 1, "Hold"
        elif st == T_ADDRACKHOLD:
            if tc == 1:
                if t["nack"]:
                    nst = T_WAITSTOP
                elif o["stretch_addr"]:
                    nst = T_STRADDR
                elif t["rw"]:
                    nst = T_TXWAIT
                else:
                    nst = T_ACQBYTE
        elif st == T_TXWAIT:
            nst = T_STRTX if o["stretch_tx"] else T_TXSETUP
        elif st == T_TXSETUP:
            if scl:
                nst = T_TXPULSE
        elif st == T_TXPULSE:
            if not scl:
                nst, load, sel = T_TXHOLD, 1, "Hold"
        elif st == T_TXHOLD:
            if tc == 1:
                if bit_ack:
                    nst = T_TXACK
                else:
                    nst, load, sel = T_TXSETUP, 1, "Hold"
        elif st == T_TXACK:
            if scl:
                nst = T_TXACKPULSE
        elif st == T_TXACKPULSE:
            if not scl:
                nst = T_TXWAIT if t["hack"] else T_WAITSTOP
        elif st == T_ACQBYTE:
            if bit_ack:
                nst, load, sel = T_ACQACKWAIT, 1, "Hold"
        elif st == T_ACQACKWAIT:
            if scl:
                nst = T_WAITSTOP
            elif tc == 1:
                if t["nack"]:
                    nst = T_WAITSTOP
                elif o["stretch_rx"]:
                    nst = T_STRACQFULL
                else:
                    nst = T_ACQACKSETUP
        elif st == T_ACQACKSETUP:
            if scl:
                nst = T_ACQACKPULSE
        elif st == T_ACQACKPULSE:
            if not scl:
                nst, load, sel = T_ACQACKHOLD, 1, "Hold"
        elif st == T_ACQACKHOLD:
            if tc == 1:
                nst = T_ACQBYTE
        elif st == T_STRADDRACK:
            if o["nack_to"]:
                nst = T_WAITSTOP
            elif not o["stretch_addr"]:
                nst, load, sel = T_STRADDRACKSETUP, 1, "Setup"
        elif st == T_STRADDRACKSETUP:
            if tc == 1:
                nst = T_ADDRACKSETUP
        elif st == T_STRADDR:
            if o["nack_to"]:
                nst = T_WAITSTOP
            elif not o["stretch_addr"]:
                nst = T_STRTX if t["rw"] else T_ACQBYTE
        elif st == T_STRTX:
            ev_tx_str = 1
            if o["nack_to"]:
                nst = T_WAITSTOP
            elif not o["stretch_tx"]:
                nst, load, sel, ev_tx_str = T_STRTXSETUP, 1, "Setup", 0
        elif st == T_STRTXSETUP:
            if tc == 1:
                nst = T_TXSETUP
        elif st == T_STRACQFULL:
            if o["nack_to"] or (x["sw_nack"] and not o["can_auto_ack"]):
                nst = T_WAITSTOP
            elif not o["stretch_rx"]:
                nst, load, sel = T_STRACQSETUP, 1, "Setup"
        elif st == T_STRACQSETUP:
            if tc == 1:
                nst = T_ACQACKSETUP
        if not o["idle"] and not en:
            nst = T_IDLE
        elif en and start:
            nst = T_ACQSTART
        elif stop or bto:
            nst = T_IDLE
        elif arb_lost:
            nst = T_WAITSTOP
        o["ev_tx_stretch"] = ev_tx_str
        # sequential
        if load:
            tc = {"Setup": x["t_r"] + x["tsu_dat"], "Hold": x["thd_dat"]}[sel] & M16
        elif en:
            tc = (tc - 1) & M16
        if o["act_str"]:
            t["sact"] = (t["sact"] + 1) & M31
        elif start and o["idle"]:
            t["sact"] = 0
        if x["aack_load"] and o["ack_str"]:
            t["aack"] = x["aack_val"]
        else:
            t["aack"] = o["aack"]
        t["nack"] = o["nack"]
        t["restart"], t["xact"], t["xfer"] = o["restart"], o["xact"], o["xfer"]
        if start:
            t["bit"] = 0
        elif scl_q and not scl:
            t["bit"] = 0 if (ib_clr or bit_ack) else (t["bit"] + 1) & 15
        if bit_ack and o["match"]:
            t["rw"] = o["rw"]
        if ib_clr:
            t["ibyte"] = 0
        elif not scl_q and scl and not bit_ack:
            t["ibyte"] = ((t["ibyte"] << 1) | sda) & 0xFF
        if not scl_q and scl and bit_ack:
            t["hack"] = 1 - sda
        t["scl_q"] = scl
        t["sda_q"] = o["sda"]
        t["st"], t["tc"] = nst, tc

    # ------------------------------------------------------------------ bus monitor (i2c_bus_monitor.sv)
    def _monitor(self, x):
        b = self.b
        scl, sda = x["scl"], x["sda"]
        me = x["host_en"] or x["tgt_en"] or x["multi"]
        start_trig = me and b["scl_q"] and scl and b["sda_q"] and not sda
        stop_trig = me and b["scl_q"] and scl and not b["sda_q"] and sda
        start = me and b["start_p"] and b["cnt"] >= x["thd_dat"]
        stop = me and b["stop_p"] and b["cnt"] >= x["thd_dat"]
        idling = scl and sda == b["sda_q"]
        inact_en = x["inact_to"] > 0
        st, load, selv, dec, inact_det, det_d = b["st"], 0, x["t_buf"], 0, 0, b["det_q"]
        nst = st
        if st == B_FREE:
            det_d = 0
            if not scl or not sda:
                nst, load, selv = B_LOW, 1, x["act_to"]
        elif st == B_LOW:
            dec = not scl
            if stop:
                nst, load, selv = B_STOP, 1, x["t_buf"]
            elif idling and inact_en:
                nst, load, selv = B_HIGH, 1, x["inact_to"]
            elif scl:
                load, selv = 1, x["act_to"]
                if b["det_q"]:
                    nst = B_FREE
            elif b["rel"] == 1:
                det_d = x["act_to_en"]
        elif st == B_HIGH:
            dec = 1
            if stop:
                nst, load, selv = B_STOP, 1, x["t_buf"]
            elif not idling:
                nst, load, selv = B_LOW, 1, x["act_to"]
            elif b["rel"] == 1:
                inact_det = inact_en
                if sda:
                    nst = B_FREE
        elif st == B_STOP:
            dec = 1
            if not scl or not sda:
                nst = B_LOW
            elif b["rel"] == 1:
                nst = B_FREE
        r = dict(start=int(bool(start)), stop=int(bool(stop)),
                 bus_free=int(st == B_FREE) if x["multi"] else int(st != B_STOP),
                 act_timeout=int(bool(det_d and not b["det_q"])), inact_det=inact_det)

        def commit():
            if start_trig or stop_trig:
                b["cnt"] = 1
            elif b["start_p"] or b["stop_p"]:
                b["cnt"] = (b["cnt"] + 1) & 0x3FFF
            if start_trig:
                b["start_p"] = 1
            elif not me or not scl or start or stop_trig:
                b["start_p"] = 0
            if stop_trig:
                b["stop_p"] = 1
            elif not me or not scl or stop or start_trig:
                b["stop_p"] = 0
            if me and not b["me_q"]:
                if x["multi"]:
                    b["rel"] = x["inact_to"] & M30
            elif load:
                b["rel"] = selv & M30
            elif dec and b["rel"] != 0:
                b["rel"] -= 1
            if not me:
                b["st"] = B_FREE
            elif not b["me_q"]:
                b["st"] = B_HIGH if x["multi"] else B_FREE
            else:
                b["st"] = nst
            b["det_q"] = det_d
            b["me_q"] = int(bool(me))
            b["scl_q"], b["sda_q"] = scl, sda
        return r, commit

    # ------------------------------------------------------------------ one clock
    def step(self, i):
        r = self.r
        ur = self.under_rst
        ctrl = r["CTRL"]
        host_en, tgt_en, multi = ctrl & 1, (ctrl >> 1) & 1, (ctrl >> 5) & 1
        t0, t1, t2, t3, t4 = r["TIMING0"], r["TIMING1"], r["TIMING2"], r["TIMING3"], r["TIMING4"]
        tm = dict(thigh=t0 & 0x1FFF, tlow=(t0 >> 16) & 0x1FFF, t_r=t1 & 0x3FF, t_f=(t1 >> 16) & 0x1FF,
                  tsu_sta=t2 & 0x1FFF, thd_sta=(t2 >> 16) & 0x1FFF, tsu_dat=t3 & 0x1FF, thd_dat=(t3 >> 16) & 0x1FFF,
                  tsu_sto=t4 & 0x1FFF, t_buf=(t4 >> 16) & 0x1FFF)
        tmo = r["TIMEOUT_CTRL"]
        to_val, to_mode, to_en = tmo & M30, (tmo >> 30) & 1, tmo >> 31
        ovrd = r["OVRD"]
        scl_o = (ovrd >> 1) & 1 if ovrd & 1 else self.scl_out
        sda_o = (ovrd >> 2) & 1 if ovrd & 1 else self.sda_out
        scl_sync, sda_sync = self.scl_s2, self.sda_s2

        out = self.bus.outputs(i)
        out.update(scl_en=1 - scl_o, sda_en=1 - sda_o, irq=self.irq, err=0)

        # ---- the request accepted this cycle (decoded before the core: external registers act in this cycle)
        bus = self.bus
        a_ack = i["psel"] and not bus.busy and not bus.done and not bus.outst
        req = None
        if a_ack and not (i["paddr"] & 3):
            req = (i["pwrite"], REGS.get(i["paddr"]), i["pwdata"])
        wr = {req[1]: req[2]} if req and req[0] else {}
        rd = req[1] if req and not req[0] else None
        aack_load = "TARGET_ACK_CTRL" in wr
        aack_val = wr.get("TARGET_ACK_CTRL", 0) & 0x1FF
        sw_nack = (wr.get("TARGET_ACK_CTRL", 0) >> 31) & 1

        # ---- FIFO fronts (writes from registered sources or this cycle's FSM outputs)
        fifo_clr = self.fifo_ctrl_q if self.fifo_ctrl_qe else 0
        fmt_w = self.fdata_qe
        fmt_wready, fmt_rvalid, fmt_rdata, fmt_depth = self.fmt.front(fmt_w, self.fdata_q, ur)
        tx_w = self.txdata_qe
        tx_wready, tx_rvalid, tx_rdata, tx_depth = self.tx.front(tx_w, self.txdata_q, ur)
        acq_depth = len(self.acq.inp.q) + len(self.acq.sram) + len(self.acq.oup.q) + self.acq.read_prev
        rx_depth_q = len(self.rx.inp.q) + len(self.rx.sram) + len(self.rx.oup.q) + self.rx.read_prev

        # ---- bus monitor (needs the target's idle flag: computed with the target below)
        tid = r["TARGET_ID"]
        xt = dict(scl=scl_sync, sda=sda_sync, tgt_en=tgt_en, start=0, stop=0, bus_timeout=0, tx_rvalid=tx_rvalid,
                  tx_rdata=tx_rdata & 0xFF, acq_depth=acq_depth, t_r=tm["t_r"], tsu_dat=tm["tsu_dat"],
                  thd_dat=tm["thd_dat"], nack_to=r["TARGET_TIMEOUT_CTRL"] & M31, nack_to_en=r["TARGET_TIMEOUT_CTRL"] >> 31,
                  nack_addr_after_to=(ctrl >> 3) & 1, tx_stretch_evt=int(self.tgt_events & 7 != 0),
                  ack_ctrl=(ctrl >> 4) & 1, aack_load=aack_load, aack_val=aack_val, sw_nack=sw_nack,
                  addr0=tid & 0x7F, mask0=(tid >> 7) & 0x7F, addr1=(tid >> 14) & 0x7F, mask1=(tid >> 21) & 0x7F)
        mon, mon_commit = self._monitor(dict(scl=scl_sync, sda=sda_sync, host_en=host_en, tgt_en=tgt_en, multi=multi,
                                             thd_dat=tm["thd_dat"], t_buf=tm["t_buf"], act_to=to_val,
                                             act_to_en=int(to_en and to_mode == 1), inact_to=r["HOST_TIMEOUT_CTRL"]))
        xt.update(start=mon["start"], stop=mon["stop"], bus_timeout=mon["act_timeout"])
        to = self._target(xt)
        halt = int(self.ctrl_events & 0xF != 0)
        xc = dict(scl=scl_sync, sda=sda_sync, fmt_rvalid=fmt_rvalid, fmt_rdata=fmt_rdata, fmt_depth=fmt_depth,
                  host_en=host_en, halt=halt, unexp_nak=self.ctrl_events & 1, nak_timeout=(self.ctrl_events >> 1) & 1,
                  bus_free=mon["bus_free"], tm=tm, hnh_en=r["HOST_NACK_HANDLER_TIMEOUT"] >> 31,
                  hnh_to=r["HOST_NACK_HANDLER_TIMEOUT"] & M31, to_en=int(to_en and to_mode == 0), stretch_to=to_val)
        co = self._controller(xc)

        # ---- SDA interference (i2c_core.sv)
        scl_fsm, sda_fsm = co["scl"] & to["scl"], co["sda"] & to["sda"]
        sda_rel_low = self.evt_cnt == 0 and scl_sync and self.sda_fsm_q != sda_sync
        c_sda_int = int(bool(co["tx"] and sda_rel_low))
        t_arb_lost = int(bool(to["tx"] and sda_rel_low))

        # ---- receive and acquisition FIFO fronts
        rx_wready, rx_rvalid, rx_rdata, rx_depth = self.rx.front(co["rx_w"], co["rx_d"], ur)

        # target outputs after the stop/start/arbitration overrides (they decide the ACQ write)
        self.c_stretch_prev = self.c["stretch"]
        tgt_state_before = dict(self.t)
        self._target_next(xt, to, t_arb_lost)
        acq_wready, acq_rvalid, acq_rdata, _ = self.acq.front(to["acq_w"], to["acq_d"], ur)

        status = (int(not fmt_wready) | int(not rx_wready) << 1 | int(not fmt_rvalid) << 2 | co["idle"] << 3
                  | to["idle"] << 4 | int(not rx_rvalid) << 5 | int(not tx_wready) << 6
                  | int(not (ACQ_DEPTH - acq_depth > 2)) << 7 | int(not tx_rvalid) << 8 | int(not acq_rvalid) << 9
                  | to["ack_str"] << 10)

        # ---- the register access (reads see this cycle's state)
        def read(name):
            if name in RW:
                return r[name]
            return {"INTR_STATE": self.intr_state, "INTR_TEST": 0, "ALERT_TEST": self.alert_regwen << 31,
                    "STATUS": status, "RDATA": rx_rdata & 0xFF, "FDATA": 0, "FIFO_CTRL": 0,
                    "HOST_FIFO_STATUS": fmt_depth | rx_depth << 16, "TARGET_FIFO_STATUS": tx_depth | acq_depth << 16,
                    "VAL": self.scl_rx_val | self.sda_rx_val << 16, "ACQDATA": acq_rdata & 0x7FF, "TXDATA": 0,
                    "TARGET_NACK_COUNT": self.nack_count, "TARGET_ACK_CTRL": tgt_state_before["aack"],
                    "ACQ_FIFO_NEXT_DATA": tgt_state_before["ibyte"], "CONTROLLER_EVENTS": self.ctrl_events,
                    "TARGET_EVENTS": self.tgt_events}[name]

        def access(write, addr, wdata):
            return (0, 0) if write else (read(REGS[addr]), 0)

        self.bus.step(i, access)

        # ---- controller next state
        arb_lost, ev_stretch_to, nak_to_evt = self._controller_next(xc, co, c_sda_int)
        mon_commit()

        # ---- FIFO back halves: pops, the RAM arbiter, commits
        rx_rready = int(rd == "RDATA")
        acq_rready = int(rd == "ACQDATA")
        fmt_rready = co["pop"]
        tx_rready = to["tx_pop"]
        reqs = [self.fmt.request(fmt_rready), self.rx.request(rx_rready), self.tx.request(tx_rready),
                self.acq.request(acq_rready)]
        gnt = self.arb.grant(reqs)
        self.fmt.commit(gnt[0], fifo_clr >> 1 & 1)
        self.rx.commit(gnt[1], fifo_clr & 1)
        self.tx.commit(gnt[2], fifo_clr >> 8 & 1)
        self.acq.commit(gnt[3], fifo_clr >> 7 & 1)

        # ---- events and interrupts
        hfc, tfc = r["HOST_FIFO_CONFIG"], r["TARGET_FIFO_CONFIG"]
        ev = [0] * 15
        ev[0] = int(fmt_depth < (hfc >> 16) & 0xFFF)
        ev[1] = int(rx_depth > hfc & 0xFFF)
        ev[2] = int(acq_depth > (tfc >> 16) & 0xFFF)
        ev[3] = int(bool(co["rx_w"] and not rx_wready))
        ev[4] = halt
        ev[5] = co["scl_int"]
        ev[6] = c_sda_int
        ev[7] = int(bool(ev_stretch_to))
        ev[8] = co["unstable"]
        ev[9] = int(bool(co["done"] or to["done"]))
        ev[10] = to["ev_tx_stretch"]
        ev[11] = int(tx_depth < tfc & 0xFFF)
        ev[12] = int(bool(not (ACQ_DEPTH - acq_depth > 2) or to["ack_str"]))
        ev[13] = to["unexp_stop"]
        ev[14] = int(bool(not to["idle"] and mon["inact_det"]))
        itest = wr.get("INTR_TEST")
        en = r["INTR_ENABLE"]
        status_vec = 0
        nstate = self.intr_state
        ntest = self.test_q
        for k in range(15):
            if k in STATUS_INTR:
                s = ev[k] | ((self.test_q >> k) & 1)
                status_vec |= s << k
                nstate = (nstate & ~(1 << k)) | (s << k)
                if itest is not None:
                    ntest = (ntest & ~(1 << k)) | (itest & (1 << k))
            else:
                status_vec |= self.intr_state & (1 << k)
                newev = ev[k] | ((itest >> k) & 1 if itest is not None else 0)
                if newev:
                    nstate |= 1 << k
        if "INTR_STATE" in wr:
            w1c = wr["INTR_STATE"] & 0x7FFF & ~sum(1 << k for k in STATUS_INTR)
            nstate &= ~w1c
        self.irq = status_vec & en
        self.intr_state, self.test_q = nstate, ntest

        # CONTROLLER_EVENTS / TARGET_EVENTS (W1C, set by hardware), TARGET_NACK_COUNT (read clears)
        cset = int(bool(co["nak"])) | int(bool(nak_to_evt)) << 1 | int(bool(mon["act_timeout"] and not co["idle"])) << 2 \
            | int(bool(arb_lost)) << 3
        nce = self.ctrl_events | cset
        if "CONTROLLER_EVENTS" in wr:
            nce &= ~(wr["CONTROLLER_EVENTS"] & 0xF)
        self.ctrl_events = nce
        tset = int(bool(to["ev_rdcmd"] and (ctrl >> 6) & 1)) | to["ev_bto"] << 1 | int(bool(to["ev_arb"])) << 2
        nte = self.tgt_events | tset
        if "TARGET_EVENTS" in wr:
            nte &= ~(wr["TARGET_EVENTS"] & 7)
        self.tgt_events = nte
        nc = self.nack_count
        if to["tgt_nack"] and nc < 0xFF:
            nc += 1
        if rd == "TARGET_NACK_COUNT":                      # read-to-clear wins over the increment (prim_subreg RC)
            nc = 0
        self.nack_count = nc

        # ---- core registers
        self.scl_rx_val = ((self.scl_rx_val << 1) | scl_sync) & M16
        self.sda_rx_val = ((self.sda_rx_val << 1) | sda_sync) & M16
        if scl_fsm != self.scl_fsm_q or sda_fsm != self.sda_fsm_q:
            self.evt_cnt = (tm["t_r"] + 2) & 0x7FF
        elif self.evt_cnt:
            self.evt_cnt -= 1
        self.scl_fsm_q, self.sda_fsm_q = scl_fsm, sda_fsm
        self.scl_out, self.sda_out = scl_fsm, sda_fsm
        line_scl, line_sda = i["scl_i"] & scl_o, i["sda_i"] & sda_o
        self.scl_s2, self.scl_s1 = self.scl_s1, line_scl
        self.sda_s2, self.sda_s1 = self.sda_s1, line_sda

        # ---- register writes (end of the setup cycle) and the flopped `qe`s
        for name, v in wr.items():
            if name in RW:
                r[name] = v & RW[name]
        if "ALERT_TEST" in wr and not (wr["ALERT_TEST"] >> 31) & 1:
            self.alert_regwen = 0
        self.fdata_qe = int("FDATA" in wr)
        if "FDATA" in wr:
            self.fdata_q = wr["FDATA"] & 0x1FFF
        self.fifo_ctrl_qe = int("FIFO_CTRL" in wr)
        if "FIFO_CTRL" in wr:
            self.fifo_ctrl_q = wr["FIFO_CTRL"] & 0x183
        self.txdata_qe = int("TXDATA" in wr)
        if "TXDATA" in wr:
            self.txdata_q = wr["TXDATA"] & 0xFF
        self.under_rst = 0
        return out
