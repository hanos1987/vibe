#!/usr/bin/env python3
"""VIBE test runner.

  python3 tests/run.py                  native x86-64 programs (the default)
  python3 tests/run.py --target=wasm    the same programs as WebAssembly, run by node
  python3 tests/run.py --dir <path>     the tests in <path> instead of tests/
  python3 tests/run.py -I <path>        pass -I <path> to vibec (repeatable)
  python3 tests/run.py --vibec <cmd>    use the compiler command <cmd> instead of ./vibec: a
                                        path (run directly), or a command line such as
                                        "python3 bootstrap/stage0/vibec0"
  python3 tests/run.py --stage0         run against stage 0, the Python compiler
                                        (python3 bootstrap/stage0/vibec0)

Each tests/*.vibe declares its expectations in leading comments:
    ; out: <exact stdout line>
    ; exit: <exit status>
Each tests/err/*.vibe must fail to compile:
    ; err: <substring of the expected diagnostic>

Under --target=wasm, the tests named in <dir>/wasm_unsupported.txt are
reported as SKIP with their reason. Each line there is `name  reason`;
lines starting with # are comments.

tests/run.vibe is this runner written in VIBE, with the same options and output.
Build it with the native compiler and run the binary from the repo:
  ./vibec tests/run.vibe -o /tmp/vibe-run && /tmp/vibe-run [same options]
It is a tool, not a test: both runners skip tests/run.vibe when they list the tests.
The fuzzers (tests/fuzz.vibe, tests/fuzz4.vibe) and their shared part (tests/fuzz_common.vibe)
are tools too, skipped the same way; run them by hand (see the top of each file).
"""

import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VIBEC = os.path.join(ROOT, "vibec")
STAGE0 = os.path.join(ROOT, "bootstrap", "stage0", "vibec0")
# .vibe files in tests/ that are tools, not tests: the runner itself and the fuzzers
TOOLS = ("run.vibe", "fuzz.vibe", "fuzz4.vibe", "fuzz_common.vibe")
WASMRUN = os.path.join(ROOT, "tools", "wasmrun.mjs")


def expectations(path):
    out, code, err = [], 0, None
    with open(path) as fh:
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


def compile_args(target, extra):
    return (["--target=wasm"] if target == "wasm" else []) + extra


def run_ok(path, extra, target, compiler):
    want_out, want_code, _ = expectations(path)
    tmp = tempfile.mktemp(prefix="vibetest-")
    c = subprocess.run(compiler + [path, "-o", tmp] + compile_args(target, extra),
                       capture_output=True, text=True)
    if c.returncode != 0:
        return False, "compile failed:\n" + c.stderr.strip()
    run_cmd = ["node", WASMRUN, tmp] if target == "wasm" else [tmp]
    try:
        r = subprocess.run(run_cmd, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired as e:
        return False, "still running after 60 s, stopped\n  stdout so far: %r" % (e.stdout,)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    got = [l for l in r.stdout.split("\n") if l != ""]
    if got != want_out:
        return False, "stdout mismatch\n  want: %r\n  got:  %r" % (want_out, got)
    if r.returncode != want_code:
        return False, "exit %d, want %d" % (r.returncode, want_code) + (
            "\n  stderr: " + r.stderr.strip() if r.stderr.strip() else "")
    return True, ""


def run_err(path, extra, target, compiler):
    _, _, want = expectations(path)
    tmp = tempfile.mktemp(prefix="vibetest-")
    c = subprocess.run(compiler + [path, "-o", tmp] + compile_args(target, extra),
                       capture_output=True, text=True)
    if os.path.exists(tmp):
        os.unlink(tmp)
    if c.returncode == 0:
        return False, "expected a compile error, but it compiled"
    if want and want.lower() not in c.stderr.lower():
        return False, "wrong diagnostic\n  want substring: %r\n  got: %s" % (
            want, c.stderr.strip())
    return True, ""


def unsupported(testdir):
    """Tests that cannot run on the wasm target yet: {test name: reason}."""
    out = {}
    path = os.path.join(testdir, "wasm_unsupported.txt")
    if not os.path.exists(path):
        return out
    with open(path) as fh:
        for line in fh:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            parts = line.split(None, 1)
            out[parts[0]] = parts[1].strip() if len(parts) > 1 else "no reason given"
    return out


def command(text):
    """A compiler command from the command line. Tokens that are paths (they have a slash, or
    name an existing file) are made absolute, so the command runs from any folder."""
    return [os.path.abspath(p) if (os.sep in p or os.path.exists(p)) else p
            for p in shlex.split(text)]


def parse_args(argv):
    target, extra, testdir = "native", [], HERE
    compiler = [sys.executable, VIBEC]
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--target" and i + 1 < len(argv):
            target = argv[i + 1]
            i += 2
            continue
        if a == "--vibec" and i + 1 < len(argv):
            compiler = command(argv[i + 1])
            i += 2
            continue
        if a == "--stage0":
            compiler = [sys.executable, STAGE0]
            i += 1
            continue
        if a == "--dir" and i + 1 < len(argv):
            testdir = os.path.abspath(argv[i + 1])
            if not os.path.isdir(testdir):
                raise SystemExit("tests/run.py: --dir %s is not a folder" % argv[i + 1])
            i += 2
            continue
        if a == "-I" and i + 1 < len(argv):
            extra += ["-I", os.path.abspath(argv[i + 1])]
            i += 2
            continue
        if a.startswith("--target="):
            target = a.split("=", 1)[1]
        elif a.startswith("-"):
            extra.append(a)
        i += 1
    if target not in ("native", "wasm"):
        raise SystemExit("tests/run.py: --target is native or wasm")
    return target, extra, testdir, compiler


def main(argv):
    # started in the background by a script, this program ignores Ctrl-C, and its tests would too
    if signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
    target, extra, testdir, compiler = parse_args(argv)
    if target == "wasm" and not shutil.which("node"):
        sys.stderr.write("tests/run.py: --target=wasm needs node on PATH\n")
        return 2
    skip = unsupported(testdir) if target == "wasm" else {}
    npass = nfail = nskip = 0

    files = sorted(f for f in os.listdir(testdir) if f.endswith(".vibe") and f not in TOOLS)
    for f in files:
        if f[:-5] in skip:
            print("SKIP " + f + "  " + skip[f[:-5]])
            nskip += 1
            continue
        ok, why = run_ok(os.path.join(testdir, f), extra, target, compiler)
        print(("PASS " if ok else "FAIL ") + f + ("" if ok else "\n    " + why.replace("\n", "\n    ")))
        npass, nfail = npass + ok, nfail + (not ok)

    edir = os.path.join(testdir, "err")
    if os.path.isdir(edir):
        for f in sorted(x for x in os.listdir(edir) if x.endswith(".vibe")):
            ok, why = run_err(os.path.join(edir, f), extra, target, compiler)
            print(("PASS " if ok else "FAIL ") + "err/" + f +
                  ("" if ok else "\n    " + why.replace("\n", "\n    ")))
            npass, nfail = npass + ok, nfail + (not ok)

    flags = compile_args(target, extra)
    print("\n%d passed, %d failed, %d skipped%s" % (npass, nfail, nskip,
                                                   (" " + " ".join(flags)) if flags else ""))
    print("compiler: " + " ".join(compiler))
    if testdir != HERE:
        print("tests from " + testdir)
    return 1 if nfail else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
