#!/usr/bin/env python3
"""Write a tiny Mac program byte by byte, with no Apple tools: it prints a line through libSystem and
exits with 7. It answers one question: does macOS run a program file made this way?

  python3 tools/macho_probe.py x86_64|arm64 OUT [--no-sign]
"""
import hashlib
import struct
import sys

PAGE = 0x4000
BASE = 0x100000000


def uleb(x):
    out = b""
    while True:
        b = x & 0x7F
        x >>= 7
        if x == 0:
            return out + bytes([b])
        out += bytes([b | 0x80])


def pad(b, n):
    return b + b"\0" * (-len(b) % n)


def cmd(kind, body):
    body = pad(body, 8)
    return struct.pack("<II", kind, len(body) + 8) + body


def name16(s):
    return s.encode().ljust(16, b"\0")


def segment(name, addr, size, off, fsize, prot, sects=()):
    b = name16(name) + struct.pack("<QQQQIIII", addr, size, off, fsize, prot, prot, len(sects), 0)
    for sname, saddr, ssize, soff, align, flags in sects:
        b += name16(sname) + name16(name) + struct.pack("<QQIIIIIIII", saddr, ssize, soff, align, 0, 0, flags, 0, 0, 0)
    return cmd(0x19, b)


def sign(blob, ident):
    """an ad-hoc signature: the SHA-256 of every 4096 bytes, in one CodeDirectory"""
    ident = ident.encode() + b"\0"
    n = (len(blob) + 4095) // 4096
    head = 88
    hash_off = head + len(ident)
    total = hash_off + 32 * n
    cd = struct.pack(">IIIIIIIII", 0xFADE0C02, total, 0x20400, 0x20002, hash_off, head, 0, n, len(blob))
    cd += struct.pack(">BBBBI", 32, 2, 0, 12, 0) + struct.pack(">IIIQ", 0, 0, 0, 0)
    cd += struct.pack(">QQQ", 0, PAGE, 1)
    assert len(cd) == head, len(cd)
    cd += ident
    for i in range(n):
        cd += hashlib.sha256(blob[4096 * i:4096 * (i + 1)]).digest()
    return struct.pack(">IIIII", 0xFADE0CC0, 20 + len(cd), 1, 0, 20) + cd


def build(arch, signed):
    msg = ("hello from a hand-made %s program\n" % arch).encode()
    code_off = 0x1000
    msg_off = 0x1100
    got = BASE + PAGE
    code_va = BASE + code_off
    msg_va = BASE + msg_off
    if arch == "x86_64":
        c = bytes.fromhex("4883ec08bf01000000")
        c += b"\x48\x8d\x35" + struct.pack("<i", msg_va - (code_va + len(c) + 7))
        c += b"\xba" + struct.pack("<I", len(msg))
        c += b"\xff\x15" + struct.pack("<i", got - (code_va + len(c) + 6))
        c += b"\xbf" + struct.pack("<I", 7)
        c += b"\xff\x15" + struct.pack("<i", got + 8 - (code_va + len(c) + 6))
        cpu, sub = 0x01000007, 3
    else:
        ops = []

        def adrp(reg, target):
            d = (target >> 12) - ((code_va + 4 * len(ops)) >> 12)
            ops.append(0x90000000 | (d & 3) << 29 | ((d >> 2) & 0x7FFFF) << 5 | reg)

        def call(slot):
            adrp(16, slot)
            ops.append(0xF9400000 | ((slot & 0xFFF) >> 3) << 10 | 16 << 5 | 16)
            ops.append(0xD63F0200)

        ops.append(0xD2800020)
        adrp(1, msg_va)
        ops.append(0x91000000 | (msg_va & 0xFFF) << 10 | 1 << 5 | 1)
        ops.append(0xD2800002 | len(msg) << 5)
        call(got)
        ops.append(0xD28000E0)
        call(got + 8)
        c = b"".join(struct.pack("<I", x) for x in ops)
        cpu, sub = 0x0100000C, 0
    bind = b"\x11"                                   # library 1
    for i, sym in enumerate(("_write", "_exit")):
        bind += b"\x40" + sym.encode() + b"\0" + b"\x51"
        bind += b"\x72" + uleb(8 * i) + b"\x90"      # segment 2, offset, bind
    bind = pad(bind + b"\0", 8)
    link_off = 2 * PAGE
    strs = pad(b" \0", 8)
    link = bind + strs
    sig_off = link_off + len(pad(link, 16))
    link = pad(link, 16)
    ident = "probe"
    n = (sig_off + 4095) // 4096
    sig_len = 20 + 88 + len(ident) + 1 + 32 * n
    link_size = len(link) + (sig_len if signed else 0)
    cmds = [
        segment("__PAGEZERO", 0, BASE, 0, 0, 0),
        segment("__TEXT", BASE, PAGE, 0, PAGE, 5,
                [("__text", code_va, len(c), code_off, 4, 0x80000400),
                 ("__const", msg_va, len(msg), msg_off, 3, 0)]),
        segment("__DATA", BASE + PAGE, PAGE, PAGE, PAGE, 3, [("__data", got, 16, PAGE, 3, 0)]),
        segment("__LINKEDIT", BASE + 2 * PAGE, PAGE, link_off, link_size, 1),
        cmd(0x80000022, struct.pack("<10I", 0, 0, link_off, len(bind), 0, 0, 0, 0, 0, 0)),
        cmd(0x2, struct.pack("<4I", link_off + len(bind), 0, link_off + len(bind), len(strs))),
        cmd(0xB, struct.pack("<18I", *[0] * 18)),
        cmd(0xE, struct.pack("<I", 12) + b"/usr/lib/dyld\0"),
        cmd(0x1B, hashlib.sha256(c + msg).digest()[:16]),
        cmd(0x32, struct.pack("<4I", 1, 11 << 16, 11 << 16, 0)),
        cmd(0x80000028, struct.pack("<QQ", code_off, 0)),
        cmd(0xC, struct.pack("<4I", 24, 0, 0x10000, 0x10000) + b"/usr/lib/libSystem.B.dylib\0"),
    ]
    if signed:
        cmds.append(cmd(0x1D, struct.pack("<II", sig_off, sig_len)))
    body = b"".join(cmds)
    out = struct.pack("<8I", 0xFEEDFACF, cpu, sub, 2, len(cmds), len(body), 0x200085, 0) + body
    assert len(out) <= code_off
    out = out.ljust(code_off, b"\0") + c
    out = out.ljust(msg_off, b"\0") + msg
    out = out.ljust(link_off, b"\0") + link
    assert len(out) == sig_off
    if signed:
        s = sign(out, ident)
        assert len(s) == sig_len
        out += s
    return out


if __name__ == "__main__":
    with open(sys.argv[2], "wb") as fh:
        fh.write(build(sys.argv[1], "--no-sign" not in sys.argv))
