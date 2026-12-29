"""Text dumps of each compiler pass, for `vibec --dump=<pass>`.

The format is the contract in docs/plans/dump-format.md. The Vibe port of the
compiler must print the same bytes, so keep this file plain and exact.
"""

import os
import struct
import sys

from . import ast_ as A
from .front import Front, build_front
from .ir import Func, Slot
from .lexer import lex
from .opt import prune, optimise
from .parser import parse
from .regalloc import allocate, all_memory
from .types import Type
from .x64 import GP_NAMES

DUMPS = ("tokens", "ast", "ir0", "ir", "ra")


def fmt(x):
    """One value, in the shared format of dump-format.md."""
    if x is None:
        return "_"
    if x is True or x is False:
        return "T" if x else "F"
    if isinstance(x, int):
        return str(x)
    if isinstance(x, float):
        return "f%016x" % struct.unpack(">Q", struct.pack(">d", x))[0]
    if isinstance(x, str):
        return '"' + _str_body(x) + '"'
    if isinstance(x, (bytes, bytearray)):
        return 'b"' + _bytes_body(x) + '"'
    if isinstance(x, Type):
        return str(x)
    if isinstance(x, Slot):
        return "s%d" % x.idx
    if isinstance(x, Func):
        return fmt(x.name)
    if isinstance(x, list):
        return "[" + ", ".join(fmt(i) for i in x) + "]"
    if isinstance(x, tuple):
        return "(" + ", ".join(fmt(i) for i in x) + ")"
    if isinstance(x, (set, frozenset)):
        return "{" + ", ".join(fmt(i) for i in sorted(x)) + "}"
    if isinstance(x, dict):
        return "{" + ", ".join("%s: %s" % (fmt(k), fmt(v)) for k, v in x.items()) + "}"
    raise TypeError("no dump format for a %s" % type(x).__name__)


def _str_body(s):
    out = []
    for ch in s:
        n = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif n < 0x20 or n == 0x7f:
            out.append("\\x%02x" % n)
        else:
            out.append(ch)
    return "".join(out)


def _bytes_body(b):
    out = []
    for n in b:
        if n == 0x5c:
            out.append("\\\\")
        elif n == 0x22:
            out.append('\\"')
        elif 0x20 <= n <= 0x7e:
            out.append(chr(n))
        else:
            out.append("\\x%02x" % n)
    return "".join(out)


# ---------------------------------------------------------------- tokens

def tokens_lines(src, name):
    out = []
    for t in lex(src, name):
        head = "%d:%d %s" % (t.line, t.col, t.kind)
        if t.kind in ("ID", "P"):
            out.append(head + " " + t.val)
        elif t.kind == "INT":
            out.append(head + " " + str(t.val))
        elif t.kind in ("FLT", "STR"):
            out.append(head + " " + fmt(t.val))
        elif t.kind in ("NL", "EOF"):
            out.append(head)
        else:
            raise ValueError("no dump format for token kind %s" % t.kind)
    return out


# ---------------------------------------------------------------- ast

def _has_node(v):
    if isinstance(v, A.Node):
        return True
    if isinstance(v, (list, tuple)):
        return any(_has_node(i) for i in v)
    return False


def _ast_node(node, col, head, out):
    # `head` is "" or "- " (a list item); the fields sit two columns in from the node's column
    out.append("%s%s%s %d:%d" % (" " * col, head, node.NAME, node.line, node.col))
    pad = " " * (col + 2)
    for f in type(node).__slots__:
        v = getattr(node, f)
        if _has_node(v):
            out.append("%s%s:" % (pad, f))
            _ast_value(v, col + 4, out)
        else:
            out.append("%s%s: %s" % (pad, f, fmt(v)))


def _ast_value(v, col, out):
    if isinstance(v, A.Node):
        _ast_node(v, col, "", out)
    else:
        out.append("%s[%d]" % (" " * col, len(v)))
        for item in v:
            _ast_item(item, col, out)


def _ast_item(item, col, out):
    if isinstance(item, A.Node):
        _ast_node(item, col, "- ", out)
    elif isinstance(item, (list, tuple)):
        out.append("%s- [%d]" % (" " * col, len(item)))
        for sub in item:
            _ast_item(sub, col + 2, out)
    else:
        out.append("%s- %s" % (" " * col, fmt(item)))


def ast_lines(path, src, include_dirs):
    generics = Front(include_dirs).scan_generics(path, set())
    decls = parse(src, os.path.basename(path), generics, os.path.dirname(os.path.abspath(path)))
    out = []
    for d in decls:
        _ast_node(d, 0, "", out)
    return out


# ---------------------------------------------------------------- ir

def _ins_line(i):
    ops = [i.a, i.b, i.c, i.d, i.e]
    while ops and ops[-1] is None:
        ops.pop()
    text = " ".join([i.op] + [fmt(o) for o in ops])
    return text if i.op == "label" else "  " + text


def _fn_ir_lines(f):
    out = ["fn %s" % f.name]
    for name, ty, home in f.params:
        out.append("  param %s %s %s" % (name, fmt(ty), fmt(home)))
    out.append("  ret %s%s" % (fmt(f.ret), " sret" if f.sret else ""))
    out.append("  vregs %s" % fmt(f.nvreg))
    if f.float_vregs:
        out.append("  float " + " ".join(fmt(v) for v in sorted(f.float_vregs)))
    if f.vec_vregs:
        out.append("  vec " + " ".join("%s:%s" % (fmt(v), fmt(f.vec_vregs[v]))
                                       for v in sorted(f.vec_vregs)))
    for s in f.slots:
        out.append("  slot s%d %s %s %s %s" % (s.idx, fmt(s.size), fmt(s.align),
                                              fmt(s.off), fmt(s.name)))
    out.append("  calls %s" % fmt(f.calls))
    for i in f.ins:
        out.append(_ins_line(i))
    return out


def ir_lines(fe, prog):
    gtypes = {label: ty for (ty, label, _) in fe.globals.values()}
    out = ["entry %s" % fmt(prog.entry), "wide_vectors %s" % fmt(prog.wide_vectors)]
    for label, (_, _, init) in prog.globals.items():
        out.append("global %s %s %s %s" % (label, fmt(gtypes[label]), fmt(init),
                                           fmt(init is None)))
    for label, blob in prog.rodata:
        out.append("rodata %s %s" % (label, fmt(blob)))
    for name, (lib, params, ret, variadic, csym) in prog.externs.items():
        out.append("extern %s %s %s %s %s %s" % (name, lib, fmt(params), fmt(ret),
                                                  fmt(variadic), fmt(csym)))
    for f in prog.funcs:
        out.append("")
        out.extend(_fn_ir_lines(f))
    return out


# ---------------------------------------------------------------- ra

def _ra_lines(f, opt):
    loc, callee = allocate(f) if opt else all_memory(f)
    out = ["", "fn %s" % f.name]
    for v in sorted(loc):
        kind = loc[v][0]
        if kind == "r":
            out.append("  v%d r %s" % (v, GP_NAMES[loc[v][1]]))
        elif kind == "x":
            out.append("  v%d x xmm%d" % (v, loc[v][1]))
        elif kind == "m":
            out.append("  v%d m" % v)
        else:
            raise ValueError("no dump format for allocation kind %s" % kind)
    if callee:
        out.append("  saved " + " ".join(GP_NAMES[r] for r in sorted(callee)))
    return out


# ---------------------------------------------------------------- entry

def dump_text(kind, path, include_dirs, check=False, opt=True):
    """The dump of the root file path as one string. Raises LexError, ParseError or
    CheckError the same way a normal compile does."""
    # a long integer constant prints in full, however many digits it has
    if hasattr(sys, "set_int_max_str_digits"):
        sys.set_int_max_str_digits(0)
    with open(path, "r", encoding="utf-8") as fh:
        src = fh.read()
    name = os.path.basename(path)
    if kind == "tokens":
        lines = tokens_lines(src, name)
    elif kind == "ast":
        lines = ast_lines(path, src, include_dirs)
    else:
        fe, prog = build_front(path, include_dirs, check)
        if kind == "ir0":
            lines = ir_lines(fe, prog)
        else:
            prune(prog)
            if opt:
                optimise(prog)
            if kind == "ir":
                lines = ir_lines(fe, prog)
            else:
                lines = []
                for f in prog.funcs:
                    lines.extend(_ra_lines(f, opt))
    if not lines:
        return ""
    return "\n".join(lines) + "\n"
