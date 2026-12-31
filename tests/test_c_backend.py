#!/usr/bin/env python3
"""The C text of --emit-c, built by hand with gcc at every level: it must print what native code prints.

  python3 tests/test_c_backend.py [path to vibec]

tests/run.py --backend=c only sees the one level that vibec picks. The text has to be right by itself: at -O0
(where the entry block once stood outside the code, and the program ended at once), at -O1 to -O3, with no fixed
load address, and on a processor that can multiply and add in one step.
With clang on PATH, or its path in CLANG, --backend=c is tried through it as well.
Run it under a memory cap, as every compile in this project.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VIBEC = [os.path.abspath(sys.argv.pop(1))] if len(sys.argv) > 1 and "/" in sys.argv[1] else [
    sys.executable, os.path.join(ROOT, "vibec")]

HAND = ["-nostdlib", "-fno-math-errno", "-ffreestanding", "-fno-strict-aliasing", "-fwrapv", "-fno-stack-protector",
        "-mpopcnt", "-w"]
CLANG = os.environ.get("CLANG") or shutil.which("clang")
FIXED = ["-static", "-fno-pie", "-no-pie"]
TESTS = ["t152_c_split_loop", "t153_c_float_sum", "t154_c_lost_store", "t155_c_address_difference"]

# the last thing before the entry block is a table, in the data section
ENTRY = """<<"std.vibe"
$ T [3]s64 = [7, 8, 9]
@! () s64 {
  pn(T[argc()])
  ^ 0
}
"""

# a * b + c is rounded twice in Vibe
FUSED = """<<"std.vibe"
$~ a f64 = 1.1
$~ c f64 = -1.2100000000000002
@! () s64 {
  px(\\bits((a * a) + c))
  ^ 0
}
"""


def want(path):
    with open(path) as fh:
        return [l[6:].strip() for l in fh if l.startswith("; out:")]


@unittest.skipUnless(shutil.which("gcc"), "no gcc")
class CText(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="c-text-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def text(self, path):
        r = subprocess.run(VIBEC + [path, "--emit-c"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        c = os.path.join(self.dir, "p.c")
        with open(c, "w") as fh:
            fh.write(r.stdout)
        return c

    def lines(self, c, flags):
        out = os.path.join(self.dir, "p")
        r = subprocess.run(["gcc"] + HAND + flags + [c, "-o", out], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run([out], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, "exit %d with %s" % (r.returncode, " ".join(flags)))
        return [l.strip() for l in r.stdout.split("\n") if l]

    def write(self, source):
        path = os.path.join(self.dir, "p.vibe")
        with open(path, "w") as fh:
            fh.write(source)
        return path

    def test_entry_block(self):
        c = self.text(self.write(ENTRY))
        for level in ["-O0", "-O3"]:
            with self.subTest(level=level):
                self.assertEqual(self.lines(c, [level] + FIXED), ["8"])

    def test_every_level(self):
        for t in TESTS:
            path = os.path.join(HERE, t + ".vibe")
            c = self.text(path)
            for level in ["-O0", "-O1", "-O2", "-O3"]:
                for where in [FIXED, ["-fpie", "-pie"]]:
                    with self.subTest(test=t, level=level, where=where[-1]):
                        self.assertEqual(self.lines(c, [level] + where), want(path))

    def test_no_fused_multiply_add(self):
        with open("/proc/cpuinfo") as fh:
            if " fma " not in fh.read():
                self.skipTest("this processor has no fma")
        c = self.text(self.write(FUSED))
        self.assertEqual(self.lines(c, ["-O2", "-mfma"] + FIXED), self.lines(c, ["-O2"] + FIXED))

    @unittest.skipUnless(CLANG, "no clang")
    def test_clang(self):
        """vibec once gave clang a flag that only gcc knows, so nothing could be built through it"""
        for t in TESTS:
            with self.subTest(test=t):
                path, out = os.path.join(HERE, t + ".vibe"), os.path.join(self.dir, "q")
                r = subprocess.run(VIBEC + [path, "--backend=c", "-o", out], capture_output=True, text=True,
                                   env=dict(os.environ, VIBE_CC=CLANG))
                self.assertEqual(r.returncode, 0, r.stderr)
                r = subprocess.run([out], capture_output=True, text=True, timeout=20)
                self.assertEqual([l.strip() for l in r.stdout.split("\n") if l], want(path))


if __name__ == "__main__":
    unittest.main()
