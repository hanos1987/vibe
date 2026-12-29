#!/usr/bin/env python3
"""Include search for vibec: -I, VIBE_PATH and the order they are tried in.

  python3 tests/incpath/test_incpath.py

prog.vibe includes one file from each place an include can come from. This runs
vibec under several -I and VIBE_PATH settings, checks which copy each include
picked (the program prints it), and checks the error for an include that is
found nowhere. It is not part of tests/run.py, which passes no -I: run it as
its own gate, like tests/web/test_wasm_backend.py.
Search order: the including file's folder, the -I folders in order, the
VIBE_PATH folders in order, then the standard library.
"""

import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
VIBEC = os.path.join(ROOT, "vibec")
PROG = os.path.join(HERE, "prog.vibe")
LIB = os.path.join(HERE, "lib")
PATH_DIR = os.path.join(HERE, "path")


def want(both):
    # own.vibe and shadow.vibe sit beside prog.vibe; from_i is only in lib/,
    # from_path only in path/; both.vibe is in lib/ and in path/
    return ["own 1", "shadow 3", "both %d" % both, "from_i 4", "from_path 5"]


def build_and_run(src, args, env_extra):
    env = dict(os.environ)
    env.pop("VIBE_PATH", None)
    env.update(env_extra)
    tmp = tempfile.mkdtemp(prefix="vibe-incpath-")
    try:
        exe = os.path.join(tmp, "prog")
        c = subprocess.run([sys.executable, VIBEC, src, "-o", exe] + args,
                           env=env, capture_output=True, text=True)
        if c.returncode != 0:
            return None, c.stderr.strip()
        r = subprocess.run([exe], capture_output=True, text=True, timeout=60)
        return [l for l in r.stdout.split("\n") if l != ""], ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_run(name, args, env_extra, expect):
    got, err = build_and_run(PROG, args, env_extra)
    if got is None:
        return False, "compile failed:\n" + err
    if got != expect:
        return False, "want %r\n  got  %r" % (expect, got)
    return True, ""


def check_missing(name, src, args, env_extra, must):
    got, err = build_and_run(src, args, env_extra)
    if got is not None:
        return False, "expected a compile error, but it compiled"
    for s in must:
        if s not in err:
            return False, "diagnostic lacks %r:\n  %s" % (s, err)
    return True, ""


def main():
    cases = [
        ("-I lib -I path", check_run, (["-I", LIB, "-I", PATH_DIR], {}, want(2))),
        ("-I path -I lib (path first)", check_run, (["-I", PATH_DIR, "-I", LIB], {}, want(7))),
        ("VIBE_PATH lib:path", check_run, ([], {"VIBE_PATH": LIB + ":" + PATH_DIR}, want(2))),
        ("VIBE_PATH path:lib (path first)", check_run,
         ([], {"VIBE_PATH": PATH_DIR + ":" + LIB}, want(7))),
        ("-I path beats VIBE_PATH lib", check_run,
         (["-I", PATH_DIR], {"VIBE_PATH": LIB}, want(7))),
    ]
    npass = nfail = 0
    for name, fn, a in cases:
        ok, why = fn(name, *a)
        print(("PASS " if ok else "FAIL ") + name + ("" if ok else "\n    " + why.replace("\n", "\n    ")))
        npass, nfail = npass + ok, nfail + (not ok)

    # an include that no folder has: the error names the folders it searched
    tmp = tempfile.mkdtemp(prefix="vibe-incpath-")
    try:
        main_src = os.path.join(tmp, "main.vibe")
        with open(main_src, "w") as fh:
            fh.write('<<"nowhere_here.vibe"\n@! () s64 {\n  ^ 0\n}\n')
        ok, why = check_missing("missing", main_src, ["-I", LIB], {"VIBE_PATH": PATH_DIR},
                                ["nowhere_here.vibe", tmp, LIB, PATH_DIR, "vibelang/stdlib"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(("PASS " if ok else "FAIL ") + "missing include lists the folders searched" +
          ("" if ok else "\n    " + why.replace("\n", "\n    ")))
    npass, nfail = npass + ok, nfail + (not ok)

    # -I with no folder after it
    c = subprocess.run([sys.executable, VIBEC, PROG, "-I"], capture_output=True, text=True)
    ok = c.returncode == 2 and "-I needs a folder" in c.stderr
    print(("PASS " if ok else "FAIL ") + "-I with no folder is an error")
    npass, nfail = npass + ok, nfail + (not ok)

    print("\n%d passed, %d failed" % (npass, nfail))
    return 1 if nfail else 0


if __name__ == "__main__":
    sys.exit(main())
