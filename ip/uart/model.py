# Copyright 2027 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""Cycle model of io_uart: OpenTitan's UART (commit 96f90ea5) behind our APB to TileLink-UL bridge (apb2tlul).

step(i) returns this cycle's outputs (the runner's convention: registered state, plus the combinational paths from this
cycle's inputs: `pready`, `prdata`, `pslverr`), then advances every register by one clock edge.

Public sources (OpenTitan at commit 96f90ea5ed3ecead5a32ecdb1dfc6349aa340586, Apache-2.0):
  [TOO] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/uart/doc/theory_of_operation.md
        frame (start, 8 data bits LSB first, optional parity, stop), the NCO (f_baud = f_clk / 16 * NCO / 2^16, a 16-bit
        accumulator whose carry is the x16 tick), the receiver's 16x oversampling with the sample in the bit's middle, the
        stop-bit and parity checks (a bad frame is not pushed), break detection, the receive time-out, tx_empty, tx_done.
  [REG] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/uart/doc/registers.md
        the register map (offsets 0x00-0x30), field positions, access types (INTR_STATE: tx_watermark, rx_watermark and
        tx_empty status-type read-only, the others write-1-to-clear), reset values, FIFO_CTRL.RXILVL / TXILVL thresholds.
  [IF]  https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/uart/doc/interfaces.md
        the nine interrupts and their order, cio_tx_en_o tied high.
  [INTR] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/doc/contributing/hw/comportability/README.md
        event-type interrupts latch in INTR_STATE until cleared; status-type interrupts follow their condition; the
        interrupt line is INTR_STATE AND INTR_ENABLE (registered); INTR_TEST.
  [TLUL] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/tlul/README.md
        TileLink-UL as OpenTitan uses it: one request on channel A, one response on channel D, d_error for an error.
  [APB] AMBA APB protocol specification (Arm IHI 0024, https://developer.arm.com/documentation/ihi0024/latest/): setup
        phase, access phase, PREADY, PSLVERR.

Points settled from the RTL in this repository (the documents do not fix them to the cycle):
  - bridge (bridge/apb2tlul.sv, ours): the request leaves in the APB setup cycle; the register adapter
    (tlul_adapter_reg, AccessLatency 0) answers in the next cycle; the bridge holds the answer one cycle and raises
    `pready` in the third cycle; `prdata` is 0 outside `pready`.
  - the register adapter answers a write and a refused access with read data 0xFFFFFFFF (tlul_adapter_reg.sv), and a
    misaligned address is refused (tlul_err.sv); an access to no register is refused (uart_reg_top.sv, addrmiss).
  - registers are read in the setup cycle (state before that cycle's edge); a write takes effect at that edge; WDATA and
    FIFO_CTRL reach the core one cycle later (uart_reg_top.sv: their `qe` passes a flop), so a written byte enters the
    transmit FIFO at the end of the cycle after the setup cycle, and a FIFO reset happens there too.
  - reading RDATA pops the receive FIFO at the end of the setup cycle (prim_subreg_ext `re`).
  - both FIFOs refuse writes and reads in the first cycle after reset (prim_fifo_sync `under_rst`).
  - the receive input passes a 2-flop synchronizer (prim_flop_2sync, reset 1), then (CTRL.NF) a 3-sample majority.
  - the transmitter (uart_tx.sv): its own /16 divider of the x16 tick, a registered one-cycle baud tick, an 11-bit shift
    register loaded when idle and the FIFO has a byte; `tx` is that register's output registered once more in uart_core
    (tx_out_q: 1 in system loopback, OVRD.TXVAL with OVRD.TXEN).
  - the receiver (uart_rx.sv): a falling edge while idle loads its divider with 8 (half a bit) and the bit counter with
    10 (11 with parity); a high start bit at the first sample returns to idle; `rx_valid` is registered one cycle after
    the last sample.
  - interrupt lines are registered (prim_intr_hw, FlopOutput 1); a status-type INTR_STATE bit is the condition
    registered once (reset values: tx_watermark 1, tx_empty 1, rx_watermark 0).
  - break (uart_core.sv): counted as consecutive all-zero frames with a low stop bit (2/4/8/16 by CTRL.RXBLVL), which
    is how "low for longer than 2/4/8/16 character times" [TOO] is measured; after a break, the next break is armed again
    by one cycle of a high (synchronized) line, where [TOO] says "high for at least half a bit-time".
  - `err` (ours, rtl/io_uart.sv): the alert pair; without a fault and without ALERT_TEST it stays low; it is modelled as 0
    (ALERT_TEST and integrity faults are not modelled: no scenario writes ALERT_TEST, and the fault campaign compares
    the netlist with this model only on the functional outputs).
"""

ONES = 0xFFFFFFFF
TX_DEPTH, RX_DEPTH = 32, 64          # uart_reg_pkg.sv TxFifoDepth / RxFifoDepth; [REG] FIFO_STATUS (TXLVL up to 32, RXLVL up to 64)
# INTR_STATE / INTR_ENABLE / INTR_TEST bit positions and the irq output order ([REG], [IF])
TX_WM, RX_WM, TX_DONE, RX_OVF, RX_FRM, RX_BRK, RX_TO, RX_PAR, TX_EMPTY = range(9)
STATUS_INTR = (TX_WM, RX_WM, TX_EMPTY)                         # status-type interrupts ([REG]: read-only in INTR_STATE)
REGS = {0x00: "INTR_STATE", 0x04: "INTR_ENABLE", 0x08: "INTR_TEST", 0x0C: "ALERT_TEST", 0x10: "CTRL", 0x14: "STATUS",
        0x18: "RDATA", 0x1C: "WDATA", 0x20: "FIFO_CTRL", 0x24: "FIFO_STATUS", 0x28: "OVRD", 0x2C: "VAL",
        0x30: "TIMEOUT_CTRL"}                                  # [REG] offsets


class ApbTlulBridge:
    """Our APB to TL-UL bridge (bridge/apb2tlul.sv) and OpenTitan's register adapter (tlul_adapter_reg, AccessLatency 0).
    The device is reached through `access(write, addr, wdata)`, called in the cycle the request is accepted (the APB setup
    cycle); it returns (rdata, error) seen against the device's current state and queues its own side effects.
    `write_rdata`: the data a write's response carries (the adapter's 0xFFFFFFFF; 0 when the IP's register file sits
    behind a TL-UL socket, whose response FIFO zeroes the data of a write acknowledgement: tlul_fifo_sync.sv)."""

    def __init__(self, write_rdata=ONES):
        self.write_rdata = write_rdata
        self.busy = self.done = self.err_q = 0          # bridge
        self.rdata_q = 0
        self.outst = 0                                  # adapter: a response is pending on channel D
        self.a_rdata, self.a_err = 0, 0

    def outputs(self, i):
        pready = i["psel"] & i["penable"] & self.done
        return {"pready": pready, "prdata": self.rdata_q if pready else 0, "pslverr": pready & self.err_q}

    def step(self, i, access):
        """Returns nothing; calls `access` when a request is accepted this cycle and advances the bridge and adapter."""
        pready = i["psel"] & i["penable"] & self.done
        a_valid = i["psel"] and not self.busy and not self.done
        a_ack = a_valid and not self.outst             # a_ready = ~outstanding (the register file is never busy)
        if a_ack:
            write, addr = i["pwrite"], i["paddr"]
            if addr & 3:                                # tlul_err: a 4-byte access must be aligned; nothing reaches the device
                rd, e = ONES, 1
            else:
                rd, e = access(write, addr, i["pwdata"])
            rdata, err = (self.write_rdata if write else (ONES if e else rd)), int(bool(e))
        # bridge registers (apb2tlul.sv) see the adapter's current response
        d_valid = self.outst
        if a_valid and not self.outst:
            nbusy = 1
        else:
            nbusy = self.busy
        ndone = self.done
        if self.busy and d_valid:
            nbusy, ndone, self.rdata_q, self.err_q = 0, 1, self.a_rdata, self.a_err
        if pready:
            ndone = 0
        self.busy, self.done = nbusy, ndone
        # adapter
        if a_ack:
            self.outst, self.a_rdata, self.a_err = 1, rdata, err
        elif d_valid:
            self.outst = 0


class Fifo:
    """prim_fifo_sync (Pass 0, OutputZeroIfEmpty 1): rdata is 0 when empty."""

    def __init__(self, depth):
        self.depth, self.q = depth, []

    def level(self):
        return len(self.q)

    def head(self):
        return self.q[0] if self.q else 0


class Model:
    def reset(self):
        self.bus = ApbTlulBridge()
        # registers ([REG] reset values)
        self.istate = (1 << TX_WM) | (1 << TX_EMPTY)
        self.ienable = 0
        self.ctrl = 0
        self.fifo_ctrl_ilvl = 0          # bits 7:2 of FIFO_CTRL (rxilvl 4:2, txilvl 7:5)
        self.fifo_rst_q, self.fifo_ctrl_qe = 0, 0
        self.wdata_q, self.wdata_qe = 0, 0
        self.ovrd = 0
        self.timeout_ctrl = 0
        self.test_q = 0                  # prim_intr_hw status type: INTR_TEST bits kept
        self.alert_regwen = 1            # ALERT_TEST.REGWEN (bit 31), write-0-to-clear ([REG])
        # core
        self.nco_sum = 0
        self.txf, self.rxf = Fifo(TX_DEPTH), Fifo(RX_DEPTH)
        self.under_rst = 1
        self.t_div, self.t_tick, self.t_cnt, self.t_sreg, self.t_q = 0, 0, 0, 0x7FF, 1
        self.tx_out_q = 1
        self.sync1 = self.sync2 = self.sq1 = self.sq2 = 1
        self.r_sreg, self.r_cnt, self.r_div, self.r_tick, self.r_idle, self.r_valid = 0, 0, 0, 0, 1, 0
        self.allzero, self.brk_wait = 0, 0
        self.val = 0
        self.tx_idle_q = 1
        self.to_cnt, self.rx_lvl_prev = 0, 0
        self.irq = 0

    # ---- helpers on the current state
    def _f(self, lsb, w=1):
        return (self.ctrl >> lsb) & ((1 << w) - 1)

    def step(self, i):
        tx_en, rx_en, nf, slpbk, llpbk = self._f(0), self._f(1), self._f(2), self._f(4), self._f(5)
        par_en, par_odd, rxblvl, nco = self._f(6), self._f(7), self._f(8, 2), self._f(16, 16)
        rxilvl, txilvl = (self.fifo_ctrl_ilvl >> 2) & 7, (self.fifo_ctrl_ilvl >> 5) & 7
        ovrd_en, ovrd_val = self.ovrd & 1, (self.ovrd >> 1) & 1
        to_en, to_val = (self.timeout_ctrl >> 31) & 1, self.timeout_ctrl & 0xFFFFFF

        tick16 = self.nco_sum >> 16                                    # [TOO] the accumulator's carry
        tx_idle = (self.t_cnt == 0) if tx_en else 1
        tx_rvalid = self.txf.level() > 0
        rx_rvalid = self.rxf.level() > 0
        tx_lvl, rx_lvl = self.txf.level(), self.rxf.level()
        rx_full = rx_lvl == RX_DEPTH or self.under_rst
        tx_full = tx_lvl == TX_DEPTH or self.under_rst
        # receiver input: synchronizer, optional majority, loopbacks ([REG] CTRL.NF, SLPBK, LLPBK)
        maj = (self.sync2 & self.sq1) | (self.sync2 & self.sq2) | (self.sq1 & self.sq2)
        rx_in = self.t_q if slpbk else (1 if llpbk else (maj if nf else self.sync2))
        # receiver outputs
        rx_data = (self.r_sreg >> 1) & 0xFF if par_en else (self.r_sreg >> 2) & 0xFF
        frame_err = self.r_valid & (1 - ((self.r_sreg >> 10) & 1))
        par_err = par_en & self.r_valid & ((bin(self.r_sreg & 0x3FE).count("1") + par_odd) & 1)
        rx_wvalid = self.r_valid and not frame_err and not par_err
        # break detection (uart_core.sv)
        not_allzero = self.r_valid and (not frame_err or rx_data != 0)
        allzero_err = frame_err and rx_data == 0
        az_d = 0 if (self.brk_wait or not_allzero) else (self.allzero + 1) & 31 if allzero_err else self.allzero
        break_err = az_d >= (2, 4, 8, 16)[rxblvl]
        ev_brk = break_err and not self.brk_wait
        # interrupt events
        tx_thr = TX_DEPTH // 2 if txilvl >= 4 else 1 << txilvl          # [REG] FIFO_CTRL.TXILVL
        rx_thr = 127 if rxilvl > 6 else (RX_DEPTH - 2 if rxilvl == 6 else 1 << rxilvl)
        ev = [0] * 9
        ev[TX_WM] = int(tx_lvl < tx_thr)
        ev[RX_WM] = int(rx_lvl >= rx_thr)
        ev[TX_EMPTY] = int(tx_lvl == 0)
        ev[TX_DONE] = int(not tx_rvalid and not self.tx_idle_q and tx_idle)
        ev[RX_OVF] = int(rx_wvalid and rx_full)
        ev[RX_FRM] = int(frame_err)
        ev[RX_BRK] = int(ev_brk)
        ev[RX_TO] = int(self.to_cnt == to_val and to_en)
        ev[RX_PAR] = int(par_err)

        out = self.bus.outputs(i)
        out.update(tx=(i["rx"] if llpbk else self.tx_out_q), tx_en=1, irq=self.irq, err=0)

        # ---- register access in this cycle (read against the current state; effects at the edge)
        eff = {}
        test_vec = [0]

        def status_word():
            return (int(tx_full) | int(rx_full) << 1 | int(not tx_rvalid) << 2 | int(tx_idle and not tx_rvalid) << 3
                    | int(self.r_idle) << 4 | int(not rx_rvalid) << 5)

        def access(write, addr, wdata):
            name = REGS.get(addr)
            if name is None:
                return ONES, 1                                         # addrmiss: refused
            if not write:
                if name == "RDATA":
                    eff["_RDATA_RE"] = True
                return {"INTR_STATE": self.istate, "INTR_ENABLE": self.ienable, "INTR_TEST": 0, "ALERT_TEST": self.alert_regwen << 31,
                        "CTRL": self.ctrl, "STATUS": status_word(), "RDATA": self.rxf.head(), "WDATA": 0,
                        "FIFO_CTRL": self.fifo_ctrl_ilvl, "FIFO_STATUS": (tx_lvl & 0xFF) | (rx_lvl & 0xFF) << 16,
                        "OVRD": self.ovrd, "VAL": self.val, "TIMEOUT_CTRL": self.timeout_ctrl}[name], 0
            eff[name] = wdata
            if name == "INTR_TEST":
                test_vec[0] = wdata & 0x1FF
            return 0, 0

        self.bus.step(i, access)
        rdata_re = eff.pop("_RDATA_RE", False)                         # a read of RDATA pops the receive FIFO
        itest_qe = "INTR_TEST" in eff
        itest = test_vec[0]

        # ---- interrupts (prim_intr_hw) and INTR_STATE
        nstate = 0
        for b in range(9):
            q = (self.istate >> b) & 1
            if b in STATUS_INTR:
                d = ev[b] | ((self.test_q >> b) & 1)
                nstate |= d << b
            else:
                new = ev[b] | (itest_qe and (itest >> b) & 1)
                v = (new | q) if new else q
                if "INTR_STATE" in eff and (eff["INTR_STATE"] >> b) & 1:
                    v = 0
                nstate |= v << b
        nirq = 0
        for b in range(9):
            st = (ev[b] | ((self.test_q >> b) & 1)) if b in STATUS_INTR else (self.istate >> b) & 1
            nirq |= (st & (self.ienable >> b) & 1) << b
        if itest_qe:
            self.test_q = (self.test_q & ~sum(1 << b for b in STATUS_INTR)) | (itest & sum(1 << b for b in STATUS_INTR))

        # ---- transmitter (uart_tx.sv)
        wr = tx_idle and tx_rvalid and tx_en
        tx_data = self.txf.head()
        if not tx_en:
            nt_cnt, nt_sreg, nt_q = 0, 0x7FF, 1
        else:
            nt_cnt, nt_sreg, nt_q = self.t_cnt, self.t_sreg, self.t_q
            if wr:
                par = (bin(tx_data).count("1") & 1) ^ par_odd
                nt_sreg = (1 << 10) | ((par if par_en else 1) << 9) | (tx_data << 1)
                nt_cnt = 11 if par_en else 10
            elif self.t_tick and self.t_cnt:
                nt_sreg, nt_q, nt_cnt = (1 << 10) | (self.t_sreg >> 1), self.t_sreg & 1, self.t_cnt - 1
        if tick16:
            s = self.t_div + 1
            self.t_div, self.t_tick = s & 15, s >> 4
        else:
            self.t_tick = 0
        self.tx_out_q = ovrd_val if ovrd_en else (1 if slpbk else self.t_q)
        self.t_cnt, self.t_sreg, self.t_q = nt_cnt, nt_sreg, nt_q

        # ---- receiver (uart_rx.sv)
        nbits = 11 if par_en else 10
        nr_valid = int(self.r_tick and self.r_cnt == 1)
        rx_tick_baud = self.r_tick                                     # uart_rx tick_baud output (registered)
        if not rx_en:
            self.r_sreg, self.r_cnt, self.r_div, self.r_tick, self.r_idle = 0, 0, 0, 0, 1
        else:
            tick_d, div_d = 0, self.r_div
            sreg_d, cnt_d, idle_d = self.r_sreg, self.r_cnt, self.r_idle
            if tick16:
                s = self.r_div + 1
                tick_d, div_d = s >> 4, s & 15
            if self.r_idle and not rx_in:
                div_d, tick_d, cnt_d, sreg_d, idle_d = 8, 0, nbits, 0, 0
            elif not self.r_idle and self.r_tick:
                if self.r_cnt == nbits and rx_in:
                    idle_d, cnt_d = 1, 0
                else:
                    sreg_d = (rx_in << 10) | (self.r_sreg >> 1)
                    cnt_d = (self.r_cnt - 1) & 15
                    idle_d = int(self.r_cnt == 1)
            self.r_sreg, self.r_cnt, self.r_div, self.r_tick, self.r_idle = sreg_d, cnt_d, div_d, tick_d, idle_d
        self.r_valid = nr_valid

        # ---- receive time-out (uart_core.sv) uses this cycle's values
        changed = rx_lvl != self.rx_lvl_prev
        if not to_en or ev[RX_TO] or changed or rx_lvl == 0:
            nto = 0
        elif rx_tick_baud:
            nto = (self.to_cnt + 1) & 0xFFFFFF
        else:
            nto = self.to_cnt
        self.to_cnt, self.rx_lvl_prev = nto, rx_lvl

        # ---- break state
        if rx_en:
            self.allzero = az_d
        if not self.brk_wait:
            if ev_brk:
                self.brk_wait = 1
        elif rx_in:
            self.brk_wait = 0

        # ---- FIFOs (prim_fifo_sync): clear first, else pop and push
        txrst = self.fifo_ctrl_qe and (self.fifo_rst_q >> 1) & 1
        rxrst = self.fifo_ctrl_qe and self.fifo_rst_q & 1
        if txrst:
            self.txf.q = []
        else:
            if wr and not self.under_rst:
                self.txf.q.pop(0)
            if self.wdata_qe and not tx_full:
                self.txf.q.append(self.wdata_q)
        if rxrst:
            self.rxf.q = []
        else:
            if rdata_re and rx_rvalid and not self.under_rst:
                self.rxf.q.pop(0)
            if rx_wvalid and not rx_full:
                self.rxf.q.append(rx_data)
        self.under_rst = 0

        # ---- other core registers
        if tx_en or rx_en:
            self.nco_sum = (self.nco_sum & 0xFFFF) + nco
        if tick16:
            self.val = ((self.val << 1) | rx_in) & 0xFFFF
        self.tx_idle_q = tx_idle
        self.sq2, self.sq1 = self.sq1, self.sync2                     # rx_sync_q1/q2 (majority filter taps)
        self.sync2, self.sync1 = self.sync1, i["rx"]                  # prim_flop_2sync
        self.istate, self.irq = nstate, nirq

        # ---- register writes (subreg q at the edge; WDATA and FIFO_CTRL qe one cycle later)
        self.wdata_qe = int("WDATA" in eff)
        if "WDATA" in eff:
            self.wdata_q = eff["WDATA"] & 0xFF
        self.fifo_ctrl_qe = int("FIFO_CTRL" in eff)
        if "FIFO_CTRL" in eff:
            self.fifo_rst_q = eff["FIFO_CTRL"] & 3
            self.fifo_ctrl_ilvl = eff["FIFO_CTRL"] & 0xFC
        if "INTR_ENABLE" in eff:
            self.ienable = eff["INTR_ENABLE"] & 0x1FF
        if "CTRL" in eff:
            self.ctrl = eff["CTRL"] & 0xFFFF03F7
        if "ALERT_TEST" in eff:
            self.alert_regwen &= eff["ALERT_TEST"] >> 31
        if "OVRD" in eff:
            self.ovrd = eff["OVRD"] & 3
        if "TIMEOUT_CTRL" in eff:
            self.timeout_ctrl = eff["TIMEOUT_CTRL"] & 0x80FFFFFF
        return out
