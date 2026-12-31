#!/usr/bin/env python3
"""The compiler takes only the library of its own version, and has no folder of the PC it was made on built in.

  python3 tests/test_library_version.py [path to vibec]
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIBEC = os.path.abspath(sys.argv.pop(1)) if len(sys.argv) > 1 and "/" in sys.argv[1] else os.path.join(ROOT, "bin", "vibec")
LIB = os.path.join(ROOT, "vibelang", "stdlib")
HELLO = '<<"std.vibe"\n@! () s64 {\n  println("hello")\n  ^ 0\n}\n'


def text(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


class LibraryVersion(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="lib-version-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        os.mkdir(self.at("bin"))
        shutil.copy2(VIBEC, self.at("bin", "vibec"))
        with open(self.at("hello.vibe"), "w") as fh:
            fh.write(HELLO)

    def at(self, *parts):
        return os.path.join(self.dir, *parts)

    def library(self, version):
        """The library beside the copied compiler, with that VERSION; None: without one."""
        shutil.rmtree(self.at("vibelang"), True)
        shutil.copytree(os.path.join(ROOT, "vibelang"), self.at("vibelang"))
        if version is None:
            os.unlink(self.at("vibelang", "stdlib", "VERSION"))
        else:
            with open(self.at("vibelang", "stdlib", "VERSION"), "w") as fh:
                fh.write(version + "\n")

    def build(self, *args, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith("VIBE_")}
        r = subprocess.run([self.at("bin", "vibec"), "hello.vibe", "-o", "out", *args], cwd=self.dir, env=dict(base, **env),
                           capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout, r.stderr

    def help(self, line):
        """The line ends with what to do."""
        v = text("vibelang", "stdlib", "VERSION").strip()
        self.assertTrue(line.endswith(" install Vibe %s again and keep its folder whole, or set VIBE_LIB to the "
                                      "vibelang/stdlib folder of Vibe %s\n" % (v, v)), line)

    def refused(self, got, version):
        self.assertEqual(got[:2], (2, ""))
        self.assertEqual(got[2].count("\n"), 1, got[2])
        self.assertIn("/vibelang/stdlib is %s; " % version, got[2])
        self.help(got[2])
        self.assertFalse(os.path.exists(self.at("out")))

    def test_alone_it_finds_no_library(self):
        if os.path.isdir("/usr/lib/vibe/lib") or os.path.isdir("/usr/local/lib/vibe/lib"):
            self.skipTest("this PC has a library in a system folder")
        code, out, err = self.build()
        self.assertEqual((code, out, err.count("\n")), (1, "", 1), err)
        self.assertIn("cannot find include 'std.vibe'", err)
        self.assertIn(self.at("vibelang", "stdlib") + "; vibec has no library: install Vibe ", err)
        self.help(err)
        with open(self.at("hello.vibe"), "w") as fh:
            fh.write("@! () s64 {\n  ^ 7\n}\n")
        if sys.platform != "linux":
            # there every program has the library's system layer in it, so none can be built without a library
            code, out, err = self.build()
            self.assertEqual((code, out, err.count("\n")), (1, "", 1), err)
            self.assertIn("os_layer.vibe; vibec has no library: ", err)
            self.help(err)
            self.assertFalse(os.path.exists(self.at("out")))
            return
        self.assertEqual(self.build(), (0, "", ""))
        self.assertEqual(subprocess.run([self.at("out")]).returncode, 7)

    def test_a_wrong_name_is_not_about_the_library(self):
        self.library(text("vibelang", "stdlib", "VERSION").strip())
        with open(self.at("hello.vibe"), "w") as fh:
            fh.write('<<"nosuch.vibe"\n' + HELLO)
        code, out, err = self.build()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("cannot find include 'nosuch.vibe'", err)
        self.assertTrue(err.endswith(self.at("vibelang", "stdlib") + "\n"), err)

    def test_own_version(self):
        self.library(text("vibelang", "stdlib", "VERSION").strip())
        self.assertEqual(self.build(), (0, "", ""))
        self.assertEqual(subprocess.run([self.at("out")], capture_output=True).stdout, b"hello\n")

    def test_another_version_is_refused(self):
        for version, said in (("0.5.0", "0.5.0"), ("9.0", "9.0"), ("", "without a version"), (None, "without a version")):
            self.library(version)
            for args in ([], ["-O0"], ["--target=wasm"], ["--target=web"], ["--run"]):
                with self.subTest(version=version, args=args):
                    self.refused(self.build(*args), said)

    def test_vibe_lib(self):
        self.assertEqual(self.build(VIBE_LIB=LIB), (0, "", ""))
        os.unlink(self.at("out"))
        self.assertEqual(self.build("--target=web", VIBE_LIB=LIB), (0, "", ""))
        self.assertTrue(os.path.exists(self.at("out", "vibe.js")))
        shutil.rmtree(self.at("out"))
        self.library("0.5.0")
        self.refused(self.build(VIBE_LIB=self.at("vibelang", "stdlib")), "0.5.0")
        self.assertEqual(self.build(VIBE_LIB=self.at("vibelang", "stdlib"), VIBE_LIB_ANY="1"), (0, "", ""))

    def test_no_folder_of_a_pc_is_built_in(self):
        with open(VIBEC, "rb") as fh:
            found = re.findall(rb"/(?:opt|root|home|mnt|var|srv|media)/[ -~]*", fh.read())
        self.assertEqual(found, [])

    def test_the_version_is_the_same_everywhere(self):
        version = text("vibelang", "stdlib", "VERSION").strip()
        self.assertEqual(re.findall(r'@ vibec_version \(\) %Str \{\n  \^ "([^"]*)"', text("compiler", "scan.vibe")), [version])
        self.assertEqual(re.findall(r'^VERSION = "([^"]*)"', text("vibelang", "cli.py"), re.M), [version])
        said = subprocess.run([VIBEC, "--version"], capture_output=True, text=True).stdout
        self.assertEqual(said, "vibec %s\n" % version)


if __name__ == "__main__":
    unittest.main()
