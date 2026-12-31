#!/usr/bin/env python3
"""Corpus tool for vibec: list the .vibe programs, and hash what the compiler prints.

  python3 tools/corpus.py list
      write compiler/corpus.txt: one line per program, sorted by path:
      <absolute path>[ <extra vibec flags>]
      a file that is not valid UTF-8 is skipped with a note.
      A line may start its flags with VAR=value tokens (e.g. VIBE_PATH=...), which
      are set in the environment of that run only.

  python3 tools/corpus.py hash [--seeds 0-9|0,3] [--modes O,O0,...] [--jobs 4]
                               [--out FILE] [--vibec CMD] [--only SUBSTR]
      for each program x mode x PYTHONHASHSEED, run the compiler in a fresh temp
      dir and hash its exit code, stdout, stderr and output file (if it wrote one).
      --vibec CMD is the compiler command. It defaults to stage 0, the Python
      compiler (python3 bootstrap/stage0/vibec0), so the hashes keep comparing
      against Python after vibec switches to the native compiler. Pass
      --vibec ./vibec to hash the compiler that vibec runs.
      Output lines: <mode> <sha256> <path>. A program x mode whose hash differs
      between seeds prints SEED-DIFF <mode> <path> <seeds that differ> and the
      exit status is 1. When stderr has a Python traceback, only the exit code
      and the traceback's last line are hashed, so line numbers in the compiler
      do not change the hash.

  python3 tools/corpus.py diff A B
      compare two hash files; exit 1 if any line changed, was added or removed.
      Lines starting with # are comments and are skipped.

Progress and summaries go to stderr. Only stdlib is used.
"""

import argparse
import concurrent.futures
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CORPUS = os.path.join(ROOT, "compiler", "corpus.txt")
STAGE0 = os.path.join(ROOT, "bootstrap", "stage0", "vibec0")
VIBEC = "python3 " + shlex.quote(STAGE0)

SEARCH_ROOTS = [ROOT]
SKIP_DIRS = {".git", "node_modules", "__pycache__"}
SKIP_TREES = ["packaging/out"]        # relative to each search root
# tests/incpath/prog.vibe only compiles with its own include folders (see test_incpath.py)
INCPATH_PROG = os.path.join(ROOT, "tests", "incpath", "prog.vibe")
INCPATH_FLAGS = ["-I", os.path.join(ROOT, "tests", "incpath", "lib"), "-I", os.path.join(ROOT, "tests", "incpath", "path")]

# mode name -> (vibec flags, name of the output file the run may write)
MODES = {
    "O": (["-o", "out"], "out"),
    "O0": (["-O0", "-o", "out"], "out"),
    "c": (["--emit-c"], None),
    "wasm": (["--target=wasm", "-o", "out.wasm"], "out.wasm"),
    "wasmO0": (["--target=wasm", "-O0", "-o", "out.wasm"], "out.wasm"),
    "json": (["--json", "-o", "out"], "out"),
    "tokens": (["--dump=tokens"], None),
    "ast": (["--dump=ast"], None),
    "ir0": (["--dump=ir0"], None),
    "ir": (["--dump=ir"], None),
    "irO0": (["--dump=ir", "-O0"], None),
    "ra": (["--dump=ra"], None),
    "raO0": (["--dump=ra", "-O0"], None),
}
MODE_ORDER = list(MODES)
TMP_TOKEN = b"<TMP>"


def find_programs():
    """Every *.vibe under the search roots, with the flags it needs to compile."""
    out = []
    for base in SEARCH_ROOTS:
        for dirpath, dirnames, filenames in os.walk(base):
            rel = os.path.relpath(dirpath, base)
            keep = []
            for d in sorted(dirnames):
                sub = d if rel == "." else os.path.join(rel, d)
                if d in SKIP_DIRS or sub in SKIP_TREES:
                    continue
                keep.append(d)
            dirnames[:] = keep
            for f in sorted(filenames):
                if not f.endswith(".vibe"):
                    continue
                path = os.path.join(dirpath, f)
                if " " in path or "\n" in path:
                    raise SystemExit("corpus: path has a space or newline: %r" % path)
                with open(path, "rb") as fh:
                    raw = fh.read()
                try:
                    raw.decode("utf-8")
                except UnicodeDecodeError as e:
                    sys.stderr.write("corpus: skip %s: not valid UTF-8 (%s)\n" % (path, e))
                    continue
                flags = []
                if path == INCPATH_PROG:
                    flags = list(INCPATH_FLAGS)
                out.append((path, flags))
    out.sort()
    return out


def cmd_list(args):
    progs = find_programs()
    os.makedirs(os.path.dirname(CORPUS), exist_ok=True)
    with open(CORPUS, "w") as fh:
        for path, flags in progs:
            fh.write(path + ("" if not flags else " " + " ".join(flags)) + "\n")
    sys.stderr.write("corpus: %d programs -> %s\n" % (len(progs), CORPUS))
    return 0


def read_corpus(path, only):
    """[(program path, extra flags, env overrides)] from a corpus file."""
    out = []
    with open(path) as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            prog, _, rest = line.partition(" ")
            if only and only not in prog:
                continue
            tokens = shlex.split(rest) if rest else []
            env = {}
            while tokens and "=" in tokens[0] and not tokens[0].startswith("-"):
                k, _, v = tokens.pop(0).partition("=")
                env[k] = v
            out.append((prog, tokens, env))
    return out


def parse_seeds(text):
    seeds = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = part.split("-", 1)
            seeds.extend(range(int(lo), int(hi) + 1))
        else:
            seeds.append(int(part))
    seeds = sorted(set(seeds))
    if not seeds:
        raise SystemExit("corpus: --seeds is empty")
    return seeds


def parse_modes(text):
    modes = [m.strip() for m in text.split(",") if m.strip()]
    for m in modes:
        if m not in MODES:
            raise SystemExit("corpus: unknown mode %r (known: %s)" % (m, ",".join(MODE_ORDER)))
    return sorted(set(modes), key=MODE_ORDER.index)


def part(h, data):
    """Hash one part, length-prefixed so that parts cannot run together."""
    if data is None:
        h.update(b"N" + (0).to_bytes(8, "big"))
        return
    h.update(b"B" + len(data).to_bytes(8, "big"))
    h.update(data)


def run_one(vibec, prog, flags, env_over, mode, seed, timeout, aliases=()):
    """sha256 of one compile. Runs in a fresh temp dir with a fixed output name."""
    mflags, outname = MODES[mode]
    env = dict(os.environ)
    env.pop("VIBE_PATH", None)
    env["VIBE_OLD_COMPILER_TEST"] = "1"
    env.update(env_over)
    env["PYTHONHASHSEED"] = str(seed)
    tmp = tempfile.mkdtemp(prefix="corpus-")
    try:
        cmd = shlex.split(vibec) + [prog] + flags + mflags
        try:
            c = subprocess.run(cmd, cwd=tmp, env=env, capture_output=True, timeout=timeout)
            code = str(c.returncode).encode()
            stdout, stderr = c.stdout, c.stderr
        except subprocess.TimeoutExpired as e:
            code, stdout, stderr = b"timeout", e.stdout or b"", e.stderr or b""
        # the temp dir name is random: hide it so it cannot change the hash
        real = os.path.realpath(tmp)
        stdout = stdout.replace(real.encode(), TMP_TOKEN).replace(tmp.encode(), TMP_TOKEN)
        stderr = stderr.replace(real.encode(), TMP_TOKEN).replace(tmp.encode(), TMP_TOKEN)
        for path, token in aliases:
            stdout = stdout.replace(path, token)
            stderr = stderr.replace(path, token)
        h = hashlib.sha256()
        if b"Traceback (most recent call last)" in stderr:
            # the exit code and the exception line only: the traceback's file and
            # line numbers move with every edit to the compiler
            tail = [x for x in stderr.splitlines() if x.strip()]
            part(h, code)
            part(h, tail[-1] if tail else b"")
            return h.hexdigest()
        data = None
        if outname and os.path.isfile(os.path.join(tmp, outname)):
            with open(os.path.join(tmp, outname), "rb") as fh:
                data = fh.read()
            for path, token in aliases:
                data = data.replace(path, token)
        part(h, code)
        part(h, stdout)
        part(h, stderr)
        part(h, data)
        return h.hexdigest()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cmd_hash(args):
    seeds = parse_seeds(args.seeds)
    modes = parse_modes(args.modes) if args.modes else list(MODE_ORDER)
    progs = read_corpus(args.corpus, args.only)
    tasks = [(p, f, e, m, s) for (p, f, e) in progs for m in modes for s in seeds]
    total = len(tasks)
    sys.stderr.write("corpus: compiler %s\n" % args.vibec)
    sys.stderr.write("corpus: %d programs x %d modes x %d seeds = %d runs, %d jobs\n"
                     % (len(progs), len(modes), len(seeds), total, args.jobs))
    t0 = time.time()
    res = {}
    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futs = {pool.submit(run_one, args.vibec, p, f, e, m, s, args.timeout): (p, m, s)
                for (p, f, e, m, s) in tasks}
        for fut in concurrent.futures.as_completed(futs):
            p, m, s = futs[fut]
            res[(p, m, s)] = fut.result()
            done += 1
            if done % 100 == 0 or done == total:
                sys.stderr.write("corpus: %d/%d runs, %.0fs\n" % (done, total, time.time() - t0))

    lines, bad = [], []
    for p, _, _ in progs:
        for m in modes:
            hs = {s: res[(p, m, s)] for s in seeds}
            base = hs[seeds[0]]
            differ = [s for s in seeds if hs[s] != base]
            if differ:
                bad.append((m, p, differ))
            lines.append("%s %s %s" % (m, base, p))
    lines.sort(key=lambda l: (l.split(" ", 2)[2], MODE_ORDER.index(l.split(" ", 1)[0])))

    text = "".join(l + "\n" for l in lines)
    if args.out:
        with open(args.out, "w") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)
    for m, p, differ in bad:
        sys.stdout.write("SEED-DIFF %s %s %s\n" % (m, p, ",".join(str(s) for s in differ)))
    sys.stderr.write("corpus: %d lines, %d SEED-DIFF, %.0fs\n"
                     % (len(lines), len(bad), time.time() - t0))
    return 1 if bad else 0


def read_hashes(path):
    out = {}
    with open(path) as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            mode, sha, prog = line.split(" ", 2)
            out[(prog, mode)] = sha
    return out


def cmd_diff(args):
    a = read_hashes(args.a)
    b = read_hashes(args.b)
    n = 0
    for key in sorted(set(a) | set(b), key=lambda k: (k[0], MODE_ORDER.index(k[1]) if k[1] in MODE_ORDER else 99)):
        prog, mode = key
        if key not in b:
            sys.stdout.write("removed %s %s %s\n" % (mode, a[key], prog))
        elif key not in a:
            sys.stdout.write("added %s %s %s\n" % (mode, b[key], prog))
        elif a[key] != b[key]:
            sys.stdout.write("changed %s %s -> %s %s\n" % (mode, a[key], b[key], prog))
        else:
            continue
        n += 1
    sys.stderr.write("corpus: %d lines differ\n" % n)
    return 1 if n else 0


def main(argv):
    ap = argparse.ArgumentParser(description="vibec corpus: list, hash, diff")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="write compiler/corpus.txt")
    hp = sub.add_parser("hash", help="hash compiler output per program, mode and seed")
    hp.add_argument("--seeds", default="0,1", help="PYTHONHASHSEED values: 0-9 or 0,3 (default 0,1)")
    hp.add_argument("--modes", default="", help="comma list of modes (default: all)")
    hp.add_argument("--jobs", type=int, default=4)
    hp.add_argument("--out", default="", help="write the hash lines here (default stdout)")
    hp.add_argument("--vibec", default=VIBEC,
                    help="compiler command (default: stage 0, python3 bootstrap/stage0/vibec0; "
                         "--vibec ./vibec for the vibec entry)")
    hp.add_argument("--only", default="", help="only programs whose path has this text")
    hp.add_argument("--corpus", default=CORPUS, help="corpus file (default compiler/corpus.txt)")
    hp.add_argument("--timeout", type=int, default=600, help="seconds per compile")
    dp = sub.add_parser("diff", help="compare two hash files")
    dp.add_argument("a")
    dp.add_argument("b")
    args = ap.parse_args(argv[1:])
    if args.cmd == "list":
        return cmd_list(args)
    if args.cmd == "hash":
        return cmd_hash(args)
    return cmd_diff(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
