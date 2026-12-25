# Copyright 2026 Mesoron
# SPDX-License-Identifier: Apache-2.0
"""Scenarios of io_spi: OpenTitan's SPI host behind our APB bridge. The checks follow the SPI host's
documentation at commit 96f90ea5 (hw/ip/spi_host/doc): sck period 2 x (CLKDIV + 1) cycles; COMMAND.LEN + 1 bytes; in
standard mode data leaves on sd[0] and arrives on sd[1], most significant bit first, sampled on the rising sck edge with
CPOL = CPHA = 0; a TXDATA word leaves its least significant byte first (ByteOrder 1, STATUS.BYTEORDER). The APB sequencer
and the access checks are io_uart's (../uart/tests.py)."""
import importlib.util
import os

_s = importlib.util.spec_from_file_location("io_uart_tests", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uart", "tests.py"))
U = importlib.util.module_from_spec(_s)
_s.loader.exec_module(U)

A = {"INTR_STATE": 0x00, "INTR_ENABLE": 0x04, "CONTROL": 0x10, "STATUS": 0x14, "CONFIGOPTS": 0x18, "CSID": 0x1C,
     "COMMAND": 0x20, "RXDATA": 0x24, "TXDATA": 0x28, "ERROR_ENABLE": 0x2C, "ERROR_STATUS": 0x30, "EVENT_ENABLE": 0x34,
     "UNMAPPED": 0x38}
ON = (1 << 31) | (1 << 29)       # CONTROL.SPIEN, OUTPUT_EN
CLKDIV = 1                        # sck period 4 cycles


def cmd(nbytes, direction, speed=0, csaat=0):
    return ((nbytes - 1) << 5) | (direction << 3) | (speed << 1) | csaat


def seq(sd_i=0):
    return U.Seq(amap=A, pins={"sd_i": sd_i})


def sampled(o, start=0):
    """Bits on sd[0] at each rising sck edge while csb is low, and the rising edges' cycles."""
    bits, edges = [], []
    for t in range(max(1, start), len(o)):
        if o[t]["csb"] == 0 and o[t - 1]["sck"] == 0 and o[t]["sck"] == 1:
            bits.append(o[t]["sd_o"] & 1)
            edges.append(t)
    return bits, edges


def to_bytes(bits):
    return [int("".join(str(b) for b in bits[i:i + 8]), 2) for i in range(0, len(bits) - 7, 8)]


def reset_values():
    s = seq()
    for n in ("CONTROL", "CONFIGOPTS", "STATUS", "ERROR_STATUS", "INTR_STATE"):
        s.read(n)
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        # registers.md: CONTROL TX_WATERMARK 0, RX_WATERMARK 127 (0x7F); STATUS: BYTEORDER, RXEMPTY, TXEMPTY set
        assert v[0] == 0x7F and v[1] == 0 and v[3] == 0 and v[4] == 0, f"reset values {[hex(x) for x in v]}"
        assert v[2] & ((1 << 22) | (1 << 24) | (1 << 28)) == (1 << 22) | (1 << 24) | (1 << 28), f"STATUS {v[2]:#x}"
        assert all(x["csb"] == 1 for x in o), "chip select active after reset"
    return stim, check


def transmit():
    s = seq()
    s.write("CONTROL", ON)
    s.write("CONFIGOPTS", CLKDIV)
    s.write("TXDATA", 0x44332211)
    s.write("COMMAND", cmd(4, 2))
    s.idle(220)
    s.read("STATUS")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        bits, edges = sampled(o)
        assert to_bytes(bits) == [0x11, 0x22, 0x33, 0x44] and len(bits) == 32, f"sent {[hex(b) for b in to_bytes(bits)]} ({len(bits)} bits)"
        per = {edges[i + 1] - edges[i] for i in range(len(edges) - 1)}
        assert per == {2 * (CLKDIV + 1)}, f"sck periods {per}, want {2 * (CLKDIV + 1)}"
        assert o[-1]["csb"] == 1 and v[0] & (1 << 28) and not v[0] & (1 << 30), f"STATUS {v[0]:#x}: not idle and empty after the command"
        assert all(x["sd_en"] & 1 for x in o if x["csb"] == 0 and x["sck"] == 1), "sd[0] not driven during the transfer"
    return stim, check


def receive():
    s = seq(sd_i=0x2)
    s.write("CONTROL", ON)
    s.write("CONFIGOPTS", CLKDIV)
    s.write("COMMAND", cmd(4, 1))
    s.idle(220)
    s.idle(2, sd_i=0x0)
    s.write("COMMAND", cmd(4, 1))
    s.idle(220)
    s.read("STATUS")
    s.read("RXDATA")
    s.read("RXDATA")
    s.read("STATUS")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert (v[0] >> 8) & 0xFF == 2, f"STATUS {v[0]:#x}: RXQD is not 2 words"
        assert v[1:3] == [0xFFFFFFFF, 0], f"RXDATA {[hex(x) for x in v[1:3]]}: sd[1] high for the first word, low for the second"
        assert v[3] & (1 << 24), "RXEMPTY not set after both words were read"
    return stim, check


def clock_polarity():
    s = seq()
    s.write("CONTROL", ON)
    s.write("CONFIGOPTS", (1 << 31) | 3)
    t0 = len(s.stim) + 3
    s.write("TXDATA", 0xA5)
    s.write("COMMAND", cmd(1, 2))
    s.idle(120)
    stim = s.done()

    def check(o):
        U.results(s, o)
        end = max(t for t in range(len(o)) if o[t]["csb"] == 0)
        idle = [x["sck"] for x in o[end + 1:]]
        assert idle and all(idle), "sck not idle high after a command with CPOL 1 (it applies from the next command on)"
        falls = [t for t in range(t0, len(o)) if o[t]["csb"] == 0 and o[t - 1]["sck"] == 1 and o[t]["sck"] == 0]
        assert len(falls) == 8 and {falls[i + 1] - falls[i] for i in range(7)} == {8}, f"sck edges {falls}: want 8 periods of 2 x (3 + 1)"
    return stim, check


def invalid_command():
    s = seq()
    s.write("CONTROL", ON)
    s.write("INTR_ENABLE", 1)
    s.write("COMMAND", cmd(1, 3, speed=1))
    s.idle(20)
    s.read("ERROR_STATUS")
    s.read("INTR_STATE")
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert v[0] & (1 << 3), f"ERROR_STATUS {v[0]:#x}: CMDINVAL not set by a bidirectional dual-speed command"
        assert v[1] & 1 and any(x["irq"] & 1 for x in o), "the error interrupt did not rise"
        assert all(x["csb"] == 1 for x in o), "an invalid command started a transfer"
    return stim, check


def bus_errors():
    s = seq()
    s.read("UNMAPPED")
    s.write("UNMAPPED", 5)
    s.write("CONFIGOPTS", 0x00320007)
    s.read("CONFIGOPTS")
    stim = s.done()

    def check(o):
        r = U.results(s, o)
        assert r[0][2] == 1, "a read of an unmapped address did not end with pslverr"
        wr = [t for t, k, n in s.acc if k == "w" and n == "UNMAPPED"][0]
        assert o[wr]["pslverr"] == 1, "a write to an unmapped address did not end with pslverr"
        assert r[3][1:] == (0x00320007, 0), "CONFIGOPTS not written and read back after the errors"
    return stim, check


def segments():
    """What the other scenarios leave unobserved (theory_of_operation.md, registers.md): CPHA 1 with CSNLEAD, CSNTRAIL and
    CSNIDLE; a command queued before its data (the host stalls, STATUS.TXSTALL); two segments in one transaction
    (COMMAND.CSAAT keeps csb low), the second a dual-speed read; the receive word's unused bytes 0; a read of an empty
    RXDATA (ERROR_STATUS.UNDERFLOW, the error interrupt); the spi_event interrupt on idle (EVENT_ENABLE.IDLE)."""
    s = seq(sd_i=0x1)                                  # dual read: every 2-bit step reads 01, i.e. bytes 0x55
    s.write("CONTROL", ON)
    s.write("INTR_ENABLE", 0x3)
    s.write("EVENT_ENABLE", 1 << 5)
    s.write("CONFIGOPTS", (1 << 30) | (2 << 24) | (2 << 20) | (3 << 16) | CLKDIV)
    s.write("COMMAND", cmd(2, 2, csaat=1))
    s.idle(40)
    s.read("STATUS")                                   # 0: stalled, waiting for data
    s.write("TXDATA", 0x0000C35A)
    s.write("COMMAND", cmd(2, 1, speed=1))
    s.idle(150)
    s.read("STATUS")                                   # 1
    s.read("RXDATA")                                   # 2
    s.read("RXDATA")                                   # 3: empty
    s.read("ERROR_STATUS")                             # 4
    s.read("INTR_STATE")                               # 5
    stim = s.done()

    def check(o):
        v = U.reads(U.results(s, o))
        assert v[0] & (1 << 27) and v[0] & (1 << 30), f"STATUS {v[0]:#x}: want TXSTALL and ACTIVE before the data"
        low = [t for t in range(len(o)) if o[t]["csb"] == 0]
        assert low and low[-1] - low[0] + 1 == len(low), "csb rose between the two segments (CSAAT)"
        falls = [t for t in range(low[0], low[-1] + 1) if o[t - 1]["sck"] == 1 and o[t]["sck"] == 0]
        bits = [o[t]["sd_o"] & 1 for t in falls[:16]]  # CPHA 1: data changes on the leading edge, sampled on the trailing
        assert to_bytes(bits) == [0x5A, 0xC3], f"write segment {[hex(b) for b in to_bytes(bits)]}, want 0x5a 0xc3"
        rises = [t for t in range(low[0], low[-1] + 1) if o[t - 1]["sck"] == 0 and o[t]["sck"] == 1]
        assert rises[0] - low[0] >= 2 * (CLKDIV + 1), f"csb to the first sck edge {rises[0] - low[0]} cycles: CSNLEAD not kept"
        assert len(falls) == 16 + 8, f"{len(falls)} sck periods, want 16 (write) + 8 (dual read of 2 bytes)"
        rd = falls[16:]
        assert all(o[t]["sd_en"] & 3 == 0 for t in range(rd[0], rd[-1] + 1)), "sd driven during the read segment"
        assert v[1] & (1 << 30) == 0 and (v[1] >> 8) & 0xFF == 1, f"STATUS {v[1]:#x}: want idle and one received word"
        assert v[2] == 0x5555, f"RXDATA {v[2]:#x}, want 0x5555 (two bytes, the rest 0)"
        assert v[4] & (1 << 2), f"ERROR_STATUS {v[4]:#x}: an empty RXDATA read did not set UNDERFLOW"
        assert v[5] & 0x3 == 0x3, f"INTR_STATE {v[5]:#x}: want error and spi_event"
        assert any(x["irq"] & 1 for x in o) and o[-1]["irq"] & 2, "the error and spi_event lines did not rise"
    return stim, check


def fifo_fill():
    """SPI-001/002 at the FIFOs' full depth, three rounds at CLKDIV 0 (sck period 2 cycles): 72 TXDATA words fill the
    transmit FIFO (STATUS.TXQD 72); a bidirectional command of 256 bytes sends the first 64 words' bytes on sd[0] and fills
    the 64-word receive FIFO from sd[1] (STATUS.RXQD 64); a transmit command of 32 bytes sends the other 8 words; every byte
    sent is decoded from sd[0] and the 64 RXDATA words read back. The second round sends the first round's words inverted
    with sd[1] low, the third the first's again with sd[1] high, so every storage bit of both FIFOs is written both ways."""
    import random
    rnd = random.Random(72)
    base = [rnd.getrandbits(32) for _ in range(72)]
    s = seq(sd_i=0x2)
    s.write("CONTROL", ON)
    s.write("CONFIGOPTS", 0)
    rounds = []
    for r in range(3):
        words = [w ^ (0xFFFFFFFF if r == 1 else 0) for w in base]
        sd1 = 0 if r == 1 else 1
        s.idle(1, sd_i=sd1 << 1)
        t0 = len(s.stim)
        for w in words:
            s.write("TXDATA", w)
        k_tx = len(s.acc)
        s.read("STATUS")
        s.write("COMMAND", cmd(256, 3))
        s.write("COMMAND", cmd(32, 2))
        s.idle(288 * 8 * 2 + 200)
        t1 = len(s.stim)
        k_rx = len(s.acc)
        s.read("STATUS")
        for _ in range(64):
            s.read("RXDATA")
        s.read("STATUS")
        rounds.append((words, sd1, t0, t1, k_tx, k_rx))
    stim = s.done()

    def check(o):
        r = U.results(s, o)
        for words, sd1, t0, t1, k_tx, k_rx in rounds:
            assert r[k_tx][1] & 0xFF == 72, f"STATUS {r[k_tx][1]:#x}: TXQD not 72 after 72 words"
            bits, _ = sampled(o[:t1], t0)
            want = [w >> (8 * k) & 0xFF for w in words for k in range(4)]
            assert to_bytes(bits) == want, f"sent {len(bits)} bits; first bytes {[hex(b) for b in to_bytes(bits)[:6]]}, want {[hex(b) for b in want[:6]]}"
            st = r[k_rx][1]
            assert (st >> 8) & 0xFF == 64 and st & 0xFF == 0 and not st & (1 << 30), f"STATUS {st:#x}: want RXQD 64, TXQD 0, idle"
            got = [r[k_rx + 1 + k][1] for k in range(64)]
            assert got == [0xFFFFFFFF * sd1] * 64, f"RXDATA {[hex(x) for x in got[:4]]}..., sd[1] {sd1}"
            assert r[k_rx + 65][1] & (1 << 24), "RXEMPTY not set after reading 64 words"
    return stim, check


def sw_reset_and_errors():
    """The software reset and the queue errors (registers.md: ERROR_STATUS CMDBUSY bit 0, OVERFLOW bit 1, CSIDINVAL bit 4,
    write-1-to-clear; CONTROL.SW_RST; STATUS TXQD bits 7:0, CMDQD bits 19:16, TXFULL bit 29) with the host disabled
    (CONTROL.SPIEN 0): 73 words fill the transmit FIFO (72) and the byte select (1; settled from the RTL, as in model.py),
    STATUS.TXFULL; one more sets OVERFLOW and is dropped; four commands fill the queue and a fifth sets
    CMDBUSY; CONTROL.SW_RST empties the queue and the FIFO; a command with CSID 1 sets CSIDINVAL; nothing is sent."""
    s = seq()
    s.write("CONTROL", 1 << 29)
    for k in range(73):
        s.write("TXDATA", (0x9E3779B9 * (k + 1)) & 0xFFFFFFFF)
    want = []

    def rd(n, f, v, what):
        want.append((len(s.acc), f, v, what))
        s.read(n)
    rd("STATUS", lambda x: (x >> 29 & 1, x & 0xFF), (1, 73), "TXFULL and TXQD after 73 words (72 in the FIFO, one in the byte select)")
    s.write("TXDATA", 0x12345678)
    rd("ERROR_STATUS", lambda x: x, 0b10, "OVERFLOW after one more word")
    rd("STATUS", lambda x: x & 0xFF, 73, "TXQD after the dropped word")
    s.write("ERROR_STATUS", 0x3F)
    rd("ERROR_STATUS", lambda x: x, 0, "cleared")
    for _ in range(4):
        s.write("COMMAND", cmd(4, 2))
    rd("STATUS", lambda x: x >> 16 & 0xF, 4, "CMDQD after four commands")
    s.write("COMMAND", cmd(4, 2))
    rd("ERROR_STATUS", lambda x: x, 0b01, "CMDBUSY after a fifth command")
    s.write("CONTROL", (1 << 29) | (1 << 30))
    s.idle(4)
    s.write("CONTROL", 1 << 29)
    s.write("ERROR_STATUS", 0x3F)
    rd("STATUS", lambda x: (x & 0xFF, x >> 8 & 0xFF, x >> 16 & 0xF), (0, 0, 0), "queue and FIFOs after SW_RST")
    rd("ERROR_STATUS", lambda x: x, 0, "cleared after SW_RST")
    s.write("CSID", 1)
    s.write("COMMAND", cmd(1, 2))
    rd("ERROR_STATUS", lambda x: x, 0b10000, "CSIDINVAL for CSID 1")
    stim = s.done()

    def check(o):
        r = U.results(s, o)
        for k, f, v, what in want:
            assert f(r[k][1]) == v, f"{what}: read {r[k][1]:#x}"
        assert all(x["csb"] == 1 for x in o), "a transfer with the host disabled"
    return stim, check


def fresh(s):
    """A known state whatever ran before (the fault workload runs its scenarios one after another without a reset): host
    disabled, CSID 0, CONTROL.SW_RST, ERROR_STATUS cleared."""
    s.write("CONTROL", (1 << 29) | (1 << 30))
    s.write("CONTROL", 1 << 29)
    s.write("CSID", 0)
    s.write("ERROR_STATUS", 0x3F)


def tx_fifo_patterns():
    """SPI-001/SPI-006 at the transmit FIFO's full depth, short (a fault-workload scenario): with the host disabled
    (CONTROL.SPIEN 0) 73 TXDATA words fill the 72-word FIFO and the byte select (STATUS.TXQD 73, TXFULL, as in
    sw_reset_and_errors); CONTROL.SW_RST empties them (TXQD 0, TXEMPTY). Three rounds write random words, their inverse and
    the words again, so every storage bit is written both ways; in the last round the host is enabled at CLKDIV 0 and an
    8-byte transmit command sends the first two words, least significant byte first, most significant bit first on sd[0]."""
    import random
    rnd = random.Random(73)
    base = [rnd.getrandbits(32) for _ in range(73)]
    s = seq()
    fresh(s)
    s.write("CONFIGOPTS", 0)
    k_st = []
    for r in range(3):
        for w in base:
            s.write("TXDATA", w ^ (0xFFFFFFFF if r == 1 else 0))
        k_st.append(len(s.acc))
        s.read("STATUS")
        if r == 2:
            s.write("CONTROL", ON)
            t0 = len(s.stim)
            s.write("COMMAND", cmd(8, 2))
            s.idle(8 * 8 * 2 + 12)
            t1 = len(s.stim)
            k_sent = len(s.acc)
            s.read("STATUS")
        s.write("CONTROL", (1 << 29) | (1 << 30))
        s.idle(2)
        s.write("CONTROL", 1 << 29)
        k_st.append(len(s.acc))
        s.read("STATUS")
    stim = s.done()

    def check(o):
        r = U.results(s, o)
        for k in k_st[0::2]:
            st = r[k][1]
            assert st & 0xFF == 73 and st & (1 << 29), f"STATUS {st:#x}: want TXQD 73 and TXFULL after 73 words"
        for k in k_st[1::2]:
            st = r[k][1]
            assert st & 0xFF == 0 and st & (1 << 28), f"STATUS {st:#x}: want TXQD 0 and TXEMPTY after SW_RST"
        assert all(x["csb"] == 1 for x in o[:t0]), "a transfer with the host disabled"
        bits, edges = sampled(o[:t1], t0)
        want = [w >> (8 * k) & 0xFF for w in base[:2] for k in range(4)]
        assert to_bytes(bits) == want and len(bits) == 64, f"sent {[hex(b) for b in to_bytes(bits)]}, want {[hex(b) for b in want]}"
        assert {edges[i + 1] - edges[i] for i in range(len(edges) - 1)} == {2}, "sck period not 2 cycles at CLKDIV 0"
        st = r[k_sent][1]
        assert st & 0xFF == 71 and not st & (1 << 30), f"STATUS {st:#x}: want TXQD 71 and idle after two words"
    return stim, check


def rx_fifo_quad():
    """SPI-002/SPI-006 at the receive FIFO's full depth, short (a fault-workload scenario): quad-speed receive commands
    (COMMAND.SPEED 2, direction 1) of 256 bytes at CLKDIV 0 (two sck periods of 2 cycles per byte, 4 bits per period read
    from sd[3:0]) fill the 64-word receive FIFO (STATUS.RXQD 64, RXFULL) with sd[3:0] all low, all high, all low in three
    rounds, so every storage bit is written both ways; no sd line is driven; the first RXDATA word of a round is that
    round's level (0 or 0xFFFFFFFF); CONTROL.SW_RST empties the FIFO (RXQD 0, RXEMPTY)."""
    s = seq(sd_i=0)
    fresh(s)
    s.write("CONFIGOPTS", 0)
    s.write("CONTROL", ON)
    rounds = []
    for r in range(3):
        lvl = 0xF if r == 1 else 0
        s.idle(1, sd_i=lvl)
        s.write("COMMAND", cmd(256, 1, speed=2))
        s.idle(256 * 4 + 12)
        k = len(s.acc)
        s.read("STATUS")
        s.read("RXDATA")
        s.write("CONTROL", ON | (1 << 30))
        s.idle(2)
        s.write("CONTROL", ON)
        s.read("STATUS")
        rounds.append((k, lvl))
    stim = s.done()

    def check(o):
        r = U.results(s, o)
        for k, lvl in rounds:
            st = r[k][1]
            assert (st >> 8) & 0xFF == 64 and st & (1 << 25) and not st & (1 << 30), f"STATUS {st:#x}: want RXQD 64, RXFULL, idle"
            assert r[k + 1][1] == (0xFFFFFFFF if lvl else 0), f"RXDATA {r[k + 1][1]:#x} with sd[3:0] = {lvl:#x}"
            st = r[k + 4][1]
            assert (st >> 8) & 0xFF == 0 and st & (1 << 24), f"STATUS {st:#x}: want RXQD 0 and RXEMPTY after SW_RST"
        assert all(x["sd_en"] == 0 for x in o), "an sd line driven during a receive-only command"
    return stim, check


TESTS = [
    ("reset_values", ["SPI-005", "SPI-006"], reset_values),
    ("transmit", ["SPI-001", "SPI-006"], transmit),
    ("receive", ["SPI-002", "SPI-006"], receive),
    ("clock_polarity", ["SPI-003"], clock_polarity),
    ("invalid_command", ["SPI-004"], invalid_command),
    ("bus_errors", ["SPI-005", "SPI-006"], bus_errors),
    ("segments", ["SPI-007"], segments),
    ("fifo_fill", ["SPI-001", "SPI-002", "SPI-006"], fifo_fill),
    ("sw_reset_and_errors", ["SPI-004", "SPI-005", "SPI-006"], sw_reset_and_errors),
    ("tx_fifo_patterns", ["SPI-001", "SPI-006"], tx_fifo_patterns),
    ("rx_fifo_quad", ["SPI-002", "SPI-006"], rx_fifo_quad),
]
