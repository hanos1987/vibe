#!/usr/bin/env python3
"""The command-line cases that were Python accidents in S10, as fixed in cli.py.

  python3 tests/test_cli_accidents.py

Each case must print one clean line (or the same output as --dump=ir) and exit as stated here,
never a traceback. The Vibe build is checked against the same cases by compiler/tests/cli/run_parity.py.
Run it under a memory cap, as every compile in this project:
  systemd-run --scope -q -p MemoryMax=4G -p CPUQuota=400% -- python3 tests/test_cli_accidents.py
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VIBEC = os.path.join(ROOT, "vibec")

HELLO = '<<"std.vibe"\n@! () s64 {\n  ps("hello\\n")\n  ^ 0\n}\n'
# the program ends itself with SIGABRT: --run must exit 128 + 6
ABORT = '<<"std.vibe"\n@! () s64 {\n  \\62(pid(), 6)\n  ^ 0\n}\n'


class CliAccidents(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="cli-acc-")
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "wb") as fh:
            fh.write(text if isinstance(text, bytes) else text.encode("utf-8"))

    def vibec(self, *args):
        env = dict(os.environ)
        env.pop("VIBE_PATH", None)
        env["PYTHONHASHSEED"] = "0"
        p = subprocess.run([sys.executable, VIBEC] + list(args), cwd=self.dir, env=env,
                           capture_output=True, timeout=300)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")

    def test_ir_is_dump_ir(self):
        self.write("hello.vibe", HELLO)
        code, out, err = self.vibec("hello.vibe", "--ir")
        code2, out2, err2 = self.vibec("hello.vibe", "--dump=ir")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, out2)
        self.assertNotIn("object at 0x", out)

    def test_unwritable_native_output_is_one_line(self):
        self.write("hello.vibe", HELLO)
        code, out, err = self.vibec("hello.vibe", "-o", "/proc/vibe-nope/x")
        self.assertEqual(code, 1)
        self.assertEqual(err, "vibec: [Errno 2] No such file or directory: '/proc/vibe-nope/x'\n")

    def test_empty_o_is_an_error_in_every_mode(self):
        self.write("hello.vibe", HELLO)
        for extra in ([], ["--run"], ["--target=wasm"], ["--target=web"], ["--dump=tokens"]):
            code, out, err = self.vibec("hello.vibe", "-o", "", *extra)
            self.assertEqual((code, err), (2, "vibec: -o needs a file name\n"), extra)

    def test_folder_as_source(self):
        os.mkdir(os.path.join(self.dir, "srcdir"))
        code, out, err = self.vibec("srcdir")
        self.assertEqual((code, err), (1, "vibec: [Errno 21] Is a directory: 'srcdir'\n"))

    def test_source_not_utf8(self):
        self.write("bad.vibe", b'<<"std.vibe"\n@! () s64 { ^ 0 }\n\xff\n')
        code, out, err = self.vibec("bad.vibe")
        self.assertEqual(code, 1)
        self.assertEqual(err, "vibec: not valid UTF-8: %s\n" % os.path.join(self.dir, "bad.vibe"))

    def test_included_file_not_utf8(self):
        # made here, not committed: a bad-UTF-8 file in the repo would break the other tools
        self.write("main.vibe", '<<"bad.vibe"\n@! () s64 {\n  ^ 0\n}\n')
        self.write("bad.vibe", b'@! () s64 { ^ 0 }\n\xff\n')
        code, out, err = self.vibec("main.vibe")
        self.assertEqual(code, 1)
        self.assertEqual(err, "vibec: not valid UTF-8: %s\n" % os.path.join(self.dir, "bad.vibe"))
        self.assertNotIn("Traceback", err)

    def test_run_killed_by_signal_gives_128_plus_signal(self):
        self.write("abort.vibe", ABORT)
        code, out, err = self.vibec("abort.vibe", "--run")
        self.assertEqual(code, 128 + 6)


if __name__ == "__main__":
    unittest.main()
