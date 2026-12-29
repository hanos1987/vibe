#!/usr/bin/env python3
"""Tests for the WebAssembly backend (vibelang/wasm.py).

  python3 tests/web/test_wasm_backend.py

Each program is compiled with compile_program_wasm, checked for its binary
structure by wasm_check.py (every section, the name section included, and every
length and count), checked with WebAssembly.validate in node, then run by a small
Node host. Its stdout
lines and exit status are compared with the `; out:` and `; exit:` header
comments, read the way tests/run.py reads them. Every tests/t*.vibe is
tried at -O and at -O0 and a table is printed. The must-pass programs
(hello, t01, t03, t04) decide the exit status.
"""

import importlib.util
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

from vibelang.cli import stdlib_dir  # noqa: E402
from vibelang.front import build  # noqa: E402
from vibelang.wasm import compile_program_wasm, name_bytes, sleb, uleb  # noqa: E402
sys.path.insert(0, HERE)
from wasm_check import WasmFormatError, check_module  # noqa: E402

MUST_PASS = ("web/hello", "t01_arith", "t03_sum", "t04_float")

# The Node host: the four `vibe` imports, and the exit status of _start.
HOST_JS = r"""
const fs = require("fs");
const bytes = fs.readFileSync(process.argv[2]);
let mem;
const imports = {
  vibe: {
    write: (fd, p, n) => { fs.writeSync(fd === 2 ? 2 : 1, Buffer.from(mem.buffer, p, n)); return n; },
    exit: (c) => { throw { vibeExit: c }; },
    now: () => performance.now(),
    sys: () => -38n,
  },
};
WebAssembly.instantiate(bytes, imports).then(({ instance }) => {
  mem = instance.exports.memory;
  try {
    process.exitCode = instance.exports._start() & 0xff;
  } catch (e) {
    if (e && e.vibeExit !== undefined) process.exitCode = e.vibeExit & 0xff;
    else { console.error("TRAP " + e.message); process.exitCode = 99; }
  }
});
"""


def load_expectations():
    spec = importlib.util.spec_from_file_location("vibe_run", os.path.join(ROOT, "tests", "run.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.expectations


def compile_wasm(path, opt):
    """Bytes of the module for a source file. Each call builds a fresh program."""
    prog = build(path, include_dirs=[stdlib_dir()])
    return compile_program_wasm(prog, opt=opt)


def validate(data, tmp):
    p = os.path.join(tmp, "check.wasm")
    with open(p, "wb") as fh:
        fh.write(data)
    r = subprocess.run(["node", "-e",
                        "process.exit(WebAssembly.validate(require('fs').readFileSync(process.argv[1])) ? 0 : 1)",
                        p], capture_output=True, text=True, timeout=60)
    return r.returncode == 0, r.stderr.strip()


def run_wasm(data, tmp, host):
    p = os.path.join(tmp, "run.wasm")
    with open(p, "wb") as fh:
        fh.write(data)
    r = subprocess.run(["node", host, p], capture_output=True, text=True, timeout=60)
    lines = [l for l in r.stdout.split("\n") if l != ""]
    return lines, r.returncode, r.stderr.strip()


def check_one(path, opt, expect, tmp, host):
    want_out, want_code, _ = expect
    try:
        data = compile_wasm(path, opt)
    except Exception as e:  # the backend's own errors and front-end errors alike
        return False, "compile: " + str(e).strip().split("\n")[-1][:200], 0
    try:
        check_module(data)
    except WasmFormatError as e:
        return False, "malformed: " + str(e)[:200], len(data)
    ok, err = validate(data, tmp)
    if not ok:
        return False, "does not validate: " + err[:200], len(data)
    got, code, stderr = run_wasm(data, tmp, host)
    if got != want_out:
        return False, "stdout want %r got %r" % (want_out, got), len(data)
    if code != want_code:
        return False, "exit %d want %d %s" % (code, want_code, stderr[:200]), len(data)
    return True, "", len(data)


def unit_checks():
    """LEB128 encodings against values worked out by hand."""
    assert sleb(-1) == b"\x7f"
    assert sleb(-129) == b"\xff\x7e"
    assert sleb(63) == b"\x3f" and sleb(64) == b"\xc0\x00"
    assert uleb(624485) == b"\xe5\x8e\x26"
    assert uleb(0) == b"\x00"
    # a name section whose function name is for index 5 in a module with no functions
    payload = name_bytes("name") + bytes([1, 2, 1, 5])
    bad = b"\0asm\x01\0\0\0" + b"\x00" + uleb(len(payload)) + payload
    try:
        check_module(bad)
    except WasmFormatError:
        pass
    else:
        raise AssertionError("wasm_check accepted a name for an unknown function")
    check_module(b"\0asm\x01\0\0\0")


def main():
    unit_checks()
    expectations = load_expectations()
    tests = [("web/" + fn[:-5], os.path.join(HERE, fn))
             for fn in sorted(os.listdir(HERE)) if fn.endswith(".vibe")]
    tdir = os.path.join(ROOT, "tests")
    for fn in sorted(os.listdir(tdir)):
        if fn.startswith("t") and fn.endswith(".vibe"):
            tests.append((fn[:-5], os.path.join(tdir, fn)))
    failures = []
    rows = []
    with tempfile.TemporaryDirectory(prefix="vibe-wasm-test-") as tmp:
        host = os.path.join(tmp, "host.js")
        with open(host, "w") as fh:
            fh.write(HOST_JS)
        for name, path in tests:
            expect = expectations(path)
            res = {}
            for opt in (True, False):
                ok, why, size = check_one(path, opt, expect, tmp, host)
                res[opt] = (ok, why, size)
                if name in MUST_PASS and not ok:
                    failures.append("%s O%d: %s" % (name, 1 if opt else 0, why))
            rows.append((name, res))
    reasons = []
    print("%-16s %-26s %-26s" % ("test", "-O", "-O0"))
    for name, res in rows:
        cells = []
        for opt in (True, False):
            ok, why, size = res[opt]
            cells.append(("PASS %d B" % size) if ok else "FAIL")
            if not ok:
                reasons.append("%s -O%s: %s" % (name, "" if opt else "0", why))
        print("%-16s %-26s %-26s" % (name, cells[0], cells[1]))
    passed = sum(1 for _, res in rows for opt in (True, False) if res[opt][0])
    print("\n%d of %d runs pass" % (passed, 2 * len(rows)))
    if reasons:
        print("\nFailures:")
        for r in reasons:
            print("  " + r)
    if failures:
        print("\nMUST-PASS FAILURES:")
        for f in failures:
            print("  " + f)
        return 1
    print("must-pass programs (%s): all pass at -O and -O0" % ", ".join(MUST_PASS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
