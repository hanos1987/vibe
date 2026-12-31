#!/usr/bin/env python3
"""A loop head that only a jump can reach starts on a 16-byte boundary, wherever the code before it ends.

  python3 tests/test_loop_heads.py [path to vibec]

Filler after an unconditional jump never runs, so there is no reason to leave such a head where it falls; before this
rule the same loop ran 12 % slower or not depending on the size of an unrelated function. Builds one program 16 times
with more and more code in front of its loops, reads the machine code with objdump, and runs each: the output must not
depend on where the loops are. Skipped without objdump.
"""
import os, re, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIBEC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "bin", "vibec")

SRC = """<<"std.vibe"
@ mark (p *u8, n s64) s64 {
  $~ cnt = 0
  * i 2 (n + 1) {
    ? p[i] == 0 {
      cnt += 1
      $~ j = i * i
      * j <= n {
        p[j] = 1
        j += i
      }
    }
  }
  ^ cnt
}
@! () s64 {
  $ p *u8 = mm(5001)
%s  pnl(mark(p, 5000))
  ^ 0
}
"""


def loop_heads(exe):
    """(address, reached only by a jump) of every target of a conditional jump backwards"""
    text = subprocess.run(["objdump", "-d", "-w", "--no-show-raw-insn", exe], capture_output=True, text=True, check=True).stdout
    ins = [(int(m[1], 16), m[2], m[3]) for m in re.finditer(r"^ *([0-9a-f]+):\t(\S+) *(.*)$", text, re.M)]
    at = {a: i for i, (a, _, _) in enumerate(ins)}
    heads = {}
    for a, op, rest in ins:
        m = re.match(r"([0-9a-f]+) <", rest)
        if op[0] != "j" or op.startswith("jmp") or not m or int(m[1], 16) > a or int(m[1], 16) not in at:
            continue
        i = at[int(m[1], 16)] - 1
        while i >= 0 and ins[i][1].startswith("nop"):
            i -= 1
        heads[int(m[1], 16)] = i >= 0 and ins[i][1].startswith("jmp")
    return heads


def main():
    if not shutil.which("objdump"):
        print("skipped: no objdump")
        return 0
    bad = seen = 0
    with tempfile.TemporaryDirectory() as d:
        for k in range(16):
            src, exe = os.path.join(d, "a.vibe"), os.path.join(d, "a")
            with open(src, "w") as f:
                f.write(SRC % "".join("  p[%d] = 0\n" % (i * 200) for i in range(k)))
            subprocess.run([VIBEC, src, "-o", exe], check=True)
            out = subprocess.run([exe], capture_output=True, text=True, timeout=60)
            if (out.returncode, out.stdout) != (0, "669\n"):
                print("FAIL %d: exit %d, printed %r" % (k, out.returncode, out.stdout))
                bad += 1
            for a, jumped in sorted(loop_heads(exe).items()):
                seen += jumped
                if jumped and a % 16:
                    print("FAIL %d: loop head at %x, after a jump, is not on a 16-byte boundary" % (k, a))
                    bad += 1
    if not seen:
        print("FAIL: no loop head after a jump in any of the programs; the test looks at nothing")
        bad += 1
    print("loop heads after a jump: %d, bad=%d" % (seen, bad))
    return bad != 0


sys.exit(main())
