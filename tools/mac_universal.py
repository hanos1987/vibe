#!/usr/bin/env python3
"""One Mac program for both kinds of Mac, from the one for Intel and the one for Apple chips.

  python3 tools/mac_universal.py INTEL APPLE -o BOTH

The file has both programs whole, with their signatures, behind a table that macOS reads to pick
the right one (a "universal" file; what Apple's lipo -create makes). It needs no Apple tools.
"""

import os
import struct
import sys

CPUS = {0x01000007: ("Intel", 12), 0x0100000C: ("Apple chips", 14)}   # name, and the power of 2 it starts on


def main(argv):
    if len(argv) != 5 or argv[3] != "-o":
        sys.exit(__doc__)
    parts = []
    for path in argv[1:3]:
        with open(path, "rb") as fh:
            data = fh.read()
        magic, cpu, sub = struct.unpack("<III", data[:12])
        if magic != 0xFEEDFACF or cpu not in CPUS:
            sys.exit("mac_universal.py: %s is not a 64-bit Mac program" % path)
        parts.append((cpu, sub, data))
    if parts[0][0] == parts[1][0]:
        sys.exit("mac_universal.py: both programs are for %s" % CPUS[parts[0][0]][0])
    parts.sort()
    table = struct.pack(">II", 0xCAFEBABE, len(parts))
    out = bytearray(8 + 20 * len(parts))
    for cpu, sub, data in parts:
        power = CPUS[cpu][1]
        out += bytes(-len(out) % (1 << power))
        table += struct.pack(">IIIII", cpu, sub, len(out), len(data), power)
        out += data
    out[:len(table)] = table
    with open(argv[4], "wb") as fh:
        fh.write(out)
    os.chmod(argv[4], 0o755)


if __name__ == "__main__":
    main(sys.argv)
