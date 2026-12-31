"""--check: every form of a bad array index and of a division by zero stops the program with the file and the
line, at the default level, at -O0 and through C; the same forms with a good value do not.

    python3 tests/test_check.py [path to vibec]
"""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIBEC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "bin", "vibec")

HEAD = """<<"std.vibe"
%P { k s64, a [4]s64 }
$~ g [4]s64
$~ gp %P
$~ gg [3][4]u8
$~ num s64 = NUM
@ at (i s64) s64 {
  $~ t [4]s64
  t[0] = 5
  ^ t[i]
}
@! () s64 {
  $~ a [4]s64
  $~ p %P
  $~ s s64 = 0
  a[1] = 1
"""
TAIL = """
  printiln(s)
  println("end")
  ^ 0
}
"""
# the statement that must stop (it is on line 17), a good value of num, the bad ones
IDX = (3, [4, -1, 5000000000, -9223372036854775808])
CASES = [
    ("s = a[num]", IDX), ("a[num] = 7", IDX), ("a[num] += 7", IDX), ("$ q *s64 = &a[num]", IDX),
    ("s = g[num]", IDX), ("g[num] = 7", IDX), ("s = p.a[num]", IDX), ("gp.a[num] = 7", IDX),
    ("s = s64(gg[1][num])", IDX), ("s = s64(gg[num][1])", (2, [3, 4, -1])), ("gg[num][3] = 1", (2, [3, -1])),
    ("s = a[num + 1]", (2, [3, -2])), ("s = a[u64(num)]", IDX), ("s = a[u8(num)]", (3, [4, 255])),
    ("s = a[s32(num)]", (3, [4, -1])),
    ("s = 7 / num", (2, [0])), ("s = 7 % num", (2, [0])), ("s /= num", (2, [0])), ("s %= num", (2, [0])),
    ("s = s64(u32(7) / u32(num))", (2, [0])), ("s = s64(u8(7) % u8(num))", (2, [0, 256])),
    ("s = s64(u64(7) / u64(num))", (2, [0])), ("s = 7 / (num - 5)", (2, [5])), ("7 / num", (2, [0])),
    ("$ unused = 7 / num", (2, [0])), ("$ unused = a[num]", IDX),
]


def run(job):
    n, (text, (good, bads)), flags, tmp = job
    out = []
    for i, num in enumerate([good] + bads):
        src = os.path.join(tmp, "c%d_%d_%s.vibe" % (n, i, flags[-1:] and flags[0].strip("-=")))
        with open(src, "w") as fh:
            fh.write(HEAD.replace("NUM", str(num)) + "  " + text + TAIL)
        exe = src[:-5]
        c = subprocess.run([VIBEC, src, "--check", "-o", exe] + flags, capture_output=True, text=True)
        if c.returncode:
            return ["%s %s: %s" % (text, flags, c.stderr.strip()[:200])]
        r = subprocess.run([exe], capture_output=True, text=True)
        os.unlink(exe)
        said = "%s:17" % os.path.basename(src) in r.stderr
        if i == 0:
            ok = r.returncode == 0 and r.stdout.endswith("end\n") and not said
        else:
            ok = r.returncode != 0 and "end" not in r.stdout and said
        if not ok:
            out.append("%s, num = %d %s: exit %d, %r %r" % (text, num, flags, r.returncode, r.stdout[-30:], r.stderr[:120]))
    return out


def main():
    with tempfile.TemporaryDirectory() as tmp:
        jobs = [(n, c, f, tmp) for f in ([], ["-O0"], ["--backend=c"]) for n, c in enumerate(CASES)]
        bad = [line for job in jobs for line in run(job)]
    for line in bad:
        print(line)
    print("%d statements, 3 ways to build, bad= %d" % (len(CASES), len(bad)))
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
