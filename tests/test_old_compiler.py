#!/usr/bin/env python3
"""The old Python compiler is a test tool: started by hand it says so in one line, and nothing installs it.

  python3 tests/test_old_compiler.py
"""

import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OLD = os.path.join(ROOT, "bootstrap", "stage0", "vibec0")
SAYS = "a test tool and not Vibe"


class OldCompiler(unittest.TestCase):
    def build(self, command, **more):
        env = {k: v for k, v in os.environ.items() if k != "VIBE_OLD_COMPILER_TEST"}
        env.update(more, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=ROOT)
        with tempfile.TemporaryDirectory(prefix="old-compiler-") as d:
            src = os.path.join(d, "p.vibe")
            with open(src, "w") as fh:
                fh.write("@! () s64 {\n  ^ 0\n}\n")
            r = subprocess.run(command + [src, "-o", os.path.join(d, "p")], env=env, capture_output=True, text=True,
                               timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.exists(os.path.join(d, "p")))
            self.assertEqual(r.stdout, "")
            return r.stderr

    def test_says_so_in_one_line(self):
        for command in ([sys.executable, OLD], [sys.executable, "-m", "vibelang.cli"]):
            err = self.build(command)
            self.assertIn(SAYS, err)
            self.assertEqual(err.count("\n"), 1, err)

    def test_quiet_for_the_tests_that_compare(self):
        self.assertEqual(self.build([sys.executable, OLD], VIBE_OLD_COMPILER_TEST="1"), "")

    def test_the_real_compiler_does_not_say_it(self):
        self.assertEqual(self.build([os.path.join(ROOT, "vibec")]), "")

    def test_nothing_installs_it(self):
        for name in ("pyproject.toml", "setup.py", "setup.cfg"):
            self.assertFalse(os.path.exists(os.path.join(ROOT, name)), name)
        for name in ("install.ps1", "install.sh", "packaging/release.sh"):
            with open(os.path.join(ROOT, name)) as fh:
                self.assertNotRegex(fh.read(), r"pip install\b", name)


if __name__ == "__main__":
    unittest.main()
