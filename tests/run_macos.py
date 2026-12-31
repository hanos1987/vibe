#!/usr/bin/env python3
"""VIBE test runner for --target=macos-x64 and --target=macos-arm64.

  python3 tests/run_macos.py                         with bin/vibec, on a Mac
  python3 tests/run_macos.py --target macos-arm64    programs for Apple chips
  python3 tests/run_macos.py --vibec <file> -j 4     another compiler, 4 tests at a time
  python3 tests/run_macos.py t11_sys w3_threads      only these tests
  python3 tests/run_macos.py --keep <folder>         put the built programs in <folder>
  python3 tests/run_macos.py --with <program>        start every built program through <program>

It builds every tests/t*.vibe, tests/macos_layer.vibe, tests/macos/m*.vibe, tests/arm64/*.vibe and
tests/windows/w*.vibe for the target, macos-x64 when none is named, runs the program, and compares its text and exit
status with the comments at the top of the test, as tests/run.py does. Each tests/err/*.vibe must
fail to compile with the message it names.

A Mac with an Apple chip runs the programs for Intel Macs through Rosetta. The compiler may be
the Mac one or, with --with, one for the system the tests run on. The tests named in
tests/macos_unsupported.txt are reported as SKIP with their reason; each line there is
`name  reason`, or `name@macos-arm64  reason` for one target only, and lines starting with # are
comments.

The built programs stay where they were made, and the last lines say where.
"""

import argparse
import os
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LIMIT = 120


def expectations(path):
    out, code, err = [], 0, None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            s = line.strip()
            if not s.startswith(";"):
                if s:
                    break
                continue
            s = s[1:].strip()
            if s.startswith("out:"):
                out.append(s[4:].strip())
            elif s.startswith("exit:"):
                code = int(s[5:].strip())
            elif s.startswith("err:"):
                err = s[4:].strip()
    return out, code, err


def unsupported(target):
    out = {}
    with open(os.path.join(HERE, "macos_unsupported.txt"), encoding="utf-8") as fh:
        for line in fh:
            if line.strip() and not line.lstrip().startswith("#"):
                parts = line.split(None, 1)
                name, _, only = parts[0].partition("@")
                if only in ("", target):
                    out[name] = parts[1].strip() if len(parts) > 1 else "no reason given"
    return out


def call(cmd):
    """Run cmd; its exit status (None when it took too long) and what it wrote."""
    env = dict(os.environ)
    env.setdefault("VIBE_LIB", os.path.join(ROOT, "vibelang", "stdlib"))
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=env, start_new_session=True)
    try:
        out, err = p.communicate(timeout=LIMIT)
        code = p.returncode
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        out, err = p.communicate()
        code = None
    return code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def build(vibec, src, exe, target):
    return call([vibec, src, "-o", exe, "--target=" + target])


def run_ok(vibec, src, exe, first, target):
    want, want_code, _ = expectations(src)
    code, _, err = build(vibec, src, exe, target)
    if code != 0:
        return "compile failed:\n" + err.strip()
    code, out, err = call(first + [exe])
    if code is None:
        return "stopped after %d s\n  got: %r" % (LIMIT, out[-300:])
    got = [x for x in out.split("\n") if x != ""]
    tail = "\n  stderr: " + err.strip() if err.strip() else ""
    if got != want:
        lines = ["  line %d  want: %r  got: %r" % (k + 1, a, b) for k, (a, b) in
                 enumerate(zip(want + ["(nothing)"] * len(got), got + ["(nothing)"] * len(want)))
                 if a != b]
        if len(lines) > 20:
            lines[20:] = ["  and %d more" % (len(lines) - 20)]
        return "stdout mismatch, exit %d\n%s%s" % (code, "\n".join(lines), tail)
    if code != want_code:
        return "exit %d, want %d%s" % (code, want_code, tail)
    return None


def run_err(vibec, src, exe, first, target):
    _, _, want = expectations(src)
    code, _, err = build(vibec, src, exe, target)
    if code == 0:
        return "expected a compile error, but it compiled"
    if want and want.lower() not in err.lower():
        return "wrong diagnostic\n  want substring: %r\n  got: %s" % (want, err.strip())
    return None


def main():
    # started in the background by a script, this program ignores Ctrl-C, and its tests would too
    if signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
    ap = argparse.ArgumentParser(description="VIBE tests for macOS programs")
    ap.add_argument("names", nargs="*")
    ap.add_argument("--vibec", default=os.path.join(ROOT, "bin", "vibec"))
    ap.add_argument("-j", type=int, default=2)
    ap.add_argument("--target", default="macos-x64", choices=["macos-x64", "macos-arm64"])
    ap.add_argument("--keep")
    ap.add_argument("--with", dest="first")
    a = ap.parse_args()
    vibec = os.path.abspath(a.vibec)
    if not os.path.isfile(vibec):
        sys.exit("tests/run_macos.py: there is no compiler at " + vibec)
    if sys.platform != "darwin" and not a.first:
        sys.exit("tests/run_macos.py: the programs run on a Mac only")
    first = [os.path.abspath(a.first)] if a.first else []

    skip = unsupported(a.target)
    jobs, skipped = [], []

    def add(name, how, src):
        base = os.path.basename(src)[:-5]
        if a.names and base not in a.names and name not in a.names:
            return
        if base in skip:
            skipped.append(name)
            print("SKIP %s  %s" % (name, skip[base]))
        else:
            jobs.append((name, how, src))

    def files(folder, start=""):
        full = os.path.join(HERE, folder)
        return [os.path.join(full, f) for f in sorted(os.listdir(full))
                if f.endswith(".vibe") and f.startswith(start)]

    for src in files("", "t") + files("", "macos_") + files("macos", "m") + files("arm64") + files("windows", "w"):
        add(os.path.basename(src), run_ok, src)
    for src in files("err"):
        add("err/" + os.path.basename(src), run_err, src)

    work = os.path.abspath(a.keep) if a.keep else tempfile.mkdtemp(prefix="vibe-macos-")
    os.makedirs(work, exist_ok=True)

    def one(job):
        name, how, src = job
        try:
            return name, how(vibec, src, os.path.join(work, name.replace("/", "_")[:-5]), first, a.target)
        except Exception as e:  # a broken test must not hide the others
            return name, "%s: %s" % (type(e).__name__, e)

    failed = 0
    with ThreadPoolExecutor(max(1, a.j)) as pool:
        for name, why in pool.map(one, jobs):
            print(("PASS " + name) if why is None else
                  ("FAIL " + name + "\n    " + why.replace("\n", "\n    ")), flush=True)
            failed += why is not None
    print("\n%d passed, %d failed, %d skipped --target=%s" %
          (len(jobs) - failed, failed, len(skipped), a.target))
    print("compiler: " + vibec)
    print("programs: " + work)
    return 1 if failed or not jobs else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
