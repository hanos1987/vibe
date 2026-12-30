#!/usr/bin/env python3
"""VIBE test runner for --target=windows.

  python tests/run_windows.py                        with bin/vibec.exe (Windows) or bin/vibec
  python tests/run_windows.py --vibec <file> -j 4    another compiler, 4 tests at a time
  python tests/run_windows.py t11_sys w1_files       only these tests
  python tests/run_windows.py --keep <folder>        leave the built programs in <folder>

It builds every tests/t*.vibe and tests/windows/*.vibe with --target=windows, runs the program,
and compares its text and exit status with the comments at the top of the test, as tests/run.py
does. Each tests/err/*.vibe must fail to compile with the message it names. A few programs are
built once more from a copy with Windows line endings (crlf/NAME).

It also checks that stdlib/windows/fs.vibe still has the same text as stdlib/fs.vibe, except
for the parts that are different on purpose.

On Windows the programs run as they are; anywhere else through wine, with VIBE_TEST_WINE=1 set,
so that a test can leave out what Wine does not do. The compiler may be a Linux program or an
.exe. The tests named in tests/windows_unsupported.txt are reported as SKIP
with their reason; each line there is `name  reason`, and lines starting with # are comments.
"""

import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WINDOWS = os.name == "nt"
CRLF = ("t09_spec", "t32_fmt", "w1_files")
# the Microsoft C library writes \r\n for \n, so these tests may
C_TEXT = ("t20_ffi",)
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


def unsupported():
    out = {}
    with open(os.path.join(HERE, "windows_unsupported.txt"), encoding="utf-8") as fh:
        for line in fh:
            if line.strip() and not line.lstrip().startswith("#"):
                parts = line.split(None, 1)
                out[parts[0]] = parts[1].strip() if len(parts) > 1 else "no reason given"
    return out


def call(cmd):
    """Run cmd; its exit status (None when it took too long) and what it wrote."""
    env = dict(os.environ)
    if cmd[0].lower().endswith(".exe") and not WINDOWS:
        cmd = ["wine"] + cmd
        env["VIBE_TEST_WINE"] = "1"
    env.setdefault("VIBE_LIB", os.path.join(ROOT, "vibelang", "stdlib"))
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=env, start_new_session=not WINDOWS)
    try:
        out, err = p.communicate(timeout=LIMIT)
        code = p.returncode
    except subprocess.TimeoutExpired:
        if WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        else:
            os.killpg(p.pid, signal.SIGKILL)
        out, err = p.communicate()
        code = None
    return code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def build(vibec, src, exe):
    return call([vibec, src, "-o", exe, "--target=windows"])


def run_ok(vibec, src, exe, expect_from=None):
    want, want_code, _ = expectations(expect_from or src)
    code, _, err = build(vibec, src, exe)
    if code != 0:
        return "compile failed:\n" + err.strip()
    code, out, err = call([exe])
    if code is None:
        return "stopped after %d s\n  got: %r" % (LIMIT, out[-300:])
    if os.path.basename(src)[:-5] in C_TEXT:
        out = out.replace("\r\n", "\n")
    got = [x for x in out.split("\n") if x != ""]
    tail = "\n  stderr: " + err.strip() if err.strip() else ""
    if got != want:
        return "stdout mismatch\n  want: %r\n  got:  %r%s" % (want, got, tail)
    if code != want_code:
        return "exit %d, want %d%s" % (code, want_code, tail)
    return None


def run_crlf(vibec, src, exe):
    copy = exe[:-4] + ".vibe"
    with open(src, "rb") as fh:
        text = fh.read().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    with open(copy, "wb") as fh:
        fh.write(text)
    return run_ok(vibec, copy, exe, src)


def run_err(vibec, src, exe):
    _, _, want = expectations(src)
    code, _, err = build(vibec, src, exe)
    if code == 0:
        return "expected a compile error, but it compiled"
    if want and want.lower() not in err.lower():
        return "wrong diagnostic\n  want substring: %r\n  got: %s" % (want, err.strip())
    return None


def shared_part(path):
    """The text of an fs.vibe that both systems share: no header, no tmpdir, no paths."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    text = text[text.index("\n$$ "):text.index("\n; ---- paths")]
    out = []
    for piece in text.split("\n\n"):
        if "\n@ tmp_root " not in "\n" + piece and "\n@ tmpdir " not in "\n" + piece:
            out.append(piece.strip("\n"))
    return out


def run_same(vibec, src, exe):
    shared = os.path.join(os.path.dirname(os.path.dirname(src)), "fs.vibe")
    a, b = shared_part(shared), shared_part(src)
    for x, y in zip(a, b):
        if x != y:
            return "not the same as ../fs.vibe\n  there: %r\n  here:  %r" % (x, y)
    if len(a) != len(b):
        return "%d parts, and ../fs.vibe has %d" % (len(b), len(a))
    return None


def main():
    ap = argparse.ArgumentParser(description="VIBE tests for --target=windows")
    ap.add_argument("names", nargs="*")
    ap.add_argument("--vibec", default=os.path.join(ROOT, "bin", "vibec.exe" if WINDOWS else "vibec"))
    ap.add_argument("-j", type=int, default=2)
    ap.add_argument("--keep")
    a = ap.parse_args()
    vibec = os.path.abspath(a.vibec)
    if not os.path.isfile(vibec):
        sys.exit("tests/run_windows.py: there is no compiler at " + vibec)
    if not WINDOWS and not shutil.which("wine"):
        sys.exit("tests/run_windows.py: this needs wine on PATH")

    skip = unsupported()
    jobs, skipped = [], []

    def add(name, how, src):
        base = name[:-5] if how is run_same else os.path.basename(src)[:-5]
        if a.names and base not in a.names and name not in a.names:
            return
        if base in skip:
            skipped.append(name)
            print("SKIP %s  %s" % (name, skip[base]))
        else:
            jobs.append((name, how, src))

    def files(folder, first=""):
        full = os.path.join(HERE, folder)
        return [os.path.join(full, f) for f in sorted(os.listdir(full))
                if f.endswith(".vibe") and f.startswith(first)]

    good = files("", "t") + files("windows", "w")
    for src in good:
        add(os.path.basename(src), run_ok, src)
    for src in good:
        if os.path.basename(src)[:-5] in CRLF:
            add("crlf/" + os.path.basename(src), run_crlf, src)
    add("windows/fs.vibe", run_same, os.path.join(ROOT, "vibelang", "stdlib", "windows", "fs.vibe"))
    for src in files("err"):
        add("err/" + os.path.basename(src), run_err, src)

    work = a.keep or tempfile.mkdtemp(prefix="vibe-windows-")
    os.makedirs(work, exist_ok=True)

    def one(job):
        name, how, src = job
        try:
            return name, how(vibec, src, os.path.join(work, name.replace("/", "_")[:-5] + ".exe"))
        except Exception as e:  # a broken test must not hide the others
            return name, "%s: %s" % (type(e).__name__, e)

    failed = 0
    with ThreadPoolExecutor(max(1, a.j)) as pool:
        for name, why in pool.map(one, jobs):
            print(("PASS " + name) if why is None else
                  ("FAIL " + name + "\n    " + why.replace("\n", "\n    ")), flush=True)
            failed += why is not None
    if not a.keep:
        shutil.rmtree(work, ignore_errors=True)
    print("\n%d passed, %d failed, %d skipped --target=windows" %
          (len(jobs) - failed, failed, len(skipped)))
    print("compiler: " + vibec)
    return 1 if failed or not jobs else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
