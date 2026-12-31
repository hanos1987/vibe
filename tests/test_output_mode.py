#!/usr/bin/env python3
"""The mode of the file that -o names: a device, a pipe or a link to one keeps its mode, a regular file can be run
by whom the umask allows, as after cc.

  python3 tests/test_output_mode.py [path to vibec]

vibec once set mode 755 on whatever -o named. As root, -o /dev/null took /dev/null away from everybody else.
Nothing here names a file in /dev: the pipes and the stand-in devices are made in a folder of the test's own.
A device needs root; without it that test is skipped, and the pipe shows the same.
"""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL = [os.path.abspath(sys.argv.pop(1))] if len(sys.argv) > 1 and "/" in sys.argv[1] else [os.path.join(ROOT, "vibec")]
OLD = [sys.executable, os.path.join(ROOT, "bootstrap", "stage0", "vibec0")]
HELLO = '<<"std.vibe"\n@! () s64 {\n  ps("hello\\n")\n  ^ 0\n}\n'
WAYS = [[], ["-O0"], ["-s"], ["--check"], ["--target=wasm"]] + ([["--backend=c"]] if shutil.which("gcc") else [])


class OutputMode(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="out-mode-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        with open(self.at("hello.vibe"), "w") as fh:
            fh.write(HELLO)

    def at(self, name):
        return os.path.join(self.dir, name)

    def mode(self, name):
        return oct(stat.S_IMODE(os.stat(self.at(name)).st_mode))

    def build(self, compiler, *args, umask=0o22):
        env = dict(os.environ, VIBE_OLD_COMPILER_TEST="1", PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run(compiler + ["hello.vibe", *args], cwd=self.dir, env=env, capture_output=True, text=True,
                           timeout=120, preexec_fn=lambda: os.umask(umask))
        return r.returncode, r.stdout, r.stderr

    def each(self):
        for compiler in (REAL, OLD):
            for way in WAYS:
                yield compiler, way

    def test_pipe_keeps_its_mode(self):
        for compiler, way in self.each():
            with self.subTest(compiler=compiler[-1], way=way):
                os.mkfifo(self.at("pipe"))
                os.chmod(self.at("pipe"), 0o600)
                fd = os.open(self.at("pipe"), os.O_RDWR | os.O_NONBLOCK)
                try:
                    self.assertEqual(self.build(compiler, *way, "-o", "pipe"), (0, "", ""))
                    self.assertIn(os.read(fd, 4), (b"\x7fELF", b"\0asm"))
                    self.assertEqual(self.mode("pipe"), "0o600")
                    self.assertTrue(stat.S_ISFIFO(os.stat(self.at("pipe")).st_mode))
                finally:
                    os.close(fd)
                    os.unlink(self.at("pipe"))

    def test_device_keeps_its_mode(self):
        try:
            os.mknod(self.at("null"), stat.S_IFCHR | 0o666, os.makedev(1, 3))
            os.chmod(self.at("null"), 0o666)
            os.close(os.open(self.at("null"), os.O_WRONLY))
        except OSError as e:
            self.skipTest("no device of our own: %s" % e)
        os.symlink("null", self.at("link"))
        for compiler, way in self.each():
            for name in ("null", "link"):
                with self.subTest(compiler=compiler[-1], way=way, name=name):
                    self.assertEqual(self.build(compiler, *way, "-o", name), (0, "", ""))
                    self.assertEqual(self.mode("null"), "0o666")
                    self.assertTrue(stat.S_ISCHR(os.stat(self.at("null")).st_mode))
                    self.assertTrue(os.path.islink(self.at("link")))
                    os.chmod(self.at("null"), 0o666)

    def test_full_device_is_an_error(self):
        try:
            os.mknod(self.at("full"), stat.S_IFCHR | 0o666, os.makedev(1, 7))
            os.chmod(self.at("full"), 0o666)
            os.close(os.open(self.at("full"), os.O_WRONLY))
        except OSError as e:
            self.skipTest("no device of our own: %s" % e)
        for compiler, way in self.each():
            with self.subTest(compiler=compiler[-1], way=way):
                self.assertEqual(self.build(compiler, *way, "-o", "full")[:2], (1, ""))
                self.assertIn("No space left on device", self.build(compiler, *way, "-o", "full")[2])
                self.assertEqual(self.mode("full"), "0o666")

    def test_program_follows_the_umask(self):
        # umask, the mode of a file that was there (None: none), the mode after
        for umask, before, after in ((0o22, None, "0o755"), (0o77, None, "0o700"), (0o27, None, "0o750"), (0, None, "0o777"),
                                     (0o22, 0o644, "0o755"), (0o22, 0o600, "0o711"), (0o77, 0o644, "0o744"),
                                     (0o22, 0o755, "0o755"), (0o22, 0o4755, "0o755")):
            for compiler in (REAL, OLD):
                with self.subTest(compiler=compiler[-1], umask=oct(umask), before=before):
                    if before is not None:
                        with open(self.at("p"), "w") as fh:
                            fh.write("old " * 9999)
                        os.chmod(self.at("p"), before)
                    self.assertEqual(self.build(compiler, "-o", "p", umask=umask), (0, "", ""))
                    self.assertEqual(self.mode("p"), after)
                    self.assertEqual(subprocess.run([self.at("p")], capture_output=True).stdout, b"hello\n")
                    os.unlink(self.at("p"))

    def test_run_works_under_any_umask(self):
        for compiler in (REAL, OLD):
            for umask in (0o22, 0o77, 0o177):
                with self.subTest(compiler=compiler[-1], umask=oct(umask)):
                    self.assertEqual(self.build(compiler, "--run", umask=umask), (0, "hello\n", ""))


if __name__ == "__main__":
    unittest.main()
