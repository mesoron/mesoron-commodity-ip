# Copyright 2026 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""Scenarios of io_i2c: OpenTitan's I2C behind our APB bridge. The checks follow the I2C's
documentation at commit 96f90ea5 (hw/ip/i2c/doc). The other bus devices leave both lines high (scl_i = sda_i = 1); the
wrapper gives the I2C the line with its own pull-down, so the block's controller can address the block's own target.
The APB sequencer and the access checks are io_uart's (../uart/tests.py)."""
import importlib.util
import os

_s = importlib.util.spec_from_file_location("io_uart_tests", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uart", "tests.py"))
U = importlib.util.module_from_spec(_s)
_s.loader.exec_module(U)

A = {"INTR_STATE": 0x00, "INTR_ENABLE": 0x04, "CTRL": 0x10, "STATUS": 0x14, "RDATA": 0x18, "FDATA": 0x1C,
     "FIFO_CTRL": 0x20, "HOST_FIFO_STATUS": 0x2C, "TARGET_FIFO_STATUS": 0x30, "TIMING0": 0x3C, "TIMING1": 0x40,
     "TIMING2": 0x44, "TIMING3": 0x48, "TIMING4": 0x4C, "TARGET_ID": 0x54, "ACQDATA": 0x58, "TXDATA": 0x5C,
     "CONTROLLER_EVENTS": 0x78, "INTR_TEST": 0x08, "HOST_FIFO_CONFIG": 0x24, "VAL": 0x38,
     "TARGET_NACK_COUNT": 0x68}
START, STOP, READB, NAKOK = 1 << 8, 1 << 9, 1 << 10, 1 << 12
ADDR = 0x42
HOST, TARGET = 1, 2
ACQ_START_SIG = 1   # registers.md ACQDATA.SIGNAL: START


def seq():
    return U.Seq(amap=A, pins={"scl_i": 1, "sda_i": 1})


def timing(s):
    """THIGH = TLOW = 10 cycles; rise and fall 1; start and stop setup and hold 10; data setup and hold 2; bus free 10."""
    s.write("TIMING0", (10 << 16) | 10)
    s.write("TIMING1", (1 << 16) | 1)
    s.write("TIMING2", (10 << 16) | 10)
    s.write("TIMING3", (2 << 16) | 2)
    s.write("TIMING4", (10 << 16) | 10)


def acq_entries(s, n):
    for _ in range(n):
        s.read("ACQDATA")


def reset_values():
    s = seq()
    for n in ("CTRL", "STATUS", "HOST_FIFO_STATUS", "TARGET_FIFO_STATUS", "INTR_STATE"):
        s.read(n)
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        # registers.md: disabled; STATUS FMTEMPTY, HOSTIDLE, TARGETIDLE, RXEMPTY, TXEMPTY, ACQEMPTY set; FIFOs empty
        want_status = (1 << 2) | (1 << 3) | (1 << 4) | (1 << 5) | (1 << 8) | (1 << 9)
        assert v[0] == 0 and v[1] == want_status and v[2] == 0 and v[3] == 0, f"reset values {[hex(x) for x in v]}"
        assert all(x["scl_en"] == 0 and x["sda_en"] == 0 for x in o), "a line pulled low after reset"
    return stim, check


def write_to_own_target():
    s = seq()
    timing(s)
    s.write("TARGET_ID", (0x7F << 7) | ADDR)
    s.write("CTRL", HOST | TARGET)
    s.write("FDATA", START | (ADDR << 1))
    s.write("FDATA", 0xA5)
    s.write("FDATA", STOP | 0x3C)
    s.idle(1500)
    s.read("TARGET_FIFO_STATUS")
    acq_entries(s, 4)
    s.read("STATUS")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        n = (v[0] >> 16) & 0xFFF
        acq = [(x & 0xFF, (x >> 8) & 7) for x in v[1:5]]
        assert n >= 3, f"TARGET_FIFO_STATUS {v[0]:#x}: fewer than 3 entries in the ACQ FIFO"
        assert [b for b, _ in acq[:3]] == [ADDR << 1, 0xA5, 0x3C], f"ACQ FIFO {acq}: want the address byte, 0xa5, 0x3c"
        assert acq[0][1] == 1, f"ACQ FIFO {acq}: the address byte is not marked as following a START"
        assert v[5] & (1 << 3) and v[5] & (1 << 2), f"STATUS {v[5]:#x}: controller not idle with an empty format FIFO"
        assert any(x["scl_en"] for x in o) and o[-1]["scl_en"] == 0 and o[-1]["sda_en"] == 0, "the lines not released after STOP"
    return stim, check


def read_from_own_target():
    s = seq()
    timing(s)
    s.write("TARGET_ID", (0x7F << 7) | ADDR)
    s.write("TXDATA", 0x5A)
    s.write("CTRL", HOST | TARGET)
    s.write("FDATA", START | (ADDR << 1) | 1)
    s.write("FDATA", STOP | READB | 1)
    s.idle(1200)
    s.read("HOST_FIFO_STATUS")
    s.read("RDATA")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert (v[0] >> 16) & 0xFFF == 1, f"HOST_FIFO_STATUS {v[0]:#x}: RXLVL is not 1"
        assert v[1] == 0x5A, f"RDATA {v[1]:#x}: want the target's 0x5a"
    return stim, check


def nack_halts():
    s = seq()
    timing(s)
    s.write("INTR_ENABLE", 1 << 4)
    s.write("CTRL", HOST)
    s.write("FDATA", START | (0x50 << 1))
    s.write("FDATA", STOP | 0x11)
    s.idle(800)
    s.read("INTR_STATE")
    s.read("CONTROLLER_EVENTS")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert v[0] & (1 << 4), f"INTR_STATE {v[0]:#x}: controller_halt not set by an address nobody acknowledged"
        assert v[1] & 1, f"CONTROLLER_EVENTS {v[1]:#x}: NACK not recorded"
        assert any(x["irq"] & (1 << 4) for x in o), "the controller_halt interrupt line did not rise"
    return stim, check


def last_register():
    s = seq()
    s.read(0x7C + 0)       # TARGET_EVENTS, the last register: mapped
    s.write("TARGET_ID", 0x1234)
    s.read("TARGET_ID")
    stim = s.done()

    def check(o):
        r = U.results(s, o)
        assert r[0][2] == 0, "a read of the last register ended with pslverr"
        assert r[2][1:] == (0x1234, 0), "TARGET_ID not written and read back"
    return stim, check


def read_two_bytes():
    """theory_of_operation.md: READB with R = 2 reads two bytes, the controller ACKs the first and NACKs the last
    (no RCONT); the target's ACQ FIFO holds the address entry (START) and then the STOP entry; cmd_complete rises at
    the STOP; INTR_STATE event bits are write-1-to-clear (registers.md), INTR_TEST sets them; FIFO_CTRL.TXRST empties
    the TX FIFO; RXLVL above HOST_FIFO_CONFIG.RX_THRESH raises rx_threshold (status type)."""
    s = seq()
    timing(s)
    s.write("TARGET_ID", (0x7F << 7) | ADDR)
    s.write("TXDATA", 0x11)
    s.write("TXDATA", 0x22)
    s.write("INTR_ENABLE", 0x7FFF)
    s.write("CTRL", HOST | TARGET)
    s.write("FDATA", START | (ADDR << 1) | 1)
    s.write("FDATA", STOP | READB | 2)
    s.idle(1800)
    s.read("HOST_FIFO_STATUS")      # 0
    s.read("INTR_STATE")            # 1
    s.read("RDATA")                 # 2
    s.read("RDATA")                 # 3
    s.read("TARGET_FIFO_STATUS")    # 4
    s.read("ACQDATA")               # 5
    s.read("ACQDATA")               # 6
    s.read("STATUS")                # 7
    s.write("INTR_STATE", 0x7FFF)
    s.read("INTR_STATE")            # 8
    s.write("INTR_TEST", 1 << 13)
    s.read("INTR_STATE")            # 9
    s.write("TXDATA", 0x33)
    s.read("TARGET_FIFO_STATUS")    # 10
    s.write("FIFO_CTRL", 1 << 8)
    s.read("TARGET_FIFO_STATUS")    # 11
    s.read("VAL")                   # 12
    s.read("TARGET_NACK_COUNT")     # 13
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert (v[0] >> 16) & 0xFFF == 2, f"HOST_FIFO_STATUS {v[0]:#x}: RXLVL is not 2"
        assert v[1] & (1 << 9) and v[1] & (1 << 1), f"INTR_STATE {v[1]:#x}: cmd_complete or rx_threshold not set"
        assert v[2:4] == [0x11, 0x22], f"RDATA {[hex(x) for x in v[2:4]]}: want 0x11, 0x22 in order"
        assert (v[4] >> 16) & 0xFFF == 2 and v[4] & 0xFFF == 0, f"TARGET_FIFO_STATUS {v[4]:#x}: want ACQLVL 2, TXLVL 0"
        assert v[5] & 0x7FF == (ACQ_START_SIG << 8) | (ADDR << 1) | 1, f"ACQDATA {v[5]:#x}: want the read address after START"
        assert (v[6] >> 8) & 3 == 2, f"ACQDATA {v[6]:#x}: want the STOP entry"
        assert v[7] & (1 << 3) and v[7] & (1 << 4) and v[7] & (1 << 9), f"STATUS {v[7]:#x}: not idle with ACQ empty"
        assert v[8] & ~0x0C17 & 0x7FFF == 0, f"INTR_STATE {v[8]:#x}: an event bit survived the write-1-to-clear"
        assert v[9] & (1 << 13), f"INTR_STATE {v[9]:#x}: INTR_TEST did not set unexp_stop"
        assert v[10] & 0xFFF == 1 and v[11] & 0xFFF == 0, f"TXLVL {v[10] & 0xFFF} then {v[11] & 0xFFF}: TXRST did not empty it"
        assert v[12] == 0xFFFFFFFF, f"VAL {v[12]:#x}: the released lines do not read as 1"
        assert v[13] == 0, f"TARGET_NACK_COUNT {v[13]}: the target NACKed nothing"
        assert any(x["irq"] & (1 << 9) for x in o), "the cmd_complete interrupt line did not rise"
        assert o[-1]["scl_en"] == 0 and o[-1]["sda_en"] == 0, "the lines not released"
    return stim, check


def nack_then_stop():
    """theory_of_operation.md: after an unexpected NACK the controller halts (SCL held low, the transaction open);
    software ends the transaction by clearing CTRL.ENABLEHOST and the FIFOs and clearing CONTROLLER_EVENTS: the
    controller issues the STOP itself and releases both lines."""
    s = seq()
    timing(s)
    s.write("CTRL", HOST)
    s.write("FDATA", START | (0x50 << 1))
    s.write("FDATA", 0x11)
    s.idle(500)
    s.read("STATUS")                # 0
    s.read("CONTROLLER_EVENTS")     # 1
    s.write("FIFO_CTRL", 1 << 1)
    s.read("HOST_FIFO_STATUS")      # 2
    s.write("CTRL", 0)
    s.write("CONTROLLER_EVENTS", 0xF)
    s.idle(200)
    s.read("CONTROLLER_EVENTS")     # 3
    s.read("STATUS")                # 4
    stim = s.done()

    def check(o):
        r = U.results(s, o)
        v = U.reads(r)
        assert not v[0] & (1 << 3), f"STATUS {v[0]:#x}: the halted controller reports idle"
        assert v[1] & 1, f"CONTROLLER_EVENTS {v[1]:#x}: NACK not recorded"
        assert v[2] & 0xFFF == 0, f"HOST_FIFO_STATUS {v[2]:#x}: FMTRST did not empty the format FIFO"
        assert v[3] == 0, f"CONTROLLER_EVENTS {v[3]:#x}: not cleared"
        assert v[4] & (1 << 3), f"STATUS {v[4]:#x}: controller not idle after its STOP"
        assert any(x["scl_en"] for x in o[:len(o) // 2]), "SCL never driven"
        assert o[-1]["scl_en"] == 0 and o[-1]["sda_en"] == 0, "the lines not released after the STOP"
    return stim, check


def fifo_fill_reset():
    """registers.md (commit 96f90ea5): with the controller and the target disabled nothing leaves the format and TX FIFOs;
    each holds 64 entries (HOST_FIFO_STATUS.FMTLVL, TARGET_FIFO_STATUS.TXLVL); FIFO_CTRL.FMTRST and TXRST empty them;
    fmt_threshold is set while FMTLVL < HOST_FIFO_CONFIG.FMT_THRESH and tx_threshold while TXLVL < TARGET_FIFO_CONFIG.TX_THRESH
    (status type: they follow the condition), each with its interrupt line when enabled. Three fills: the entries, their
    complement, the entries again (every bit of the FIFOs' memory words written both ways)."""
    s = seq()
    s.write("INTR_ENABLE", (1 << 0) | (1 << 11))
    s.write("HOST_FIFO_CONFIG", 32 << 16)           # FMT_THRESH 32
    s.write(0x28, 32)                               # TARGET_FIFO_CONFIG.TX_THRESH 32
    vals = [((k * 0x9D) + 0x1A5) & 0x1FFF for k in range(64)]
    for p in range(3):
        m = 0x1FFF if p == 1 else 0
        for k, x in enumerate(vals):
            s.write("FDATA", x ^ m)
            s.write("TXDATA", (x ^ m) & 0xFF)
            if k == 30:
                s.read("INTR_STATE")                # 31 entries each: both thresholds' bits set
        s.read("HOST_FIFO_STATUS")
        s.read("TARGET_FIFO_STATUS")
        s.read("INTR_STATE")                        # 64 entries each: both clear
        s.read("STATUS")
        s.write("FIFO_CTRL", (1 << 1) | (1 << 8))   # FMTRST, TXRST
        s.read("HOST_FIFO_STATUS")
        s.read("TARGET_FIFO_STATUS")
        s.read("INTR_STATE")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert len(v) == 3 * 8, f"{len(v)} reads"
        for p in range(3):
            r = v[8 * p:8 * p + 8]
            assert r[0] & 0x801 == 0x801, f"pass {p}: INTR_STATE {r[0]:#x} with 31 entries: fmt_threshold or tx_threshold clear"
            assert r[1] & 0xFFF == 64 and r[2] & 0xFFF == 64, f"pass {p}: FMTLVL {r[1] & 0xFFF}, TXLVL {r[2] & 0xFFF}, want 64"
            assert r[3] & 0x801 == 0, f"pass {p}: INTR_STATE {r[3]:#x} with 64 entries: a threshold bit still set"
            assert r[4] & (1 << 0) and not r[4] & (1 << 2) and not r[4] & (1 << 8), \
                f"pass {p}: STATUS {r[4]:#x}: want FMTFULL, not FMTEMPTY, not TXEMPTY"
            assert r[5] & 0xFFF == 0 and r[6] & 0xFFF == 0, f"pass {p}: FMTLVL {r[5] & 0xFFF}, TXLVL {r[6] & 0xFFF} after the resets"
            assert r[7] & 0x801 == 0x801, f"pass {p}: INTR_STATE {r[7]:#x} after the resets: thresholds not set"
        assert any(x["irq"] & 1 for x in o) and any(x["irq"] & (1 << 11) for x in o), "a threshold interrupt line never rose"
        assert not any(x["scl_en"] or x["sda_en"] for x in o), "a line driven with the controller and target disabled"
    return stim, check


def bulk_read_own_target():
    """theory_of_operation.md (commit 96f90ea5): one controller read of 64 bytes (FDATA.READB, R = 64) from the block's own
    target, at a fast timing (THIGH = TLOW = 6, rise and fall 1, data setup and hold 1): the target sends its TX FIFO's 64
    bytes in order, the controller ACKs all but the last and stores them in the RX FIFO (RXLVL 64, the FIFO full), RDATA
    returns them in order; rx_threshold is set while RXLVL > RX_THRESH; the TX FIFO is empty afterwards. Two reads, the
    second with the complement bytes (the RX and TX FIFOs' memory words written both ways)."""
    s = seq()
    s.write("TIMING0", (6 << 16) | 6)
    s.write("TIMING1", (1 << 16) | 1)
    s.write("TIMING2", (6 << 16) | 6)
    s.write("TIMING3", (1 << 16) | 1)
    s.write("TIMING4", (6 << 16) | 6)
    s.write("TARGET_ID", (0x7F << 7) | ADDR)
    s.write("HOST_FIFO_CONFIG", 32)                 # RX_THRESH 32
    s.write("INTR_ENABLE", 1 << 1)
    s.write("CTRL", HOST | TARGET)
    data = [((k * 0x3B) + 0x5C) & 0xFF for k in range(64)]
    passes = [data, [b ^ 0xFF for b in data]]
    for d in passes:
        for b in d:
            s.write("TXDATA", b)
        s.write("FDATA", START | (ADDR << 1) | 1)
        s.write("FDATA", STOP | READB | 64)
        s.idle(64 * 9 * 16 + 400)
        s.read("HOST_FIFO_STATUS")
        s.read("INTR_STATE")
        for _ in d:
            s.read("RDATA")
        s.read("HOST_FIFO_STATUS")
        s.read("TARGET_FIFO_STATUS")
        s.read("ACQDATA")                           # the read address after START
        s.read("ACQDATA")                           # the STOP
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        per = 2 + 64 + 4
        for j, d in enumerate(passes):
            r = v[per * j:per * (j + 1)]
            assert (r[0] >> 16) & 0xFFF == 64, f"read {j}: HOST_FIFO_STATUS {r[0]:#x}: RXLVL is not 64"
            assert r[1] & (1 << 1), f"read {j}: INTR_STATE {r[1]:#x}: rx_threshold not set with RXLVL 64 > 32"
            assert r[2:66] == d, f"read {j}: RDATA {[hex(x) for x in r[2:66]]}, want {[hex(x) for x in d]}"
            assert (r[66] >> 16) & 0xFFF == 0, f"read {j}: RXLVL {(r[66] >> 16) & 0xFFF} after reading 64"
            assert r[67] & 0xFFF == 0 and (r[67] >> 16) & 0xFFF == 2, f"read {j}: TARGET_FIFO_STATUS {r[67]:#x}: want TXLVL 0, ACQLVL 2"
            assert r[68] & 0x7FF == (ACQ_START_SIG << 8) | (ADDR << 1) | 1, f"read {j}: ACQDATA {r[68]:#x}: want the read address after START"
            assert (r[69] >> 8) & 3 == 2, f"read {j}: ACQDATA {r[69]:#x}: want the STOP entry"
        assert any(x["irq"] & (1 << 1) for x in o), "the rx_threshold interrupt line did not rise"
        assert o[-1]["scl_en"] == 0 and o[-1]["sda_en"] == 0, "the lines not released"
    return stim, check


TESTS = [
    ("reset_values", ["IIC-005", "IIC-006"], reset_values),
    ("write_to_own_target", ["IIC-001", "IIC-002", "IIC-006"], write_to_own_target),
    ("read_from_own_target", ["IIC-003", "IIC-006"], read_from_own_target),
    ("nack_halts", ["IIC-004", "IIC-006"], nack_halts),
    ("last_register", ["IIC-005", "IIC-006"], last_register),
    ("read_two_bytes", ["IIC-003", "IIC-007", "IIC-006"], read_two_bytes),
    ("nack_then_stop", ["IIC-004", "IIC-007", "IIC-006"], nack_then_stop),
    ("fifo_fill_reset", ["IIC-008", "IIC-006"], fifo_fill_reset),
    ("bulk_read_own_target", ["IIC-009", "IIC-006"], bulk_read_own_target),
]
