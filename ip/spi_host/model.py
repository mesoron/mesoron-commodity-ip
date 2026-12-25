# Copyright 2027 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""Cycle model of io_spi: OpenTitan's SPI host (commit 96f90ea5, one chip select, no pass-through) behind our APB to
TileLink-UL bridge (apb2tlul, modelled in ../uart/model.py: ApbTlulBridge).

step(i) returns this cycle's outputs (registered state, plus `pready`/`prdata`/`pslverr` from this cycle's inputs),
then advances every register by one clock edge.

Public sources (OpenTitan at commit 96f90ea5ed3ecead5a32ecdb1dfc6349aa340586, Apache-2.0):
  [TOO] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/spi_host/doc/theory_of_operation.md
        the command queue, segments (COMMAND.LEN + 1 bytes, direction, speed, CSAAT), the timing parameters (sck period
        2 x (CLKDIV + 1) cycles, CSNLEAD / CSNTRAIL / CSNIDLE in half sck periods, FULLCYC), CPOL / CPHA, the byte
        order of TXDATA and RXDATA words (least significant byte first, STATUS.BYTEORDER = 1), the shift register (most
        significant bit first; standard mode: out on sd[0], in on sd[1]), stalls when a FIFO is empty or full, errors.
  [REG] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/hw/ip/spi_host/doc/registers.md
        offsets, fields, reset values (CONTROL.RX_WATERMARK 0x7F, ERROR_ENABLE 0x1F), access types, the RXDATA and
        TXDATA windows, the error and spi_event interrupts and EVENT_ENABLE.
  [INTR] https://github.com/lowRISC/opentitan/blob/96f90ea5ed3ecead5a32ecdb1dfc6349aa340586/doc/contributing/hw/comportability/README.md
        event-type (error) and status-type (spi_event) interrupts, INTR_STATE / INTR_ENABLE / INTR_TEST.
  Bus: as io_uart (TL-UL README at that commit; AMBA APB, Arm IHI 0024).

Points settled from the RTL in this repository (the documents describe them without the cycle):
  - a write's response carries data 0 (the TL-UL socket in front of the register file and windows, tlul_fifo_sync.sv);
  - registers read in the APB setup cycle; STATUS is a register refreshed every cycle from the core (it reads the
    core's state of the cycle before), STATUS.BYTEORDER is 0 in the first cycle after reset (spi_host_reg_top.sv);
  - COMMAND is an external register: the command enters the 4-deep queue at the end of the setup cycle, with the
    CONFIGOPTS and CSID values of that cycle (spi_host.sv); an invalid command is still queued but sets ERROR_STATUS,
    which disables the core (spi_host.sv `en = spien & ~|error_status`);
  - TXDATA (window, tlul_adapter_sram) pushes the word into the 72-word FIFO at the end of the setup cycle; a read of
    TXDATA is refused; RXDATA (window, tlul_adapter_reg) pops the receive FIFO at the end of the setup cycle; a write
    to RXDATA is refused; both answer one cycle later like a register (spi_host_window.sv);
  - the data FIFOs pass a word through when empty (prim_fifo_sync Pass 1) and refuse everything in the first cycle
    after reset; the byte select and byte merge packers (prim_packer_fifo) hold their clear for the first cycle;
  - the controller (spi_host_fsm.sv): states Idle, WaitLead, InternalClkLow/High, WaitTrail, WaitIdle, CSBSwitch,
    IdleCSBActive, advanced when the clock divider reaches 0; `sck` and `csb` registered from the next state; a byte is
    loaded into the shift register when it starts and the received byte is taken when it ends; a stall (no byte to
    send, no room for a received byte) freezes the controller;
  - `sd_en[0]` in standard mode stays on through the last bit of a write (cmd_wr_en_last_bit); `sck_en`, `csb_en` and
    `sd_en` follow CONTROL.OUTPUT_EN.
  - `err` (ours, rtl/io_spi.sv): the alert pair; 0 without a fault and without ALERT_TEST (ALERT_TEST and integrity
    faults are not modelled).
"""
import importlib.util
import os

_s = importlib.util.spec_from_file_location("io_uart_model", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uart", "model.py"))
_u = importlib.util.module_from_spec(_s)
_s.loader.exec_module(_u)
ApbTlulBridge, ONES = _u.ApbTlulBridge, _u.ONES

TX_DEPTH, RX_DEPTH, CMD_DEPTH = 72, 64, 4        # spi_host_reg_pkg.sv TxDepth, RxDepth, CmdDepth ([REG] STATUS.TXQD/RXQD/CMDQD)
REGS = {0x00: "INTR_STATE", 0x04: "INTR_ENABLE", 0x08: "INTR_TEST", 0x0C: "ALERT_TEST", 0x10: "CONTROL", 0x14: "STATUS",
        0x18: "CONFIGOPTS", 0x1C: "CSID", 0x20: "COMMAND", 0x24: "RXDATA", 0x28: "TXDATA", 0x2C: "ERROR_ENABLE",
        0x30: "ERROR_STATUS", 0x34: "EVENT_ENABLE"}                            # [REG] offsets
IDLE, WAITLEAD, CLKLOW, CLKHIGH, WAITTRAIL, WAITIDLE, CSBSWITCH, IDLECSB = range(8)
STD, DUAL, QUAD = 0, 1, 2                          # COMMAND.SPEED ([REG])
SHIFT = {STD: (1, 7), DUAL: (2, 6), QUAD: (4, 4)}  # bits a shift, first bit counter value (spi_host_fsm.sv)


class Model:
    def reset(self):
        self.bus = ApbTlulBridge(write_rdata=0)        # spi_host_reg_top: the register file and windows sit behind a TL-UL socket
        # registers ([REG] reset values)
        self.control = 0x7F                  # RX_WATERMARK 0x7F
        self.configopts = 0
        self.csid = 0
        self.err_en = 0x1F
        self.err_st = 0
        self.ev_en = 0
        self.intr_err, self.intr_en, self.test_q, self.spi_state = 0, 0, 0, 0
        self.status_q = 0
        self.alert_regwen = 1
        self.intr_o = 0
        # FIFOs and packers
        self.cmdq, self.txf, self.rxf = [], [], []
        self.under_rst = 1
        self.sel_depth, self.sel_ptr, self.sel_data, self.sel_clr = 0, 0, 0, 1     # byte select (unpack 36 -> 9)
        self.mrg_depth, self.mrg_data, self.mrg_clr, self.mrg_last = 0, 0, 1, 0   # byte merge (pack 8 -> 32)
        # shift register
        self.sr, self.sd_i_q, self.rxb, self.rxb_valid = 0, 0, 0, 0
        # controller
        self.state, self.clk_cntr, self.wait_cntr, self.bit_cntr = IDLE, 0, 0, 0
        self.bc0, self.bc1 = 0, 0
        self.cfg = dict(cpol=0, cpha=0, fullcyc=0, csnidle=0, csnlead=0, csntrail=0, clkdiv=0, csid=0)
        self.seg = dict(csaat=0, wr=0, rd=0, speed=0, len=0)
        self.seg_rd1 = 0
        self.smp_q, self.smp_q2 = 0, 0
        self.sck, self.csb = 0, 1
        self.wr_last_bit = 0

    @staticmethod
    def _cfg_of(word, csid):
        return dict(cpol=(word >> 31) & 1, cpha=(word >> 30) & 1, fullcyc=(word >> 29) & 1, csnlead=(word >> 24) & 15,
                    csntrail=(word >> 20) & 15, csnidle=(word >> 16) & 15, clkdiv=word & 0xFFFF, csid=csid)

    def step(self, i):
        sw_rst = (self.control >> 30) & 1
        output_en = (self.control >> 29) & 1
        en = ((self.control >> 31) & 1) and not self.err_st
        rx_wm_lvl, tx_wm_lvl = self.control & 0xFF, (self.control >> 8) & 0xFF

        # ---- state-only signals
        cmd_valid = len(self.cmdq) > 0
        head = self.cmdq[0] if cmd_valid else (dict(csaat=0, wr=0, rd=0, speed=0, len=0), self._cfg_of(0, 0))
        hseg, hcfg = head
        cmd_busy = len(self.cmdq) == CMD_DEPTH or self.under_rst
        sel_wready = self.sel_depth == 0 and not self.sel_clr
        sel_rvalid = self.sel_depth != 0 and not self.sel_clr
        sel_word = (self.sel_data >> (9 * self.sel_ptr)) & 0x1FF
        byte_en, sel_byte = sel_word >> 8, sel_word & 0xFF
        tx_valid_sr = sel_rvalid and byte_en
        mrg_wready = self.mrg_depth != 4 and not self.mrg_clr
        mrg_rvalid = self.mrg_depth == 4 and not self.mrg_clr
        do_fill = self.mrg_last and not mrg_rvalid
        mrg_byte_ready = mrg_wready and not do_fill
        rx_ready_sr = mrg_byte_ready
        rx_fifo_wready = len(self.rxf) < RX_DEPTH and not self.under_rst
        tx_fifo_wready = len(self.txf) < TX_DEPTH and not self.under_rst

        # ---- controller (spi_host_fsm.sv), next state before stalls
        st, cfg, seg = self.state, self.cfg, self.seg
        is_idle = st in (IDLE, IDLECSB)
        fsm_en = en and (self.clk_cntr == 0 or is_idle)
        cfg_changed = any(hcfg[k] != cfg[k] for k in ("cpol", "cpha", "fullcyc", "csnidle", "csntrail", "csnlead", "clkdiv"))
        after_idle = (CSBSWITCH if cfg_changed else WAITLEAD) if cmd_valid else IDLE
        if cmd_valid:
            if hcfg["csid"] != cfg["csid"]:
                after_csb, rdy_csb = WAITTRAIL, 0
            else:
                after_csb, rdy_csb = (CLKHIGH if cfg["cpha"] else CLKLOW), 1
        else:
            after_csb, rdy_csb = IDLECSB, 1
        last_bit = self.bit_cntr == 0
        last_byte = (self.bc1 if cfg["cpha"] else self.bc0) == 0
        sd, rdy = st, 0
        if sw_rst:
            sd = IDLE
        elif fsm_en:
            if st == IDLE:
                rdy, sd = 1, after_idle
            elif st == WAITLEAD:
                if self.wait_cntr == 0:
                    sd = CLKHIGH
            elif st == CLKLOW:
                if not last_bit or not last_byte or not cfg["cpha"]:
                    sd = CLKHIGH
                elif not seg["csaat"]:
                    sd = WAITTRAIL
                else:
                    sd, rdy = after_csb, rdy_csb
            elif st == CLKHIGH:
                if not last_bit or not last_byte or cfg["cpha"]:
                    sd = CLKLOW
                elif not seg["csaat"]:
                    sd = WAITTRAIL
                else:
                    sd, rdy = after_csb, rdy_csb
            elif st == WAITTRAIL:
                if self.wait_cntr == 0:
                    sd = WAITIDLE
            elif st == WAITIDLE:
                if self.wait_cntr == 0:
                    rdy, sd = 1, after_idle
            elif st == CSBSWITCH:
                if self.wait_cntr == 0:
                    sd = WAITLEAD
            elif st == IDLECSB:
                sd, rdy = after_csb, rdy_csb
        new_cmd = cmd_valid and rdy
        ncfg = dict(hcfg) if new_cmd else cfg
        nseg = dict(hseg) if new_cmd else seg
        cpha = ncfg["cpha"]
        changing = st != sd
        nr = not sw_rst
        bs0 = nr and changing and (sd == WAITLEAD or (sd == CLKLOW and self.bit_cntr == 0))
        sh0 = nr and changing and sd == CLKLOW and self.bit_cntr != 0
        be0 = nr and changing and st == CLKHIGH and self.bit_cntr == 0
        bs1 = nr and changing and sd == CLKHIGH and self.bit_cntr == 0
        sh1 = nr and changing and sd == CLKHIGH and self.bit_cntr != 0
        be1 = nr and changing and st == CLKLOW and self.bit_cntr == 0
        byte_starting, byte_ending, bit_shifting = (bs1, be1, sh1) if cpha else (bs0, be0, sh0)
        seg_rd = self.seg_rd1 if cpha else seg["rd"]
        if not nseg["rd"] and not nseg["wr"]:
            shift_size, start_bit = 0, 0
        else:
            shift_size, start_bit = SHIFT.get(nseg["speed"], (1, 1))
        bc0_d = 0 if sw_rst else (self.bc0 if not fsm_en else nseg["len"] if new_cmd else
                                  (self.bc0 - 1) & 0xFFFFF if be0 else self.bc0)
        bc1_d = 0 if sw_rst else (self.bc1 if not fsm_en else nseg["len"] if new_cmd else
                                  (self.bc1 - 1) & 0xFFFFF if be1 else self.bc1)
        bc_early = bc1_d if cpha else bc0_d
        bc_late = self.bc1 if cpha else self.bc0
        wr_int = byte_starting and nseg["wr"]
        rd_int = byte_ending and seg_rd
        sr_rd_ready = (not self.rxb_valid) or (self.rxb_valid and rx_ready_sr)
        tx_stall = wr_int and not tx_valid_sr
        rx_stall = rd_int and not sr_rd_ready
        stall = tx_stall or rx_stall
        wr_en = wr_int and not stall
        rd_en = rd_int and not stall
        shift_en = bit_shifting and not stall
        sample_en = (self.smp_q2 if ncfg["fullcyc"] else self.smp_q) and not stall
        last_read = bc_late == 0 and rd_en and sr_rd_ready
        last_write = bc_early == 0 and wr_en and tx_valid_sr
        cmd_ready = rdy and not stall

        # ---- outputs of this cycle
        speed_q = seg["speed"]
        sd_out = {STD: (self.sr >> 7) & 1, DUAL: (self.sr >> 6) & 3, QUAD: (self.sr >> 4) & 15}.get(speed_q, 0)
        if self.csb:
            sd_en_core = 0
        else:
            sd_en_core = {STD: int(seg["wr"] or self.wr_last_bit), DUAL: 3 * seg["wr"], QUAD: 15 * seg["wr"]}.get(speed_q, 0)
        out = self.bus.outputs(i)
        out.update(sck=self.sck, sck_en=output_en, csb=self.csb, csb_en=output_en, sd_o=sd_out,
                   sd_en=sd_en_core if output_en else 0, irq=self.intr_o, err=0)

        # ---- the receive FIFO's read side (Pass 1) and the bus access
        core_rx_valid = mrg_rvalid
        rx_valid = (len(self.rxf) > 0 or core_rx_valid) and not self.under_rst
        rx_head = self.rxf[0] if self.rxf else (self.mrg_data if core_rx_valid else 0)
        if not rx_valid:
            rx_head = 0
        tx_qd = len(self.txf) + int(tx_valid_sr)
        rx_qd = len(self.rxf)
        eff = {}

        def access(write, addr, wdata):
            name = REGS.get(addr)
            if name is None:
                return ONES, 1
            if name == "RXDATA":
                if write:
                    return ONES, 1
                eff["_RX_RE"] = True
                return rx_head, 0
            if name == "TXDATA":
                if not write:
                    return ONES, 1
                eff["TXDATA"] = wdata
                return 0, 0
            if not write:
                return {"INTR_STATE": self.intr_err | (self.spi_state << 1), "INTR_ENABLE": self.intr_en,
                        "INTR_TEST": 0, "ALERT_TEST": self.alert_regwen << 31, "CONTROL": self.control,
                        "STATUS": self.status_q, "CONFIGOPTS": self.configopts, "CSID": self.csid, "COMMAND": 0,
                        "ERROR_ENABLE": self.err_en, "ERROR_STATUS": self.err_st, "EVENT_ENABLE": self.ev_en}[name], 0
            eff[name] = wdata
            return 0, 0

        self.bus.step(i, access)
        rx_re = eff.get("_RX_RE", False)
        tx_valid = "TXDATA" in eff
        command_valid = "COMMAND" in eff

        # ---- errors (spi_host.sv)
        csid_inval = self.csid >= 1                                   # NumCS 1
        err_ovf = tx_valid and not tx_fifo_wready
        err_udf = rx_re and not rx_valid
        err_busy = command_valid and cmd_busy
        err_cmdinval = err_csidinval = False
        if command_valid:
            c = eff["COMMAND"]
            speed, direction = (c >> 1) & 3, (c >> 3) & 3
            inval = speed == 3 or (speed in (DUAL, QUAD) and direction == 3)
            err_cmdinval = not cmd_busy and inval
            err_csidinval = not cmd_busy and csid_inval
        err_vec = (int(err_busy) | int(err_ovf) << 1 | int(err_udf) << 2 | int(err_cmdinval) << 3
                   | int(err_csidinval) << 4)                       # access_inval (bit 5) cannot occur: full words only
        ev_error = bool(err_vec & self.err_en)

        # ---- the transmit FIFO (Pass 1) feeding the byte select
        tx_push = tx_valid and not err_ovf
        tx_rvalid = (len(self.txf) > 0 or tx_push) and not self.under_rst
        tx_head = self.txf[0] if self.txf else ((eff["TXDATA"] << 4) | 0xF if tx_push else 0)
        tx_pop = tx_rvalid and sel_wready
        tx_wm = tx_qd < tx_wm_lvl
        rx_wm = rx_qd >= rx_wm_lvl
        tx_empty, rx_empty = tx_qd == 0, rx_qd == 0
        tx_full, rx_full = tx_qd >= TX_DEPTH + 1, rx_qd >= RX_DEPTH
        active = not is_idle
        ev_vec = (int(rx_full) | int(tx_empty) << 1 | int(rx_wm) << 2 | int(tx_wm) << 3 | int(not cmd_busy) << 4
                  | int(not active) << 5)
        spi_event = bool(ev_vec & self.ev_en)
        status_d = (tx_qd & 0xFF) | (rx_qd & 0xFF) << 8 | len(self.cmdq) << 16 | int(rx_wm) << 20 | 1 << 22 \
            | int(rx_stall) << 23 | int(rx_empty) << 24 | int(rx_full) << 25 | int(tx_wm) << 26 | int(tx_stall) << 27 \
            | int(tx_empty) << 28 | int(tx_full) << 29 | int(active) << 30 | int(not cmd_busy) << 31

        # ---- interrupts (prim_intr_hw: error event type, spi_event status type)
        itest = eff.get("INTR_TEST")
        new_err = ev_error or (itest is not None and itest & 1)
        n_intr_err = (1 if new_err else self.intr_err)
        if "INTR_STATE" in eff and eff["INTR_STATE"] & 1:
            n_intr_err = 0
        spi_status = int(spi_event) | self.test_q
        self.intr_o = (self.intr_err & self.intr_en & 1) | ((spi_status & (self.intr_en >> 1) & 1) << 1)
        self.spi_state = spi_status                                   # INTR_STATE.SPI_EVENT: the condition registered
        self.intr_err = n_intr_err
        if itest is not None:
            self.test_q = (itest >> 1) & 1

        # ---- shift register (spi_host_shift_register.sv)
        sd_i = i["sd_i"]
        nb = sd_i if ncfg["fullcyc"] else self.sd_i_q
        shifted = {STD: ((self.sr << 1) | ((nb >> 1) & 1)) & 0xFF, DUAL: ((self.sr << 2) | (nb & 3)) & 0xFF,
                   QUAD: ((self.sr << 4) | (nb & 15)) & 0xFF}.get(speed_q, 0)
        mrg_byte_in = self.rxb_valid and mrg_byte_ready
        if sw_rst:
            n_rxb, n_rxbv, n_sdq, n_sr = 0, 0, 0, 0
        else:
            n_rxb = ((int(last_read) << 8) | shifted) if (rd_en and sr_rd_ready) else self.rxb
            n_rxbv = 1 if (rd_en and sr_rd_ready) else (0 if mrg_byte_in else self.rxb_valid)
            n_sdq = sd_i if sample_en else self.sd_i_q
            n_sr = sel_byte if (wr_en and tx_valid_sr) else (shifted if shift_en else self.sr)

        # ---- byte select packer (unpack, prim_packer_fifo)
        do_drain = sel_rvalid and not byte_en
        sel_rready = wr_en or do_drain
        sel_load = tx_rvalid and sel_wready
        sel_pull = sel_rvalid and sel_rready
        if (sel_rready and self.sel_depth == 1) or self.sel_clr:
            n_sel = (0, 0, 0)
        else:
            dpt = 4 if sel_load else (self.sel_depth - 1 if sel_pull else self.sel_depth)
            ptr = self.sel_ptr + 1 if sel_pull else self.sel_ptr
            # byte k of the word with its byte enable as the 9-bit unit k (spi_host_byte_select.sv), byte 0 first
            data = sum(((((tx_head >> k) & 1) << 8) | ((tx_head >> (4 + 8 * k)) & 0xFF)) << (9 * k) for k in range(4)) \
                if sel_load else self.sel_data
            n_sel = (dpt, ptr, data)
        n_sel_clr = int(last_write or sw_rst)

        # ---- byte merge packer (pack, prim_packer_fifo)
        mrg_wvalid = do_fill or self.rxb_valid
        mrg_in = 0 if do_fill else self.rxb & 0xFF
        mrg_load = mrg_wvalid and mrg_wready
        mrg_rready = rx_fifo_wready
        n_mrg_last = 0 if sw_rst else (1 if (mrg_byte_in and (self.rxb >> 8) & 1) else (0 if mrg_rvalid else self.mrg_last))
        if (mrg_rready and mrg_rvalid) or self.mrg_clr:
            n_mrg = (0, 0)
        elif mrg_load:
            n_mrg = (self.mrg_depth + 1, (mrg_in << (8 * self.mrg_depth)) | (0 if self.mrg_depth == 0 else self.mrg_data))
        else:
            n_mrg = (self.mrg_depth, self.mrg_data)
        n_mrg_clr = int(sw_rst)

        # ---- FIFOs: command queue (Pass 0), transmit and receive (Pass 1); sw_rst clears them
        if sw_rst:
            self.cmdq, self.txf, self.rxf = [], [], []
        else:
            if cmd_ready and cmd_valid and not self.under_rst:
                self.cmdq.pop(0)
            if command_valid and not cmd_busy:
                c = eff["COMMAND"]
                self.cmdq.append((dict(csaat=c & 1, speed=(c >> 1) & 3, wr=int(((c >> 3) & 3) in (2, 3)),
                                       rd=int(((c >> 3) & 3) in (1, 3)), len=(c >> 5) & 0xFFFFF),
                                  self._cfg_of(self.configopts, 0)))
            if tx_push and tx_fifo_wready:
                self.txf.append((eff["TXDATA"] << 4) | 0xF)
            if tx_pop and not self.under_rst:
                self.txf.pop(0)
            if core_rx_valid and rx_fifo_wready:
                self.rxf.append(self.mrg_data)
            if rx_re and rx_valid and not self.under_rst:
                self.rxf.pop(0)
        self.under_rst = 0

        # ---- controller registers
        if not stall:
            self.state = sd
            if sw_rst:
                self.clk_cntr = 0
            elif en:
                self.clk_cntr = ncfg["clkdiv"] if new_cmd else (
                    self.clk_cntr if is_idle else (cfg["clkdiv"] if self.clk_cntr == 0 else self.clk_cntr - 1))
            if sw_rst:
                self.bit_cntr = 0
            elif fsm_en:
                self.bit_cntr = start_bit if byte_starting else ((self.bit_cntr - shift_size) & 7 if bit_shifting else self.bit_cntr)
            self.bc0, self.bc1 = bc0_d, bc1_d
            if sw_rst:
                self.wait_cntr = 0
            elif fsm_en:
                if changing:
                    self.wait_cntr = {WAITLEAD: ncfg["csnlead"], WAITTRAIL: ncfg["csntrail"], WAITIDLE: ncfg["csnidle"],
                                      CSBSWITCH: ncfg["csnidle"]}.get(sd, 0)
                elif self.wait_cntr:
                    self.wait_cntr -= 1
            if new_cmd:
                self.cfg, self.seg = ncfg, nseg
            if changing:
                self.seg_rd1 = seg["rd"]
            if fsm_en:
                self.smp_q, self.smp_q2 = int(bool(byte_starting or shift_en)), self.smp_q
            self.sck = int(sd != CLKHIGH) if ncfg["cpol"] else int(sd == CLKHIGH)
            self.csb = int(sd not in (WAITLEAD, CLKLOW, CLKHIGH, IDLECSB, WAITTRAIL))
        if seg["wr"] and last_bit:
            self.wr_last_bit = 1
        elif byte_ending:
            self.wr_last_bit = 0
        self.rxb, self.rxb_valid, self.sd_i_q, self.sr = n_rxb, n_rxbv, n_sdq, n_sr
        self.sel_depth, self.sel_ptr, self.sel_data = n_sel
        self.sel_clr = n_sel_clr
        self.mrg_depth, self.mrg_data = n_mrg
        self.mrg_clr, self.mrg_last = n_mrg_clr, n_mrg_last

        # ---- registers: STATUS every cycle; ERROR_STATUS set by errors, write-1-to-clear; software writes
        self.status_q = status_d
        nst = self.err_st | err_vec
        if "ERROR_STATUS" in eff:
            nst &= ~eff["ERROR_STATUS"]
        self.err_st = nst & 0x3F
        if "INTR_ENABLE" in eff:
            self.intr_en = eff["INTR_ENABLE"] & 3
        if "CONTROL" in eff:
            self.control = eff["CONTROL"] & 0xE000FFFF
        if "CONFIGOPTS" in eff:
            self.configopts = eff["CONFIGOPTS"] & 0xEFFFFFFF
        if "CSID" in eff:
            self.csid = eff["CSID"]
        if "ERROR_ENABLE" in eff:
            self.err_en = eff["ERROR_ENABLE"] & 0x1F
        if "EVENT_ENABLE" in eff:
            self.ev_en = eff["EVENT_ENABLE"] & 0x3F
        if "ALERT_TEST" in eff:
            self.alert_regwen &= eff["ALERT_TEST"] >> 31
        return out
