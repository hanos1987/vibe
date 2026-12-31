#!/usr/bin/env python3
"""Sources that crashed the compiler end in one message and exit 1, and nothing that compiled
is refused.

  python3 tests/test_compiler_crashes.py

Two faults. A left side that is not a place was used as if it had a type. And deep nesting ran
the compiler out of stack: now it says "nested too deep". There is no fixed number of levels;
it goes as far as the stack the system gives. Linux only (it sets stack limits); for Windows
and macOS see tests/deep_halving.py.
"""

import os
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VIBEC = os.environ.get("VIBEC") or os.path.join(ROOT, "vibec")
WASMRUN = os.path.join(ROOT, "tools", "wasmrun.mjs")
BUILDS = ([], ["-O0"], ["--target=wasm"], ["--backend=c"])

# reduced from a fuzzed source: the compiler crashed where it should have said this
NOT_A_PLACE = '''<<"heap.vibe"
%Pt { x s64, y s64 }
@! () s64 {
  $~ ps %Vec<%Pt> = vnew()
  ?? ps.vlast() {
    |Some(p) {
    }
    |None {
    }
  }
  pnl(s64(im.iget(7, 0)))= bnew()
}
'''

# pnl gives no value. Some uses of that as a value compiled in 0.6.0, and still do, until a later
# version refuses them: each of these prints 5
VOID_PRE = '''<<"heap.vibe"
@ vp (x v) v { }
@ gid<T> (x T) T { ^ x }
%V { a v, b s64 }
'''
VOID_USED = ("vp(pnl(5))", "s64(pnl(5))", "$ a = s64(pnl(5))", "$ a = u8(pnl(5))", "$ a = [pnl(5)]",
             "gid(pnl(5))", "$ a %V = %V{ a: pnl(5), b: 1 }")

# a shader function built for the CPU (help, called by an entry and by @!) has vregs like any other
VOID_SHADER = '''<<"heap.vibe"
@ nf (x s32) v {
    ^
}
@ help (i s32) s32 {
    $ a s32 = s32(nf(i))
    ^ a + 5
}
@\\compute(1, 1, 1) bake (gid uvec3 \\global_id) v {
    $ a s32 = help(1)
}
@! () s64 {
    \\print("{}\\n", help(1))
    ^ 0
}
'''
# every kind of value that is not there, in every use: whether it compiles is another matter, but
# the compiler must not crash, and no register below 0 may reach the IR (the passes index by it)
MATRIX_PRE = '''<<"std.vibe"
<<"heap.vibe"
@ nf (x s64) v { }
@ vp (x v) v { }
@ gid<T> (x T) T { ^ x }
@ gv<T> (x T) v { }
%V { a v, b s64 }
%| W { |A(v), |B }
$~ gg v
$~ g s64 = 0
$~ gi s64 = 0
'''
MATRIX_VALUES = ("nf(1)", "\\pause()", "\\print(\"x\")", "\\eprint(\"x\")", "\\store(&g, 1)", "fp(1)",
                 "pnl(1)", "ps(\"a\")", "\\select(nf(1), nf(2), g == 0)", "gv(1)")
MATRIX_USES = ("s64(E)", "$ a = s64(E)", "$ a = u8(E)", "$ a = f64(E)", "$ a = b(E)", "$ a = *u8(E)",
               "$ a = f32x4(E)", "[E]", "$ a = [E]", "$ a = [E, E]", "vp(E)", "gid(E)", "$ a = gid(E)",
               "$ a %V = %V{ a: E, b: 1 }", "$ a %W = %W|A(E)", "gg = E", "$ a = E == E", "? E < E { }",
               "\\print(\"{c}\", E)", "$ a = \\select(E, E, g == 0)", "$ a = &E", "$ a = E'",
               "$ a = E[0]", "$ a = E.q", "$ a = -E", "? !E { }", "$ a = E + 1", "gi += E")


def matrix():
    for value in MATRIX_VALUES:
        for use in MATRIX_USES:
            body = "    $ fp @(s64)v = @nf\n    " + use.replace("E", value) + "\n    ^ 0\n"
            yield use, value, MATRIX_PRE + "@! () s64 {\n" + body + "}\n"


def vreg_operands():
    """For each IR instruction, which operands are registers: the compiler's own tables."""
    ir = open(os.path.join(ROOT, "compiler", "ir.vibe")).read()
    opt = open(os.path.join(ROOT, "compiler", "opt.vibe")).read()
    number = {k: int(v) for k, v in re.findall(r"\$\$ (OP_\w+) s64 = (\d+)", ir)}

    def table(name):
        text = re.search(r"\$ %s \[\d+\]s64 = \[(.*?)\]" % name, opt, re.S).group(1)
        return [int(x) for x in text.replace("\n", " ").split(",")]

    defines, uses = table("OPT_DEF_O1"), table("OPT_USE_SLOT")
    ops = {}
    for name, op in re.findall(r'seq\(t, "(\w+)"\) \{\s*\^ (OP_\w+)', ir):
        k = number[op]
        ops[name] = [1] * defines[k] + [c for c in uses[4 * k:4 * k + 4] if c]
    return ops


def below_zero(dump, ops):
    """The instructions of an IR dump that name a register below 0."""
    bad = []
    for line in dump.split("\n"):
        if not line.startswith("  "):
            continue
        stack = [[]]
        for t in re.findall(r'b?"(?:\\.|[^"\\])*"|\[|\]|[^\s\[\]]+', line):
            if t == "[":
                stack.append([])
            elif t == "]":
                stack[-2].append(stack.pop())
            else:
                stack[-1].append(t)
        words = stack[0]
        o = words[1:] + ["_"] * 5
        regs = []
        for c in ops.get(words[0], []):
            if c <= 4:
                regs.append(o[c - 1])
            elif c == 8:
                regs.append(o[4])
            else:
                items = o[1] if c == 5 else o[2]
                regs += items if c == 7 else items[:1]
        if any(isinstance(r, str) and r.startswith("-") for r in regs):
            bad.append(line.strip())
    return bad


# shape: how deep the compiler of 0.6.0 went with the usual 8 MB stack
OLD = {
    "brackets": 1356, "unary minus": 1164, "not": 1164, "complement": 1164, "array literal": 1356,
    "index": 1244, "cast": 1356, "pointer cast": 1356, "call": 1100, "generic call": 790,
    "generic call with types": 553, "call of a pointer": 896, "method call": 922,
    "intrinsic": 850, "struct value": 918, "if": 2352, "else": 2348, "loop": 2348, "for": 1940,
    "match": 1344, "pointer type": 2308, "array type": 2308, "generic type": 1776,
    "generic pointer type": 1004, "function parameter type": 2228, "function result type": 2308,
    "constant brackets": 1356, "constant minus": 1772, "right brackets": 1352,
    "left brackets": 1356, "sum": 1584, "and": 1580, "or": 1580, "constant sum": 1776,
    "global sum": 1776, "fields": 2028, "method chain": 1856,
    "else if": 2488,
}


def main(body, pre=""):
    return pre + "@! () s64 {\n" + body + "}\n"


def around(n, a, b, core):
    return a * n + core + b * n


def program(kind, n):
    """A program that nests or chains one thing n times (n even), and its exit status."""
    x = "    $~ x s64 = 1\n"
    t = x + "    $ t b = (x == 1)\n"
    f = "@ f (a s64) s64 { ^ a }\n"
    g = "@ g<T> (a T) T { ^ a }\n"

    def ret(value, status, pre="", head=x):
        return main(head + "    ^ " + value + "\n", pre), status

    def block(a, b, core="    x = 7\n"):
        return main(x + around(n, a, b, core) + "    ^ x\n"), 7

    def typed(decl, pre=""):
        return main("    $ y " + decl + "\n    ^ 4\n", pre), 4

    def made(value, pre="", head=""):
        return main(head + "    $ y = " + value + "\n    ^ 3\n", pre), 3

    if kind == "brackets":
        return ret(around(n, "(", ")", "x"), 1)
    if kind == "unary minus":
        return ret("- " * n + "x", 1)
    if kind == "not":
        return main(t + "    ? " + "! " * n + "t {\n        ^ 1\n    }\n    ^ 0\n"), 1
    if kind == "complement":
        return ret("~ " * n + "x", 1)
    if kind == "array literal":
        return made(around(n, "[", "]", "1"))
    if kind == "index":
        return ret(around(n, "a[", "]", "0") + " + 5", 5, head="    $ a [2]s64 = [0, 0]\n")
    if kind == "cast":
        return ret(around(n, "s64(", ")", "x"), 1)
    if kind == "pointer cast":
        return ret("s64(" + around(n, "*u8(", ")", "0") + ") + 9", 9)
    if kind == "call":
        return ret(around(n, "f(", ")", "x"), 1, f)
    if kind == "generic call":
        return ret(around(n, "g(", ")", "x"), 1, g)
    if kind == "generic call with types":
        return ret(around(n, "g<s64>(", ")", "x"), 1, g)
    if kind == "call of a pointer":
        return ret(around(n, "h(", ")", "x"), 1, f, x + "    $ h @(s64)s64 = @f\n")
    if kind == "method call":
        return ret(around(n, "1.f(", ")", "x"), 1, "@ f (a s64, c s64) s64 { ^ a }\n")
    if kind == "intrinsic":
        return ret("s64(" + around(n, "\\popcnt(", ")", "1") + ")", 1)
    if kind == "struct value":
        return ret(around(n, "%P{ a: ", " }.a", "x"), 1, "%P { a s64 }\n")
    if kind == "if":
        return block("    ? x == 1 {\n", "    }\n")
    if kind == "else":
        return block("    ? x == 0 {\n    } : {\n", "    }\n")
    if kind == "loop":
        return block("    * x == 1 {\n", "    }\n")
    if kind == "for":
        head = "".join("    * i%d 0 1 {\n" % i for i in range(n))
        return main(x + head + "    x = 7\n" + "    }\n" * n + "    ^ x\n"), 7
    if kind == "match":
        return main(x + "    $ s = %S|B\n" + around(n, "    ?? s {\n    |_ {\n", "    }\n    }\n",
                                                  "    x = 7\n") + "    ^ x\n",
                    "%| S { |A, |B }\n"), 7
    if kind == "pointer type":
        return typed("*" * n + "s64 = 0")
    if kind == "array type":
        return typed("[1]" * n + "s64")
    if kind == "generic type":
        return typed("%G<" * n + "s64" + ">" * n, "%G<T> { a T }\n")
    if kind == "generic pointer type":
        return typed("*%G<" * n + "s64" + " >" * n, "%G<T> { a T }\n")
    if kind == "function parameter type":
        return typed("@(" * n + "s64" + ")v" * n)
    if kind == "function result type":
        return typed("@()" * n + "v")
    if kind == "constant brackets":
        return ret("N & 255", (n + 1) & 255, "$$ N s64 = " + around(n, "(1 + ", ")", "1") + "\n")
    if kind == "constant minus":
        return ret("N", 1, "$$ N s64 = " + "- " * n + "1\n")
    if kind == "right brackets":
        return ret("(" + around(n, "(x + ", ")", "x") + ") & 255", (n + 1) & 255)
    if kind == "left brackets":
        return ret("(" + around(n, "(", " + x)", "x") + ") & 255", (n + 1) & 255)
    if kind == "sum":
        return ret("(" + " + ".join(["x"] * n) + ") & 255", n & 255)
    if kind in ("and", "or"):
        op = " && " if kind == "and" else " || "
        return main(t + "    ? " + op.join(["t"] * n) + " {\n        ^ 1\n    }\n    ^ 0\n"), 1
    if kind == "constant sum":
        return ret("N & 255", n & 255, "$$ N s64 = " + " + ".join(["1"] * n) + "\n")
    if kind == "global sum":
        return ret("N & 255", n & 255, "$ N s64 = " + " + ".join(["1"] * n) + "\n")
    if kind == "fields":
        return ret("m" + ".p" * n + ".v", 1, "%N { p *%N, v s64 }\n",
                   "    $ m %N = %N{ p: 0, v: 1 }\n    m.p = &m\n")
    if kind == "call chain":
        # no function type can return itself, so a long chain never compiled
        return ret("f" + "()" * n, 0, "@ f () s64 { ^ 0 }\n")
    if kind == "method chain":
        return ret("1" + ".f()" * n, 1, f)
    if kind == "else if":
        arms = "".join("    } : ? x == %d {\n        ^ %d\n" % (i, i & 255) for i in range(1, n))
        return main(x + "    ? x == 0 {\n        ^ 0\n" + arms + "    } : {\n    }\n    ^ 9\n"), 1
    raise ValueError(kind)


# the environment comes off the stack, so the tests give a small one, the same everywhere
ENV = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR") if k in os.environ}


def stack(kib):
    def limit():
        hard = resource.getrlimit(resource.RLIMIT_STACK)[1]
        resource.setrlimit(resource.RLIMIT_STACK, (kib * 1024, hard))
        # a compiler with a broken heap can ask for all the memory there is
        resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))
    return limit


class CrashTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="vibe-crash-")
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.src = os.path.join(self.tmp, "a.vibe")
        self.out = os.path.join(self.tmp, "a.out")

    def compile(self, text, flags=(), kib=8192, env=None):
        with open(self.src, "w") as f:
            f.write(text)
        return subprocess.run([VIBEC, self.src, "-o", self.out] + list(flags), capture_output=True,
                              text=True, errors="replace", timeout=120, preexec_fn=stack(kib),
                              env=ENV if env is None else env)

    def run_program(self):
        return subprocess.run([self.out], capture_output=True, timeout=60).returncode

    def message(self, r, part):
        self.assertEqual(r.returncode, 1, r.stderr[:500])
        lines = r.stderr.strip().split("\n")
        self.assertEqual(len(lines), 1, r.stderr[:500])
        self.assertIn(part, lines[0])

    def works(self, kind, n, kib=8192, env=None):
        text, status = program(kind, n)
        r = self.compile(text, kib=kib, env=env)
        self.assertEqual(r.returncode, 0, r.stderr[:500])
        self.assertEqual(self.run_program(), status)

    def test_not_a_place(self):
        for flags in BUILDS:
            with self.subTest(flags=flags):
                self.message(self.compile(NOT_A_PLACE, flags), "not assignable")

    def test_void_uses_that_compiled(self):
        builds = [([], [self.out]), (["-O0"], [self.out])]
        if shutil.which("node"):
            builds.append((["--target=wasm"], ["node", WASMRUN, self.out]))
        for use in VOID_USED:
            for flags, run in builds:
                with self.subTest(use=use, flags=flags):
                    r = self.compile(main("    " + use + "\n    ^ 0\n", VOID_PRE), flags)
                    self.assertEqual(r.returncode, 0, r.stderr[:500])
                    p = subprocess.run(run, capture_output=True, timeout=60)
                    self.assertEqual((p.returncode, p.stdout), (0, b"5\n"))

    def test_void_value_in_a_shader_function(self):
        builds = [[], ["-O0"]] + ([["--backend=c"]] if shutil.which("gcc") else [])
        for flags in builds:
            with self.subTest(flags=flags):
                r = self.compile(VOID_SHADER, flags)
                self.assertEqual(r.returncode, 0, r.stderr[:500])
                p = subprocess.run([self.out], capture_output=True, timeout=60)
                self.assertEqual((p.returncode, p.stdout), (0, b"5\n"))

    def test_void_values_never_crash(self):
        for use, value, text in matrix():
            for flags in ([], ["-O0"], ["--target=wasm"], ["--emit-c"]):
                with self.subTest(use=use, value=value, flags=flags):
                    r = self.compile(text, flags)
                    self.assertIn(r.returncode, (0, 1), r.stderr[:500])

    def test_void_values_leave_no_register_below_zero(self):
        ops = vreg_operands()
        self.assertEqual(below_zero('  cvt 1 -1 v s64\n  call _ "f" [-1] [F] F\n  const 2 -1\n', ops),
                         ['cvt 1 -1 v s64', 'call _ "f" [-1] [F] F'])
        dumped = 0
        for use, value, text in matrix():
            for flags in (["--dump=ir0"], ["--dump=ir"], ["--target=wasm", "--dump=ir0"],
                          ["--target=wasm", "--dump=ir"]):
                r = self.compile(text, flags)
                if r.returncode == 0:
                    dumped += 1
                    with self.subTest(use=use, value=value, flags=flags):
                        self.assertEqual(below_zero(r.stdout, ops)[:3], [])
        self.assertGreater(dumped, 500)

    def test_brackets_that_compiled(self):
        self.works("brackets", 1300)

    def test_every_shape_that_compiled(self):
        for kind, old in OLD.items():
            with self.subTest(kind=kind):
                self.works(kind, int(old * 0.9) // 2 * 2)

    def test_too_deep(self):
        for kind, old in OLD.items():
            with self.subTest(kind=kind):
                self.message(self.compile(program(kind, old * 3)[0]), "nested too deep")

    def test_too_deep_names_the_included_file(self):
        def add(x):
            return " + ".join([x] * 4000)

        call = main("    ^ f(1)\n", '<<"lib.vibe"\n')
        fn = "@ f (x s64) s64 {\n    ^ %s\n}\n" % add("x")
        shader = ("\\storage(0, 0, rw) buf [1]u32\n@\\compute(1, 1, 1) bake (gid uvec3 \\global_id) v {\n"
                  "    buf[0] = %s\n}\n" % add("gid.x"))
        cases = (
            ("sum", call, {"lib.vibe": fn}, []),
            ("json", call, {"lib.vibe": fn}, ["--json"]),
            ("constant", main("    ^ N\n", '<<"lib.vibe"\n'), {"lib.vibe": "$$ N s64 = %s\n" % add("1")}, []),
            ("generic", call, {"lib.vibe": fn.replace("f (x s64) s64", "f<T> (x T) T")}, []),
            ("namespace", main("    ^ n.f(1)\n", '<<"mid.vibe" n\n'),
             {"mid.vibe": '<<"lib.vibe"\n', "lib.vibe": fn}, []),
            ("wgsl", main('    $ s %Str = \\wgsl("lib.vibe")\n    ^ 0\n'), {"lib.vibe": shader}, []),
        )
        for name, text, files, flags in cases:
            with self.subTest(name):
                for f, body in files.items():
                    with open(os.path.join(self.tmp, f), "w") as out:
                        out.write(body)
                r = self.compile(text, flags)
                self.assertEqual(r.returncode, 1, r.stderr[:500])
                said = r.stdout + r.stderr
                self.assertIn("nested too deep", said)
                self.assertIn("lib.vibe", said)

    def test_long_call_chain(self):
        self.message(self.compile(program("call chain", 8000)[0]), "nested too deep")

    def test_too_deep_in_each_build(self):
        for flags in BUILDS + (["--dump=ast"], ["--check"]):
            with self.subTest(flags=flags):
                r = self.compile(program("brackets", 5000)[0], flags)
                self.message(r, "a.vibe:3:")
                self.assertIn("nested too deep", r.stderr)

    def test_small_stack(self):
        self.message(self.compile(program("brackets", 5000)[0], kib=1024), "nested too deep")
        self.works("brackets", 100, kib=1024)

    def test_large_stack(self):
        hard = resource.getrlimit(resource.RLIMIT_STACK)[1]
        if hard != resource.RLIM_INFINITY and hard < 65536 * 1024:
            self.skipTest("the hard stack limit is below 64 MB")
        self.works("brackets", 8000, kib=65536)

    def test_large_environment(self):
        # about 1 MB of the 8 MB stack goes to the environment before the compiler starts
        env = dict(ENV)
        for i in range(10):
            env["VIBE_TEST_FILL%d" % i] = "x" * 100000
        self.message(self.compile(program("brackets", 1300)[0], env=env), "nested too deep")
        self.works("brackets", 1000, env=env)


if __name__ == "__main__":
    unittest.main()
