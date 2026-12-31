#!/usr/bin/env python3
"""VIBE test runner for --target=windows.

  python tests/run_windows.py                        with bin/vibec.exe (Windows) or bin/vibec
  python tests/run_windows.py --vibec <file> -j 4    another compiler, 4 tests at a time
  python tests/run_windows.py t11_sys w1_files       only these tests
  python tests/run_windows.py --keep <folder>        leave the built programs in <folder>
  python tests/run_windows.py --limit 600            stop a test after 600 seconds, not 120
  python tests/run_windows.py --times                and say after each test when each line came

It builds every tests/t*.vibe and tests/windows/*.vibe with --target=windows, runs the program,
and compares its text and exit status with the comments at the top of the test, as tests/run.py
does. A line `; or: text` below an `; out:` line is what the test prints there on a computer where it
can't try that part, such as a user who may not make links: the test is then reported as PART, not
as PASS, with those lines. With VIBE_TEST_ALL=1 set, for a computer where everything can be tried,
such a test fails. Each tests/err/*.vibe must fail to compile with the message it names. A few programs are
built once more from a copy with Windows line endings (crlf/NAME).

A test that takes too long is stopped. The report then says when its lines came, and whether the
program still ran, or had ended while something else held its output open. With --times, the
programs find VIBE_TEST_TIMES=1 set, and may write on stderr where their time or memory goes.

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
import threading
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WINDOWS = os.name == "nt"
CRLF = ("t09_spec", "t32_fmt", "w1_files")
# the Microsoft C library writes \r\n for \n, so these tests may
C_TEXT = ("t20_ffi",)
LIMIT = 120
TIMES = False


class NotTried(list):
    """The lines of a test that is right as far as it went, but left something out."""


def expectations(path):
    """The lines to print, each as a list of what it may be, the exit status and the error."""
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
                out.append([s[4:].strip()])
            elif s.startswith("or:"):
                out[-1].append(s[3:].strip())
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


class Ran:
    """How a program ended: code is None when it was stopped, and why says what was seen then.
    out and err are its text, came is when each piece of out came: (seconds, bytes)."""

    def __init__(self, code, came, errs, secs, why=""):
        self.code, self.came, self.secs, self.why = code, came, secs, why
        self.out = b"".join(b for _, b in came).decode("utf-8", "replace")
        self.err = b"".join(b for _, b in errs).decode("utf-8", "replace")

    def times(self, most=40):
        """The lines of out, each with the second in which it was whole."""
        lines, part = [], b""
        for at, data in self.came:
            pieces = (part + data).split(b"\n")
            part = pieces.pop()
            lines += ["%7.1f s  %s" % (at, x.decode("utf-8", "replace")[:100]) for x in pieces]
        if part:
            lines.append("  no end  " + part.decode("utf-8", "replace")[:100])
        return "\n".join(lines[-most:])


def seen(pid, start):
    """What Windows says of a program that was not done in time, and which programs came after it."""
    if not WINDOWS:
        return ""
    ask = ("$ErrorActionPreference = 'SilentlyContinue'; "
           "$p = Get-Process -Id %d; "
           "if ($p) { 'cpu {0:n1} s, {1:n0} MB, {2} handles' -f $p.CPU, ($p.PrivateMemorySize64 / 1MB), $p.HandleCount; "
           "foreach ($t in $p.Threads) { 'thread {0}: {1} {2}, cpu {3:n1} s' -f "
           "$t.Id, $t.ThreadState, $t.WaitReason, $t.TotalProcessorTime.TotalSeconds } }; "
           "Get-CimInstance Win32_Process | Where-Object { $_.CreationDate -ge (Get-Date).AddSeconds(-%d) } | "
           "ForEach-Object { 'program {0} of {1}: {2}' -f $_.ProcessId, $_.ParentProcessId, $_.Name }"
           % (pid, int(time.monotonic() - start) + 1))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ask], stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=60)
        return r.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return "nothing more is known: %s" % type(e).__name__


def call(cmd):
    """Run cmd to its end, or for LIMIT seconds."""
    env = dict(os.environ)
    if cmd[0].lower().endswith(".exe") and not WINDOWS:
        cmd = ["wine"] + cmd
        env["VIBE_TEST_WINE"] = "1"
    if TIMES:
        env["VIBE_TEST_TIMES"] = "1"
    env.setdefault("VIBE_LIB", os.path.join(ROOT, "vibelang", "stdlib"))
    start = time.monotonic()
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, bufsize=0,
                         stderr=subprocess.PIPE, env=env, start_new_session=not WINDOWS)
    came, errs = [], []

    def pump(fh, to):
        while True:
            data = fh.read(65536)
            if not data:
                return
            to.append((time.monotonic() - start, data))

    pumps = [threading.Thread(target=pump, args=x, daemon=True) for x in ((p.stdout, came), (p.stderr, errs))]
    for t in pumps:
        t.start()

    def rest(limit):
        return max(0.0, limit - (time.monotonic() - start))

    for t in pumps:
        t.join(rest(LIMIT))
    try:
        p.wait(rest(LIMIT))
    except subprocess.TimeoutExpired:
        pass
    if p.poll() is not None and not any(t.is_alive() for t in pumps):
        secs = time.monotonic() - start
        p.stdout.close()
        p.stderr.close()
        return Ran(p.returncode, came, errs, secs)
    if p.poll() is None:
        why = "it still ran"
    else:
        why = "it had ended with %d, but something holds its output open" % p.returncode
    why += "\n" + seen(p.pid, start)
    # looking takes a while, and so does taskkill: a slow test may get to its end by itself
    if p.poll() is None:
        why += "\nstopped at %.1f s" % (time.monotonic() - start)
    if WINDOWS:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
    else:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        p.wait(30)
        why += "\nover at %.1f s, exit %d" % (time.monotonic() - start, p.returncode)
    except subprocess.TimeoutExpired:
        why += "\nand 30 s later it was still there"
    for t in pumps:
        t.join(10)
    return Ran(None, list(came), list(errs), time.monotonic() - start, why)


def hold_wine():
    """Keep one program open in Wine while the tests run. The first one of all starts Wine's own
    services, and they hold its output open for as long as Wine runs: a test that was the first
    looked as if it never ended."""
    p = subprocess.Popen(["wine", "cmd", "/q", "/k", "echo ready"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    p.stdout.readline()
    return p


def build(vibec, src, exe):
    return call([vibec, src, "-o", exe, "--target=windows"])


slow = []                   # (seconds, name) of each program that ran
lock = threading.Lock()


def run_ok(vibec, src, exe, expect_from=None):
    want, want_code, _ = expectations(expect_from or src)
    made = build(vibec, src, exe)
    if made.code != 0:
        return "compile failed:\n" + made.err.strip()
    ran = call([exe])
    slow.append((ran.secs, os.path.basename(exe)[:-4]))
    if TIMES:
        with lock:
            print("TIME %s %.1f s\n%s\n%s" % (os.path.basename(exe)[:-4], ran.secs, ran.times(), ran.err.strip()), flush=True)
    code, out, err = ran.code, ran.out, ran.err
    if code is None:
        return "stopped after %d s: %s\n%s" % (LIMIT, ran.why, ran.times())
    if os.path.basename(src)[:-5] in C_TEXT:
        out = out.replace("\r\n", "\n")
    got = [x for x in out.split("\n") if x != ""]
    tail = "\n  stderr: " + err.strip() if err.strip() else ""
    if len(got) != len(want) or any(g not in w for g, w in zip(got, want)):
        return "stdout mismatch, exit %d (0x%X)\n  want: %r\n  got:  %r%s" % (code, code & 0xFFFFFFFF, [w[0] for w in want], got, tail)
    if code != want_code:
        return "exit %d, want %d%s" % (code, want_code, tail)
    left = NotTried(g for g, w in zip(got, want) if g != w[0])
    return left or None


def run_crlf(vibec, src, exe):
    copy = exe[:-4] + ".vibe"
    with open(src, "rb") as fh:
        text = fh.read().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    with open(copy, "wb") as fh:
        fh.write(text)
    return run_ok(vibec, copy, exe, src)


def run_err(vibec, src, exe):
    _, _, want = expectations(src)
    made = build(vibec, src, exe)
    code, err = made.code, made.err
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
    global LIMIT, TIMES
    ap = argparse.ArgumentParser(description="VIBE tests for --target=windows")
    ap.add_argument("names", nargs="*")
    ap.add_argument("--vibec", default=os.path.join(ROOT, "bin", "vibec.exe" if WINDOWS else "vibec"))
    ap.add_argument("-j", type=int, default=2)
    ap.add_argument("--keep")
    ap.add_argument("--limit", type=int, default=LIMIT)
    ap.add_argument("--times", action="store_true")
    a = ap.parse_args()
    LIMIT, TIMES = a.limit, a.times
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

    held = None if WINDOWS or not jobs else hold_wine()
    all_of_it = os.environ.get("VIBE_TEST_ALL") == "1"
    failed = parts = 0
    with ThreadPoolExecutor(max(1, a.j)) as pool:
        for name, why in pool.map(one, jobs):
            if isinstance(why, NotTried) and all_of_it:
                why = "not tried, and VIBE_TEST_ALL=1 asks for all of it:\n" + "\n".join(why)
            elif isinstance(why, NotTried):
                print("PART " + name + "".join("\n    " + line for line in why), flush=True)
                parts += 1
                continue
            print(("PASS " + name) if why is None else
                  ("FAIL " + name + "\n    " + why.replace("\n", "\n    ")), flush=True)
            failed += why is not None
    if held:
        held.stdin.close()
        held.wait()
    if not a.keep:
        shutil.rmtree(work, ignore_errors=True)
    print("\ncompiler: " + vibec)
    print("the slowest: " + ", ".join("%s %.0f s" % (n, t) for t, n in sorted(slow, reverse=True)[:6]))
    print("%d passed, %d failed, %d skipped --target=windows%s" %
          (len(jobs) - failed, failed, len(skipped),
           ", %d of the passed left something out (PART)" % parts if parts else ""))
    return 1 if failed or not jobs else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
