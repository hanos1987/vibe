"""The strings of a wasm module: those of functions the program does not reach are not in the file, and
those that only a global's initial value points to are.

    python3 tests/web/test_wasm_strings.py [path to vibec]
"""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VIBEC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "bin", "vibec")

PROGRAM = """<<"std.vibe"

$ names [2]%Str = ["first name", "second name"]
$~ which s64 = 1

@ never () v {
  println("text nobody prints")
}

@! () s64 {
  println(names[which])
  println("a plain string")
  ^ 0
}
"""


def main():
    with tempfile.TemporaryDirectory() as tmp:
        src, out = os.path.join(tmp, "p.vibe"), os.path.join(tmp, "p.wasm")
        with open(src, "w") as fh:
            fh.write(PROGRAM)
        subprocess.run([VIBEC, src, "--target=wasm", "-o", out], check=True)
        with open(out, "rb") as fh:
            data = fh.read()
    bad = 0
    for text, wanted in ((b"text nobody prints", False), (b"first name", True), (b"second name", True),
                         (b"a plain string", True)):
        if (text in data) != wanted:
            bad += 1
            print("%s: %s" % (text.decode(), "missing" if wanted else "in the file"))
    print("%d bytes, bad= %d" % (len(data), bad))
    return bad != 0


if __name__ == "__main__":
    sys.exit(main())
