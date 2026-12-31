#!/usr/bin/env python3
"""Random loops whose steps, factors and offsets lie around 2^31 and 2^32: every build must print the same.

  python3 tests/fuzz_steps.py FIRST COUNT [path to vibec]

An x86-64 instruction holds a number of 32 bits. A pass that makes a running total of a product, or an address of an
index, has to notice when its number is longer. Each program has 12 functions with one loop each: counters that go up or
down by such a number, products of a counter with a small or a large factor, sums of them, and addresses of elements
far outside any array, which are only subtracted and never read. The default level must print what -O0 prints.
"""
import os, random, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIRST, COUNT = int(sys.argv[1]), int(sys.argv[2])
VIBEC = sys.argv[3] if len(sys.argv) > 3 else os.path.join(ROOT, "bin", "vibec")
EDGE = [2**31 - 1, 2**31, -2**31, -2**31 - 1, 2**32 - 1, 2**32, 2**30, 2**29, 2**28, -2**30, -2**29, 2**31 + 1, 2**33]
FEW = [1, 1, 1, 2, 3, 4, 5, 7, 8, 9, -1, -2, -3, 16, 24, 100, 306783378, 16666667, 429496730, 268435456]
FNS = 12


def num(r):
    x = r.random()
    if x < 0.35:
        return r.choice(EDGE)
    if x < 0.5:
        return r.choice(EDGE) // r.choice([3, 5, 7, 8, 9, -7]) + r.choice([-1, 0, 1])
    return r.choice(FEW)


def lit(n):
    return str(n) if n >= 0 else "(0 - %d)" % -n


def fn(r, k):
    ty = r.choice(["s64", "s64", "s64", "s64", "u64", "s32", "u32"])
    small = ty in ("s32", "u32")
    if ty in ("u64", "u32"):
        n = lambda: abs(num(r)) % (2**32 if small else 2**63)
    elif small:
        n = lambda: max(-2**31 + 1, min(2**31 - 1, num(r)))
    else:
        n = lambda: num(r)
    el = r.choice(["u8", "s16", "s32", "s64"])
    step, start = n(), r.choice([0, 0, 1, 5, n()])
    out = ["@ f%d (n s64, w %s, p *%s) u64 {" % (k, ty, el), "  $~ v %s = %s" % (ty, lit(start)), "  $~ s %s = 0" % ty, "  $~ h u64 = 0"]
    own = r.random() < 0.3
    out.append("  * i 0 n {")
    body = []
    if own:
        body.append("    v = %s(i) * %s" % (ty, lit(n())))
    else:
        body.append("    v %s %s" % (r.choice(["+=", "+=", "-="]), lit(step)))
    for _ in range(r.randint(1, 4)):
        x = r.random()
        if x < 0.45:
            body.append("    s += %s" % r.choice(["%s * v", "v * %s", "(v * %s) + w", "(v + w) * %s", "(v * %s) - v"]) % lit(n()))
        elif x < 0.6:
            body.append("    s = (s ^ (v * %s)) + %s" % (lit(n()), lit(n())))
        elif x < 0.9 and not small:
            body.append("    h = (h * 31) + u64(&p[%s])" % r.choice(["v", "v + %s" % lit(n()), "v * %s" % lit(r.choice(FEW)), "s64(i) * %s" % lit(n())]).replace("v", "s64(v)"))
        else:
            body.append("    h = (h * 31) + u64(%s)" % r.choice(["v", "s", "v * w"]))
    if r.random() < 0.5 and not own:
        body.append(body.pop(0))
    out += body + ["  }", "  ^ (h * 31) + (u64(s) ^ u64(v))", "}"]
    w = r.choice([0, 1, 3, 7, 1000])
    call = "  * n 0 7 {\n    \\print(\"%d {} {}\\n\", n, f%d(n, %d, *%s(4096)))\n  }\n" % (k, k, w, el)
    return "\n".join(out) + "\n", call


def program(seed):
    r = random.Random(seed)
    made = [fn(r, k) for k in range(FNS)]
    return "<<\"heap.vibe\"\n" + "".join(m[0] for m in made) + "@! () s64 {\n" + "".join(m[1] for m in made) + "  ^ 0\n}\n"


def main():
    bad = 0
    with tempfile.TemporaryDirectory(prefix="fuzz_steps") as d:
        for seed in range(FIRST, FIRST + COUNT):
            src, exe = os.path.join(d, "p.vibe"), os.path.join(d, "p")
            with open(src, "w") as fh:
                fh.write(program(seed))
            want = None
            for flags in [["-O0"], []] + ([["--backend=c"]] if seed % 5 == 0 else []):
                c = subprocess.run([VIBEC, src, "-o", exe] + flags, capture_output=True, text=True)
                if c.returncode:
                    print("seed %d %s: does not build\n%s" % (seed, flags, c.stderr[:600]))
                    bad += 1
                    break
                p = subprocess.run([exe], capture_output=True, text=True, timeout=20)
                got = (p.returncode, p.stdout)
                if want is None:
                    want = got
                elif got != want:
                    a, b = want[1].split("\n"), got[1].split("\n")
                    print("seed %d %s: differs in functions %s (exit %s, %s)" % (seed, flags, sorted({int(x.split()[0]) for x, y in zip(a, b) if x != y}), want[0], got[0]))
                    bad += 1
    print("fuzz_steps: %d programs, bad= %d" % (COUNT, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
