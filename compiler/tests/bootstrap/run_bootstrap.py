#!/usr/bin/env python3
"""S11 bootstrap check: bootstrap/bootstrap.vibe on a copy of the checkout.

The check copies vibelang/, bootstrap/ and compiler/*.vibe into a scratch folder, builds
bootstrap.vibe with the seed (or with --vibec), and then runs it:
  1. the seed chain: it must pass, and the stage 3 hash it prints must equal the hash Python
     computes for the stage 3 file (so the Vibe SHA-256 is checked too);
  2. --python: the seed chain and the Python chain must both pass, and the Python chain's
     stage 3 must equal the seed chain's stage 3;
  3. planted failures on copies: one byte of the seed changed, and a wrong sum file. Each must
     exit 1, and the seed's hash must be the only thing that failed;
  4. a usage error (an unknown flag) exits 2.

  systemd-run --scope -q -p MemoryMax=4G -p CPUQuota=400% -- python3 compiler/tests/bootstrap/run_bootstrap.py [--vibec PATH] [--work DIR] [--keep]

Stdlib only. A full run takes about a minute: three self-builds with the seed, three with the
Python stage 0 chain. Exit 0 when every check passes, 1 when one fails.
"""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc")
SEED = os.path.join(ROOT, "bootstrap", "vibec-seed")


def make_copy(dest):
    # the checkout as it stands (the seed and bootstrap.vibe may not be committed yet)
    os.makedirs(os.path.join(dest, "compiler"))
    shutil.copytree(os.path.join(ROOT, "vibelang"), os.path.join(dest, "vibelang"), ignore=IGNORE)
    shutil.copytree(os.path.join(ROOT, "bootstrap"), os.path.join(dest, "bootstrap"), ignore=IGNORE)
    for name in os.listdir(os.path.join(ROOT, "compiler")):
        if name.endswith(".vibe"):
            shutil.copy2(os.path.join(ROOT, "compiler", name), os.path.join(dest, "compiler", name))
    return dest


def run(argv, copy=None):
    env = dict(os.environ)
    if copy is not None:
        env["VIBE_LIB"] = os.path.join(copy, "vibelang", "stdlib")
    return subprocess.run(argv, capture_output=True, text=True, errors="replace", env=env, timeout=1800)


def sha256_file(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def first_match(pattern, text):
    m = re.search(pattern, text, re.M)
    return m.group(1) if m else None


class Checks:
    def __init__(self):
        self.failed = []

    def check(self, ok, what):
        print(("ok    " if ok else "FAIL  ") + what)
        if not ok:
            self.failed.append(what)


def main(argv):
    ap = argparse.ArgumentParser(description="S11 bootstrap check on a copy of the checkout")
    ap.add_argument("--vibec", default=SEED, help="the compiler that builds bootstrap.vibe (default: the seed)")
    ap.add_argument("--work", default=None, help="scratch folder (default: a new folder under TMPDIR)")
    ap.add_argument("--keep", action="store_true", help="keep the scratch folder")
    args = ap.parse_args(argv)

    work = args.work or tempfile.mkdtemp(prefix="vibe-bootstrap-test-")
    os.makedirs(work, exist_ok=True)
    c = Checks()
    try:
        copy = make_copy(os.path.join(work, "copy"))
        boot = os.path.join(work, "bootstrap")
        r = run([args.vibec, os.path.join(copy, "bootstrap", "bootstrap.vibe"), "-o", boot], copy)
        c.check(r.returncode == 0 and os.path.isfile(boot), "bootstrap.vibe builds with " + os.path.basename(args.vibec))
        if not os.path.isfile(boot):
            print(r.stderr)
            return 1

        seed_hash = sha256_file(os.path.join(copy, "bootstrap", "vibec-seed"))
        with open(os.path.join(copy, "bootstrap", "vibec-seed.sha256")) as f:
            sum_hash = f.read().split()[0]
        c.check(sum_hash == seed_hash, "bootstrap/vibec-seed.sha256 matches the seed file (Python's sha256)")

        chain = os.path.join(work, "chain")
        os.makedirs(chain)
        r = run([boot, "--root", copy, "--work", chain], copy)
        c.check(r.returncode == 0, "seed chain passes (exit %d)" % r.returncode)
        c.check(first_match(r"^seed sha256 ([0-9a-f]{64}) ok$", r.stdout) == seed_hash,
                "bootstrap prints the seed's sha256, the same as Python's")
        printed = first_match(r"^stage 3 \(stage 2\): \d+ bytes, sha256 ([0-9a-f]{64})$", r.stdout)
        c.check(printed is not None and printed == sha256_file(os.path.join(chain, "stage3")),
                "stage 3 hash printed equals Python's sha256 of the stage 3 file")
        c.check("stage 2 == stage 3" in r.stdout and r.stdout.rstrip().splitlines()[-1].startswith("PASS:"),
                "seed chain ends with the PASS line")

        chain_py = os.path.join(work, "chain_py")
        os.makedirs(chain_py)
        r = run([boot, "--root", copy, "--work", chain_py, "--python"], copy)
        c.check(r.returncode == 0, "seed chain and Python chain pass with --python (exit %d)" % r.returncode)
        c.check("python stage 3 == seed stage 3" in r.stdout, "Python chain's stage 3 equals the seed chain's")
        c.check(sha256_file(os.path.join(chain_py, "py-stage3")) == sha256_file(os.path.join(chain_py, "stage3")),
                "py-stage3 and stage3 files are equal (checked from Python)")

        planted = make_copy(os.path.join(work, "planted_seed"))
        seed_file = os.path.join(planted, "bootstrap", "vibec-seed")
        with open(seed_file, "r+b") as f:
            f.seek(5000)
            byte = f.read(1)
            f.seek(5000)
            f.write(bytes([byte[0] ^ 0x01]))
        r = run([boot, "--root", planted, "--work", os.path.join(work, "planted_seed_out")], copy)
        c.check(r.returncode == 1 and "does not match" in r.stdout,
                "a changed seed byte fails with exit 1 (got %d)" % r.returncode)

        planted = make_copy(os.path.join(work, "planted_sum"))
        with open(os.path.join(planted, "bootstrap", "vibec-seed.sha256"), "w") as f:
            f.write("0" * 64 + "  vibec-seed\n")
        os.makedirs(os.path.join(work, "planted_sum_out"))
        r = run([boot, "--root", planted, "--work", os.path.join(work, "planted_sum_out")], copy)
        c.check(r.returncode == 1 and "does not match" in r.stdout,
                "a wrong sum file fails with exit 1 (got %d)" % r.returncode)

        r = run([boot, "--bogus"], copy)
        c.check(r.returncode == 2, "an unknown flag exits 2 (got %d)" % r.returncode)
    finally:
        if args.keep:
            print("kept " + work)
        else:
            shutil.rmtree(work, ignore_errors=True)

    if c.failed:
        print("FAILED: %d check(s)" % len(c.failed))
        return 1
    print("all bootstrap checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
