#!/usr/bin/env python3
"""Division and remainder by constants and variables of every integer type; the right answers come from Python.

  python3 tests/fuzz_div.py FIRST COUNT [path to vibec]

Each seed is a program of 40 functions, each with its own divisor (small, around a power of two, or of any size, either
sign) and its own shape. Each runs over 40 numbers around the edges of its type and prints one hash. It is built at the
default level, with -O0, and every fourth one through C and for wasm. The smallest
number of a signed type divided by -1 is that number again and leaves 0 (SPEC.md section 5).
"""
import os, random, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIRST, COUNT = int(sys.argv[1]), int(sys.argv[2])
VIBEC = sys.argv[3] if len(sys.argv) > 3 else os.path.join(ROOT, "bin", "vibec")
TYPES = {"s8": (8, 1), "s16": (16, 1), "s32": (32, 1), "s64": (64, 1), "u8": (8, 0), "u16": (16, 0), "u32": (32, 0), "u64": (64, 0)}


def wrap(v, t):
    bits, signed = TYPES[t]
    v &= (1 << bits) - 1
    return v - (1 << bits) if signed and v >> (bits - 1) else v


def div(a, b):
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def lit(v, t):
    if v == -2**63:
        return "(-9223372036854775807 - 1)"
    return "%s(%d)" % (t, v) if v >= 0 else "%s(0 - %d)" % (t, -v)


def number(r, t):
    bits, signed = TYPES[t]
    q = r.random()
    if q < 0.3:
        v = r.randint(0, 20)
    elif q < 0.75:
        v = (1 << r.randint(0, bits)) + r.choice([-2, -1, -1, 0, 0, 1, 1, 2])
    else:
        v = r.getrandbits(r.randint(1, bits))
    return wrap(-v if r.random() < 0.4 else v, t)


# each shape: the text of the value, and how Python works it out from x, the divisors c and e, and k (a factor or a sum)
def shapes(t):
    w = lambda v: wrap(v, t)
    q = lambda a, b: w(div(a, b))
    m = lambda a, b: w(a - div(a, b) * b)
    return [
        ("x / C", lambda x, c, e, k: q(x, c)),
        ("x % C", lambda x, c, e, k: m(x, c)),
        ("(x / C) * C", lambda x, c, e, k: w(q(x, c) * c)),
        ("(x / C) + (x % C)", lambda x, c, e, k: w(q(x, c) + m(x, c))),
        ("x - ((x / C) * C)", lambda x, c, e, k: w(x - w(q(x, c) * c))),
        ("(x % C) == D0", lambda x, c, e, k: int(m(x, c) == 0)),
        ("(x % C) != D0", lambda x, c, e, k: int(m(x, c) != 0)),
        ("(x / C) > K", lambda x, c, e, k: int(q(x, c) > k)),
        ("(x * K) / C", lambda x, c, e, k: q(w(x * k), c)),
        ("(x + K) / C", lambda x, c, e, k: q(w(x + k), c)),
        ("(x - K) % C", lambda x, c, e, k: m(w(x - k), c)),
        ("(x / C) / E", lambda x, c, e, k: q(q(x, c), e)),
        ("(x % C) % E", lambda x, c, e, k: m(m(x, c), e)),
        ("(x / C) - (x / E)", lambda x, c, e, k: w(q(x, c) - q(x, e))),
        ("K / C", lambda x, c, e, k: q(k, c)),
        ("K % C", lambda x, c, e, k: m(k, c)),
    ]


def prog(seed):
    r = random.Random(seed)
    out, want, calls = ['<<"std.vibe"'], [], []
    for f in range(40):
        t = r.choice(list(TYPES))
        text, value = r.choice(shapes(t))
        c, e, k = 0, 0, number(r, t)
        while c == 0:
            c = number(r, t)
        while e == 0:
            e = number(r, t)
        xs = [number(r, t) for _ in range(40)]
        lo = -(1 << (TYPES[t][0] - 1))
        if TYPES[t][1] and r.random() < 0.3:
            # the smallest number and its neighbor divided by -1: the number itself, and no remainder
            c = -1
            xs[:2] = [lo, lo + 1]
        by_var = r.random() < 0.3
        for name, v in (("C", c), ("E", e), ("K", k), ("D0", 0)):
            text = text.replace(name, "d" if name == "C" and by_var else lit(v, t))
        out += ["@ fn%d (v *s64, n s64, d %s) s64 {" % (f, t), "  $~ h s64 = 1", "  * i 0 n {", "    $ x %s = %s(v[i])" % (t, t),
                "    h = (h * 31) + s64(%s)" % text, "  }", "  ^ h", "}"]
        calls += ["  $ a%d [%d]s64 = [%s]" % (f, len(xs), ", ".join(lit(wrap(x, "s64"), "s64") for x in xs)),
                  "  pnl(fn%d(&a%d[0], %d, %s))" % (f, f, len(xs), lit(c, t))]
        h = 1
        for x in xs:
            h = wrap(h * 31 + value(x, c, e, k), "s64")
        want.append(str(h))
    return "\n".join(out + ["@! () s64 {"] + calls + ["  ^ 0", "}", ""]), want


def go(src, out, *flags):
    p = subprocess.run([VIBEC, src, "-o", out, *flags], capture_output=True, text=True, timeout=120)
    if p.returncode:
        return "does not build: " + p.stderr[:200]
    cmd = ["node", os.path.join(ROOT, "tools", "wasmrun.mjs"), out] if "--target=wasm" in flags else [out]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    return p.stdout.split() if p.returncode == 0 else "exit code %d" % p.returncode


bad = 0
with tempfile.TemporaryDirectory() as T:
    for seed in range(FIRST, FIRST + COUNT):
        text, want = prog(seed)
        src = os.path.join(T, "p.vibe")
        with open(src, "w") as fh:
            fh.write(text)
        for flags in [("-O0",), (), ("--backend=c",), ("--target=wasm",)][: 4 if seed % 4 == 0 else 2]:
            got = go(src, T + "/p.out", *flags)
            if got != want:
                bad += 1
                fd, kept = tempfile.mkstemp(suffix=".vibe", prefix="div%d-" % seed)
                with os.fdopen(fd, "w") as fh:
                    fh.write(text)
                where = got if isinstance(got, str) else ["fn%d" % i for i in range(len(want)) if got[i:i + 1] != want[i:i + 1]]
                print("seed", seed, "wrong", *flags, where, kept, flush=True)
print("done", COUNT, "programs, bad=", bad)
