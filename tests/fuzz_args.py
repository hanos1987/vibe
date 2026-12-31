#!/usr/bin/env python3
"""Random function signatures and vector signs: every argument must arrive whole, wherever it is passed.

  python3 tests/fuzz_args.py FIRST COUNT [path to vibec] [more options of vibec]

Each seed is a program of 24 functions with 1 to 26 parameters, integers, floats and 128-bit vectors mixed, so many
are passed on the stack. Each calls itself twice, so the calls stay calls. The expected numbers come from Python and
are exact, so a fault that every backend has shows too. Then 16 vectors of random bits, zeros and NaNs among them, are
negated: only the sign bits may change. Each program runs at the default level and with -O0. A program that differs is
kept, and its path printed.
"""
import os, random, struct, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIRST, COUNT = int(sys.argv[1]), int(sys.argv[2])
VIBEC = sys.argv[3] if len(sys.argv) > 3 else os.path.join(ROOT, "bin", "vibec")
MORE = sys.argv[4:]
KINDS = ["s64", "u8", "f64", "f32", "f64x2", "f32x4", "s32x4"]
LANES = {"f64x2": 2, "f32x4": 4, "s32x4": 4}
HELP = """<<"heap.vibe"
@ mk_f64x2 (a f64, b f64) f64x2 {
  $~ m [2]f64
  m[0] = a
  m[1] = b
  ^ *f64x2(&m[0])'
}
@ mk_f32x4 (a f32, b f32, c f32, d f32) f32x4 {
  $~ m [4]f32
  m[0] = a
  m[1] = b
  m[2] = c
  m[3] = d
  ^ *f32x4(&m[0])'
}
@ mk_s32x4 (a s32, b s32, c s32, d s32) s32x4 {
  $~ m [4]s32
  m[0] = a
  m[1] = b
  m[2] = c
  m[3] = d
  ^ *s32x4(&m[0])'
}
"""


def bits(x):
    return "%x" % struct.unpack("<Q", struct.pack("<d", x))[0]


def lit(kind, vals):
    if kind in LANES:
        return "mk_%s(%s)" % (kind, ", ".join(map(repr, vals)))
    return repr(vals[0])


def program(seed):
    r = random.Random(seed)
    src, main, want = [HELP], [], []
    for k in range(24):
        lean = r.choice(KINDS)               # most programs have one kind that fills its registers
        ps = [r.choice(KINDS + [lean] * 6) for _ in range(r.randint(1, 26))]
        terms, total, args = [], 0.0, []
        for i, t in enumerate(ps):
            whole = t in ("s64", "u8", "s32x4")
            vals = [r.randint(0, 99) if whole else r.randint(-99, 99) / 4 for _ in range(LANES.get(t, 1))]
            args.append(lit(t, vals))
            for j, x in enumerate(vals):
                w = r.randint(1, 64) / 8
                terms.append("(f64(%s) * %r)" % ("\\vget(p%d, %d)" % (i, j) if t in LANES else "p%d" % i, w))
                total += x * w
        n = r.randint(3, 11)
        y = [total, 0.0]
        val = {-1: total, 0: total}
        for q in range(1, n + 1):
            val[q] = (val[q - 1] * 1.5) - val[q - 2]
        same = "".join("p%d, " % i for i in range(len(ps)))
        src.append("@ fn_%d (%sn s64) f64 {" % (k, "".join("p%d %s, " % x for x in enumerate(ps))))
        src.append("  ? n > 0 {\n    $ y f64 = fn_%d(%sn - 1)\n    ^ (y * 1.5) - fn_%d(%sn - 2)\n  }" % (k, same, k, same))
        src.append("  $~ s f64 = 0.0")
        src += ["  s += " + t for t in terms]
        src.append("  ^ s\n}")
        main.append('  println(\\fmt("%d {x}", \\bits(fn_%d(%s%d))))' % (k, k, "".join(a + ", " for a in args), n))
        want.append("%d %s" % (k, bits(val[n])))
    for k in range(16):
        # any bits at all, read and written as integers: zeros, infinities and NaNs (quiet or not) of both signs too
        t, n, w, top = r.choice([("f64x2", 2, 64, 0x7FF), ("f32x4", 4, 32, 0xFF)])
        frac = w - 1 - top.bit_length()
        special = [0, top << frac, (top << frac) | (1 << (frac - 1)), (top << frac) | 1]
        vals = [r.choice(special + [r.getrandbits(w - 1)]) | (r.getrandbits(1) << (w - 1)) for _ in range(n)]
        main.append("  $~ i%d [%d]u%d\n  $~ o%d [%d]u%d" % (k, n, w, k, n, w))
        main += ["  i%d[%d] = 0x%x" % (k, j, x) for j, x in enumerate(vals)]
        main.append("  $ v%d = *%s(&i%d[0])'\n  *%s(&o%d[0])' = -v%d" % (k, t, k, t, k, k))
        for j, x in enumerate(vals):
            main.append('  println(\\fmt("-{x}", u64(o%d[%d])))' % (k, j))
            want.append("-%x" % (x ^ (1 << (w - 1))))
    src.append("@! () s64 {\n" + "\n".join(main) + "\n  ^ 0\n}\n")
    return "\n".join(src), "\n".join(want) + "\n"


d = tempfile.mkdtemp(prefix="fuzz-args-")
exe = os.path.join(d, "a")
bad = 0
for seed in range(FIRST, FIRST + COUNT):
    path = os.path.join(d, "s%d.vibe" % seed)
    text, want = program(seed)
    with open(path, "w") as f:
        f.write(text)
    ok = True
    for level in ([], ["-O0"]):
        c = subprocess.run([VIBEC, path, "-o", exe] + level + MORE, capture_output=True, text=True)
        if c.returncode:
            sys.exit("fuzz_args: %s does not build: %s" % (path, c.stderr[:400]))
        p = subprocess.run([exe], capture_output=True, text=True, timeout=60)
        if p.returncode or p.stdout != want:
            ok = False
            print("differs:", path, " ".join(level))
    bad += not ok
    if ok:
        os.unlink(path)
if os.path.exists(exe):
    os.unlink(exe)
if not bad:
    os.rmdir(d)
print("done", COUNT, "programs, bad=", bad)
sys.exit(bad != 0)
