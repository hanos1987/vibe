#!/usr/bin/env python3
"""The deepest nesting the compiler takes on this system, and a little more.

  python3 tests/deep_halving.py [compiler]

The compiler is bin/vibec (bin/vibec.exe on Windows) unless one is named; it must run here and
build for this system. The depth is found by halving, so no number is written down, and printed.
It moves by a level or two from run to run (the system starts the stack at a random place), so
the two checks keep a margin: 8 levels less compiles and gives the right answer, 8 more gives
the message and exit status 1. Exit status 0 when both hold.
"""

import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MARGIN = 8


def brackets(n):
    return "@! () s64 {\n    $~ x s64 = 7\n    ^ " + "(" * n + "x" + ")" * n + "\n}\n"


def main():
    name = "vibec.exe" if os.name == "nt" else "vibec"
    vibec = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "bin", name)
    more = {"ignore_cleanup_errors": True} if sys.version_info >= (3, 10) else {}
    with tempfile.TemporaryDirectory(prefix="vibe-deep-", **more) as tmp:
        src = os.path.join(tmp, "a.vibe")
        out = os.path.join(tmp, "a.exe" if os.name == "nt" else "a.out")

        def compile_at(n):
            nonlocal out
            with open(src, "w") as f:
                f.write(brackets(n))
            try:
                os.remove(out)
            except FileNotFoundError:
                pass
            except PermissionError:
                # on Windows something may still look at the program that has just been written
                out = os.path.join(tmp, "a%d.exe" % n)
            r = subprocess.run([vibec, src, "-o", out], capture_output=True, text=True,
                               errors="replace", timeout=300)
            if r.returncode != 0 and not (r.returncode == 1 and "nested too deep" in r.stderr):
                sys.exit("FAIL at %d: exit status %d: %s" % (n, r.returncode, r.stderr[:300]))
            if r.returncode == 0 and not os.path.exists(out):
                # a crash can end with status 0 (wine does that)
                sys.exit("FAIL at %d: exit status 0 and no program" % n)
            return r.returncode == 0

        good, bad = 1, 64
        if not compile_at(good):
            sys.exit("FAIL: one level does not compile")
        while compile_at(bad):
            good, bad = bad, bad * 2
            if bad > 1000000:
                sys.exit("FAIL: no depth is too deep")
        while bad - good > 1:
            mid = (good + bad) // 2
            if compile_at(mid):
                good = mid
            else:
                bad = mid
        print("deepest found: %d levels" % good)
        under, over = good - MARGIN, good + MARGIN
        if under < 1 or not compile_at(under):
            sys.exit("FAIL: %d levels do not compile" % under)
        status = subprocess.run([out], capture_output=True, timeout=60).returncode
        if status != 7:
            sys.exit("FAIL: the program %d deep gives %d, not 7" % (under, status))
        if compile_at(over):
            sys.exit("FAIL: %d levels compile" % over)
        print("ok: %d levels compile and run, %d are nested too deep" % (under, over))


if __name__ == "__main__":
    main()
