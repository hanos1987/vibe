#!/usr/bin/env python3
"""A program the wasm backend rejects must end in a one-line vibec message, not a traceback.

  python3 tests/test_wasm_errors.py

The backend raises WasmError for things WebAssembly cannot do (here, a call to a
variadic C function). cli.py must print it as "vibec: <message>" and exit 1.
A program the backend accepts must still compile to a .wasm file.
"""

import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VIBEC = os.path.join(ROOT, "vibec")

# a variadic C call: native-only, so --target=wasm must refuse it
VARIADIC = '''@< "c" printf (fmt *u8, ...) s32
@! () s64 {
  ^ s64(printf("hello %d\\n".p, 3))
}
'''

PLAIN = '''@! () s64 {
  ^ 7
}
'''


def compile_wasm(src_text, tmp):
    src = os.path.join(tmp, "prog.vibe")
    with open(src, "w") as fh:
        fh.write(src_text)
    out = os.path.join(tmp, "prog.wasm")
    return subprocess.run([sys.executable, "-I", VIBEC, src, "--target=wasm", "-o", out],
                          cwd=tmp, capture_output=True, text=True, timeout=120), out


class WasmErrorTests(unittest.TestCase):
    def test_variadic_extern_is_a_message_not_a_traceback(self):
        with tempfile.TemporaryDirectory(prefix="vibe-wasmerr-") as tmp:
            c, out = compile_wasm(VARIADIC, tmp)
            self.assertEqual(c.returncode, 1, c.stderr)
            self.assertTrue(c.stderr.startswith("vibec: "), c.stderr)
            self.assertIn("variadic C functions are not available on the wasm target", c.stderr)
            self.assertNotIn("Traceback", c.stderr)
            self.assertFalse(os.path.exists(out))

    def test_plain_program_still_compiles_to_wasm(self):
        with tempfile.TemporaryDirectory(prefix="vibe-wasmerr-") as tmp:
            c, out = compile_wasm(PLAIN, tmp)
            self.assertEqual(c.returncode, 0, c.stderr)
            self.assertTrue(os.path.exists(out))


if __name__ == "__main__":
    unittest.main()
