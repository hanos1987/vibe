#!/usr/bin/env python3
"""Browser check for the hello-world web build (--target=web).

  python3 tests/web/test_hello_browser.py

Builds tests/web/hello.vibe twice, as the multi-file page and as the
--single-file page, then opens both in one headless Chromium (CPU only).
Each page must print "hello from VIBE", finish with exit 0 and log no
console errors. The screenshots go to tests/web/out/.

The default driver is built from browser_hello.vibe. Set VIBE_BROWSER_DRIVER=node
to run the Playwright reference.
"""

import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
VIBEC = os.path.abspath(os.environ.get("VIBE_TEST_VIBEC", os.path.join(ROOT, "vibec")))
HELLO = os.path.join(HERE, "hello.vibe")
OUT = os.path.abspath(os.environ.get("VIBE_WEB_TEST_OUT", os.path.join(HERE, "out")))
MJS = os.path.join(HERE, "browser_hello.mjs")
VIBE_SRC = os.path.join(HERE, "browser_hello.vibe")
VIBE_BIN = os.path.join(OUT, "browser_hello")
DRIVER = os.environ.get("VIBE_BROWSER_DRIVER", "vibe")
SLOT = os.environ.get("VIBE_BROWSER_SLOT", "")
WANT = "hello from VIBE"


def build(target_args, out_dir):
    r = subprocess.run([VIBEC, HELLO, "--target=web"] + target_args + ["-o", out_dir],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("build failed (%s):\n%s" % (" ".join(target_args), r.stderr.strip()))


def browser_run(multi_dir, single_dir):
    # One browser per run, both pages in it.
    if DRIVER == "vibe":
        r = subprocess.run([VIBEC, VIBE_SRC, "-o", VIBE_BIN],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit("driver build failed:\n%s" % r.stderr.strip())
        prog = [VIBE_BIN]
    else:
        prog = ["node", MJS]
    cmd = ([SLOT, "--name", "vibe-web", "--"] if SLOT else []) + prog + [multi_dir, single_dir, OUT]
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise SystemExit("browser run failed (exit %d):\n%s" % (r.returncode, r.stderr.strip()))
    return json.loads(r.stdout.strip().splitlines()[-1])


def check_page(name, page, want_files):
    problems = []
    for f in want_files:
        if not os.path.exists(f):
            problems.append("missing " + os.path.relpath(f, ROOT))
    if page["text"].strip() != WANT:
        problems.append("text is %r, want %r" % (page["text"], WANT))
    if page["exit"] != "0":
        problems.append("data-exit is %r, want 0" % page["exit"])
    if page["title"] != "exit 0":
        problems.append("title is %r, want 'exit 0'" % page["title"])
    if page["errors"]:
        problems.append("console errors: %r" % page["errors"])
    if not os.path.exists(page["screenshot"]):
        problems.append("no screenshot " + page["screenshot"])
    print("%s %s" % ("PASS" if not problems else "FAIL", name))
    for p in problems:
        print("    " + p)
    return not problems


def main():
    multi = os.path.join(OUT, "hello-web")
    single = os.path.join(OUT, "hello-single")
    build([], multi)
    build(["--single-file"], single)
    report = browser_run(multi, single)

    ok = check_page("multi-file page", report["multi"],
                    [os.path.join(multi, "index.html"), os.path.join(multi, "hello.wasm"),
                     os.path.join(multi, "vibe.js")])
    single_ok = check_page("single-file page", report["single"], [os.path.join(single, "index.html")])
    if sorted(os.listdir(single)) != ["index.html"]:
        print("FAIL single-file build has more than index.html: %r" % sorted(os.listdir(single)))
        single_ok = False
    print("\n%s: hello-browser, 2 pages" % ("ok" if ok and single_ok else "failed"))
    return 0 if ok and single_ok else 1


if __name__ == "__main__":
    sys.exit(main())
