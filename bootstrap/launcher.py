#!/usr/bin/env python3
# vibec launcher (native). Installed as the vibec entry at the repo root by
# tools/vibec-switch.sh native. It runs bin/vibec, the native compiler, with the same arguments:
# os.execv replaces this process, so stdin, stdout, stderr, the environment and the exit status
# are the compiler's own. Switch back with tools/vibec-switch.sh python.
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NATIVE = os.path.join(HERE, "bin", "vibec")

if not os.access(NATIVE, os.X_OK):
    sys.stderr.write("vibec: native compiler not built: run tools/vibec-switch.sh native, or see Bootstrap in README.md\n")
    sys.exit(2)
os.execv(NATIVE, [NATIVE] + sys.argv[1:])
