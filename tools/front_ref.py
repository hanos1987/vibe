#!/usr/bin/env python3
"""Reference for `vibec --dump=decls`: what the front end's collect() leaves behind.

This runs the Python front end (vibelang/, stage 0) directly, not the vibec entry, so it does
not change when vibec switches to the native compiler.

  python3 tools/front_ref.py prog.vibe [-I dir]... [--json]

Runs the steps build_front() runs, up to and including collect(): load (includes, namespaces),
then collect (types, constants, globals, function signatures). It does not lower functions.
The search folders are the ones cli.py builds: -I folders, then VIBE_PATH, then the stdlib.
On success the dump goes to stdout and the exit status is 0. On a CheckError, ParseError or
LexError the error prints exactly as cli.report_error prints it (stderr, or the JSON list on
stdout with --json) and the exit status is 1. Only the standard library and vibelang are used.

Dump format (UTF-8, one fact per line, `\\n` line ends, a final `\\n`). Values use dump.py's
fmt(): ints decimal, floats `f` + 16 hex digits, strings quoted, bytes b"..", None as `_`,
types as str(t). Sections are printed in this order, each in the order the dict or list holds
its entries (insertion order):

  namespace <fmt(ns)>                    the namespaced includes seen, sorted by name
  type <fmt(key)> <struct|sum> <size> <align> <T|F complete>   fe.types, key is the type name
                                         or Name<args>; a sum's `size` is its size
  template <fmt(template)> <fmt(targs)> only for an instance Name<args>: the template name
                                         and the argument types, as str
  field <fmt(name)> <type> <offset>      a struct's fields, one line each, in order
  variant <fmt(name)> <fmt(types)> <fmt(offsets)>   a sum's variants, one line each, in order
  tmpl <fmt(name)> <fmt(file)> <struct|sum> <fmt(tparams)>   fe.ttypes (generic struct/sum)
  tfn <fmt(name)> <fmt(file)> <fmt(tparams)>            fe.tfns (generic function)
  fn <fmt(name)> <fmt(params)> <ret>     fe.fns: the signature of each function and extern
  extern <fmt(name)> <fmt(lib)> <fmt(params)> <ret> <T|F variadic> <fmt(csym)>   prog.externs
  global <fmt(name)> <type> <fmt(label)> <T|F mut>     fe.globals, the `__sp` builtin first
  gdata <fmt(label)> <size> <align> <fmt(init)>        prog.globals: init bytes or None
  const <fmt(name)> <type> <fmt(value)>  fe.constants: an int, or a float for a float constant
  fconst <fmt(name)> <fmt(value)>        fe.fconstants (float $$ constants)
  reloc <fmt(label)> <at> <ro|fn> <fmt(what)>   fe.startup; `what` is the rodata label, or the
                                         name of the function for a fn reference
  rodata <fmt(label)> <fmt(bytes)>       prog.rodata, in order
  decl <fmt(file)> <ClassName> <fmt(name)>   fe.decls left after collect (non-generic)

Floats: an int that Python can't turn into a float (too big) is inf, as const_float makes it.
Ints print in full however many digits they have.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vibelang import cli                               # noqa: E402
from vibelang.dump import fmt                          # noqa: E402
from vibelang.front import CheckError, Front           # noqa: E402
from vibelang.lexer import LexError                    # noqa: E402
from vibelang.parser import ParseError                 # noqa: E402


def decls_lines(fe, prog):
    out = []
    for ns in sorted(fe.namespaces):
        out.append("namespace %s" % fmt(ns))
    for key, ty in fe.types.items():
        kind = "struct" if ty.kind == "struct" else "sum"
        out.append("type %s %s %s %s %s" % (fmt(key), kind, fmt(ty.size), fmt(ty.align),
                                            fmt(ty.complete)))
        if getattr(ty, "template", None) is not None:
            out.append("template %s %s" % (fmt(ty.template), fmt([str(a) for a in ty.targs])))
        if kind == "struct":
            for (n, t, o) in ty.fields:
                out.append("field %s %s %s" % (fmt(n), fmt(t), fmt(o)))
        else:
            for (n, ts, offs) in ty.variants:
                out.append("variant %s %s %s" % (fmt(n), fmt(ts), fmt(offs)))
    for name, (fname, d) in fe.ttypes.items():
        out.append("tmpl %s %s %s %s" % (fmt(name), fmt(fname),
                                         "struct" if type(d).__name__ == "StructDecl" else "sum",
                                         fmt(list(d.tparams))))
    for name, (fname, d) in fe.tfns.items():
        out.append("tfn %s %s %s" % (fmt(name), fmt(fname), fmt(list(d.tparams))))
    for name, ft in fe.fns.items():
        out.append("fn %s %s %s" % (fmt(name), fmt(ft.params), fmt(ft.ret)))
    for name, (lib, ps, rt, variadic, csym) in prog.externs.items():
        out.append("extern %s %s %s %s %s %s" % (fmt(name), fmt(lib), fmt(ps), fmt(rt),
                                                  fmt(variadic), fmt(csym)))
    for name, (ty, label, mut) in fe.globals.items():
        out.append("global %s %s %s %s" % (fmt(name), fmt(ty), fmt(label), fmt(mut)))
    for label, (size, align, init) in prog.globals.items():
        out.append("gdata %s %s %s %s" % (fmt(label), fmt(size), fmt(align), fmt(init)))
    for name, (ty, val) in fe.constants.items():
        out.append("const %s %s %s" % (fmt(name), fmt(ty), fmt(val)))
    for name, val in fe.fconstants.items():
        out.append("fconst %s %s" % (fmt(name), fmt(val)))
    for (label, at, kind, what, _d) in fe.startup:
        what_text = what.name if kind == "fn" else what
        out.append("reloc %s %s %s %s" % (fmt(label), fmt(at), kind, fmt(what_text)))
    for label, blob in prog.rodata:
        out.append("rodata %s %s" % (fmt(label), fmt(blob)))
    for fname, d in fe.decls:
        out.append("decl %s %s %s" % (fmt(fname), type(d).__name__, fmt(d.name)))
    return out


def main(argv):
    # a long integer constant prints in full, however many digits it has
    if hasattr(sys, "set_int_max_str_digits"):
        sys.set_int_max_str_digits(0)
    as_json = False
    incdirs = []
    src = None
    i = 0
    while i < len(argv):
        x = argv[i]
        if x == "-I":
            i += 1
            incdirs.append(argv[i])
        elif x == "--json":
            as_json = True
        elif x in ("-O0", "--check"):
            pass
        elif x.startswith("-"):
            sys.stderr.write("front_ref: unknown option %s\n" % x)
            return 2
        else:
            src = x
        i += 1
    if src is None:
        sys.stderr.write("usage: front_ref.py prog.vibe [-I dir]... [--json]\n")
        return 2
    search = incdirs + [d for d in os.environ.get("VIBE_PATH", "").split(":") if d]
    search.append(cli.stdlib_dir())
    fe = Front(search)
    fe.root = os.path.abspath(src)
    try:
        fe.load(src)
        fe.collect()
    except (LexError, ParseError, CheckError) as e:
        cli.report_error(e, as_json)
        return 1
    prog = fe.prog
    lines = decls_lines(fe, prog)
    sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
