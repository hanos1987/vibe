#!/usr/bin/env python3
"""Check VIBE's fparse and fparse_slow against Python's float().

  python3 tools/floatcheck.py --n 1000000                 native -O
  python3 tools/floatcheck.py --n 100000 --backend c      --backend=c
  python3 tools/floatcheck.py --n 100000 --backend O0     -O0

Writes N random literals, plus every float literal found in the files listed in
compiler/corpus.txt, as <literal><TAB><python float() bits as 16 hex digits> lines
to a temp file. Compiles tests/float/check.vibe with vibec and runs it on that file.
It prints the mismatch counts and the time per call. Exit 0 when nothing differs.

Random literals: 50% random digits (1-40 digits, optional point, exponent in
-350..310); 25% near-halfway cases, the exact midpoint between two neighbouring
doubles and that midpoint nudged a little either way; 25% from doubles (repr,
%e with 0-40 digits, and random bit patterns). --seed fixes the random numbers.

The temp folder is the usual one (TMPDIR is honoured). Only the standard library is used.
"""

import argparse
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VIBEC = os.path.join(ROOT, "vibec")
CHECK_SRC = os.path.join(ROOT, "tests", "float", "check.vibe")
CORPUS = os.path.join(ROOT, "compiler", "corpus.txt")
LIT_RE = re.compile(r"[0-9]+\.[0-9]+([eE][+-]?[0-9]+)?|[0-9]+[eE][+-]?[0-9]+")


def bits_of(text):
    return struct.pack(">d", float(text)).hex()


def frac_to_text(f):
    """Exact decimal text of a Fraction whose denominator is 2**a * 5**b."""
    den = f.denominator
    a = b = 0
    while den % 2 == 0:
        den //= 2
        a += 1
    while den % 5 == 0:
        den //= 5
        b += 1
    assert den == 1, "not a finite decimal"
    k = max(a, b)
    scaled = f.numerator * (10 ** k // f.denominator)
    digits = str(abs(scaled)).rjust(k + 1, "0")
    sign = "-" if scaled < 0 else ""
    if k == 0:
        return sign + digits
    return sign + digits[:-k] + "." + digits[-k:]


def rand_double_pos(rng):
    while True:
        bits = rng.getrandbits(63)
        x = struct.unpack(">d", struct.pack(">Q", bits))[0]
        if x == x and x != float("inf") and x > 0.0:
            return x


def random_digits_literal(rng):
    nd = rng.randint(1, 40)
    digits = [str(rng.randint(0, 9)) for _ in range(nd)]
    if digits[0] == "0":
        digits[0] = str(rng.randint(1, 9))
    text = "".join(digits)
    if rng.random() < 0.7:
        point = rng.randint(0, nd)
        text = text[:point] + "." + text[point:]
        if text.startswith("."):
            text = "0" + text
        if text.endswith("."):
            text = text + "0"
    if rng.random() < 0.7:
        e = rng.randint(-350, 310)
        text += rng.choice(["e", "E"]) + ("" if e < 0 else rng.choice(["", "+"])) + str(e)
    if rng.random() < 0.05:
        text = "-" + text
    return text


def near_halfway_literal(rng):
    while True:
        x = rand_double_pos(rng)
        up = struct.unpack(">Q", struct.pack(">d", x))[0] + 1
        if up < 0x7FF0000000000000:
            break
    nx = struct.unpack(">d", struct.pack(">Q", up))[0]
    mid = (Fraction(x) + Fraction(nx)) / 2
    kind = rng.randint(0, 2)
    if kind == 0:
        value = mid
    elif kind == 1:
        value = mid + Fraction(1, 10 ** rng.randint(20, 400))
    else:
        value = mid - Fraction(1, 10 ** rng.randint(20, 400))
    text = frac_to_text(value)
    if "." in text and rng.random() < 0.3:
        # the same value written as digits and a negative exponent
        places = len(text) - text.index(".") - 1
        text = text.replace(".", "") + "e-" + str(places)
    return text


def double_literal(rng):
    kind = rng.randint(0, 2)
    if kind == 0:
        return repr(rand_double_pos(rng))
    if kind == 1:
        return "%.*e" % (rng.randint(0, 40), rand_double_pos(rng))
    return "%.*g" % (rng.randint(1, 40), rand_double_pos(rng))


def random_literals(rng, n):
    for _ in range(n):
        r = rng.random()
        if r < 0.5:
            text = random_digits_literal(rng)
        elif r < 0.75:
            text = near_halfway_literal(rng)
        else:
            text = double_literal(rng)
        yield text


def corpus_literals():
    seen_files = 0
    missing = 0
    found = []
    with open(CORPUS) as fh:
        paths = [line.split()[0] for line in fh if line.strip() and not line.startswith("#")]
    for path in paths:
        try:
            with open(path, "rb") as fh:
                text = fh.read().decode("utf-8", errors="replace")
        except OSError:
            missing += 1
            continue
        seen_files += 1
        found.extend(m.group(0) for m in LIT_RE.finditer(text))
    return found, seen_files, missing


def build_checker(workdir, backend):
    exe = os.path.join(workdir, "floatcheck_bin")
    cmd = [sys.executable, VIBEC, CHECK_SRC, "-o", exe]
    if backend == "c":
        cmd.append("--backend=c")
    elif backend == "O0":
        cmd.append("-O0")
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        raise SystemExit("vibec failed on the checker")
    return exe


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--n", type=int, default=1000000, help="random literals (default 1000000)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--backend", default="native", choices=["native", "c", "O0", "-O0"],
                    help="native -O (default), c (--backend=c) or O0 (-O0)")
    ap.add_argument("--keep", action="store_true", help="keep the temp folder")
    ap.add_argument("--no-corpus", action="store_true", help="skip the corpus literals")
    args = ap.parse_args(argv)
    backend = "O0" if args.backend == "-O0" else args.backend

    workdir = tempfile.mkdtemp(prefix="floatcheck-")
    try:
        t0 = time.time()
        rng = random.Random(args.seed)
        corpus_n = 0
        lines = []
        literals = list(random_literals(rng, args.n))
        if not args.no_corpus:
            found, nfiles, missing = corpus_literals()
            corpus_n = len(found)
            literals.extend(found)
            print("corpus: %d files read, %d missing, %d float literals" % (nfiles, missing, corpus_n))
        in_path = os.path.join(workdir, "literals.tsv")
        with open(in_path, "w") as fh:
            for text in literals:
                fh.write("%s\t%s\n" % (text, bits_of(text)))
        print("literals: %d random + %d corpus, written in %.1fs"
              % (args.n, corpus_n, time.time() - t0))
        exe = build_checker(workdir, backend)
        t1 = time.time()
        r = subprocess.run([exe, in_path], capture_output=True, text=True)
        sys.stdout.write(r.stdout)
        sys.stderr.write(r.stderr)
        print("backend %s, check took %.1fs, exit %d" % (args.backend, time.time() - t1, r.returncode))
        return r.returncode
    finally:
        if args.keep:
            print("kept", workdir)
        else:
            shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
