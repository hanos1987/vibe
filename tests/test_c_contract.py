"""The C back end gives the same float results when it is told to tune for the host (VIBE_CFLAGS=-march=native):
a product and a sum must not be joined into one operation with one rounding.

    python3 tests/test_c_contract.py [path to vibec]
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIBEC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "bin", "vibec")

PROGRAM = """<<"std.vibe"
$~ a f64 = 1.0000000001
$~ b f64 = 0.9999999999
@! () s64 {
  $~ r f64 = (a * b) - 1.0
  $ bits *s64 = *s64(&r)
  printiln(bits')
  ^ 0
}
"""


def result(tmp, args, env):
    src, out = os.path.join(tmp, "p.vibe"), os.path.join(tmp, "p.bin")
    with open(src, "w") as fh:
        fh.write(PROGRAM)
    subprocess.run([VIBEC, src, "-o", out] + args, check=True, env=dict(os.environ, **env))
    return subprocess.run([out], check=True, capture_output=True, text=True).stdout.strip()


def main():
    bad = 0
    with tempfile.TemporaryDirectory() as tmp:
        want = result(tmp, [], {})
        for cc in ("gcc", "clang"):
            if not shutil.which(cc):
                print("%s: not installed, skipped" % cc)
                continue
            got = result(tmp, ["--backend=c"], {"VIBE_CC": cc, "VIBE_CFLAGS": "-march=native"})
            if got != want:
                bad += 1
                print("%s: %s, native %s" % (cc, got, want))
    print("bad= %d" % bad)
    return bad != 0


if __name__ == "__main__":
    sys.exit(main())
