"""VIBE front end: resolve declarations, type-check, and lower to IR.

Checking and lowering happen in one walk. Aggregate values are represented by
their address; scalars live in virtual registers.
"""

import math
import os
import re
import struct

from . import ast_ as A
from . import names
MODNAMES = names
from . import ir
from .parser import parse
from .types import (VOID, BOOL, S8, S16, S32, S64, U8, U16, U32, U64, F32, F64,
                    PRIMS, ArrT, FnT, IntT, PtrT, StructT, SumT, Type)


class CheckError(Exception):
    pass


class SourceEncodingError(CheckError):
    """A source file whose bytes are not valid UTF-8. cli.py prints it as one plain line."""


def read_source(path):
    """The text of a .vibe file, read as UTF-8 whatever the locale is."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except UnicodeDecodeError:
        raise SourceEncodingError("vibec: not valid UTF-8: %s" % os.path.abspath(path))


def isfp(t):
    """Does a value of this type travel in an xmm register?"""
    return t.kind in ("float", "vec")


def f32_fits(v):
    """Does v fit an f32? Past its range (or inf) it does not: a literal that
    big is an error, while a cast of one rounds to inf (see round32)."""
    try:
        struct.pack("<f", v)
    except OverflowError:
        return False
    return math.isfinite(v)


def round32(v):
    """v rounded to f32. Past the f32 range it is inf, as a run-time cast gives."""
    try:
        return struct.unpack("<f", struct.pack("<f", v))[0]
    except OverflowError:
        return float("inf") if v > 0 else float("-inf")


def int_float(v):
    """float(v) for an int constant. Too big for a float it is inf, as a cast gives."""
    try:
        return float(v)
    except OverflowError:
        return float("inf") if v > 0 else float("-inf")


def has_side_effects(e):
    if isinstance(e, (A.Call, A.CallP, A.Syscall, A.Intrinsic, A.Try)):
        return True
    for f in getattr(e, "__slots__", ()):
        x = getattr(e, f, None)
        if isinstance(x, A.Node) and has_side_effects(x):
            return True
        if isinstance(x, list) and any(
                isinstance(y, A.Node) and has_side_effects(y) for y in x):
            return True
    return False


INT_BIN = {"+", "-", "*", "/", "%", "&", "|", "^", "<<", ">>"}
CMP = {"==", "!=", "<", ">", "<=", ">="}
FLT_BIN = {"+", "-", "*", "/"}


class Scope:
    def __init__(self, parent=None):
        self.parent = parent
        self.names = {}

    def get(self, n):
        s = self
        while s:
            if n in s.names:
                return s.names[n]
            s = s.parent
        return None

    def put(self, n, v):
        self.names[n] = v


class Front:
    def __init__(self, include_dirs=()):
        self.prog = ir.Program()
        self.types = {}          # name -> StructT / SumT
        self.fns = {}            # name -> (FnT, ir.Func or None)
        self.globals = {}        # name -> (Type, label, mutable)
        self.constants = {}      # name -> (Type, int)  -- $$ comptime values
        self.include_dirs = list(include_dirs)
        self.root = None         # the program's own file, set by build()
        self.seen_files = set()
        self.gcache = {}
        self.namespaces = set()
        self.decls = []
        self.f = None            # current ir.Func
        self.scope = None
        self.loops = []
        self.tbind = {}         # type parameter -> Type, inside a generic
        self.ttypes = {}        # generic struct / sum templates
        self.tfns = {}          # generic function templates
        self.pending = []       # generic function instances to lower
        self.ninst = 0
        self.fconstants = {}    # $$ float constants
        self.startup = []       # addresses to store into globals at entry
        self.relocs = []
        self.check = False      # --check: bounds and divide-by-zero traps
        self.cur_ret = VOID
        self.cur_sret = None

        # Builtin string value type.
        st = StructT("Str")
        st.layout([("p", PtrT(U8)), ("n", S64)])
        self.types["Str"] = st
        self.str_t = st

        # __sp is filled in by the entry stub with the stack pointer the
        # kernel handed us. argc, argv and envp are read from there.
        self.globals["__sp"] = (PtrT(U8), "$g___sp", False)
        self.prog.globals["$g___sp"] = (8, 8, None)

    # -- errors --------------------------------------------------------------
    def newv(self, ty):
        """A fresh virtual register fit to hold a value of type ty."""
        f = self.f
        if ty.kind == "vec":
            v = f.vreg(True)
            f.vec_vregs[v] = ty
            if ty.size > 16:
                self.prog.wide_vectors = True
            return v
        return f.vreg(ty.kind == "float")

    def ld(self, addr, ty):
        f = self.f
        v = self.newv(ty)
        if ty.kind == "vec":
            f.emit("intr", v, "vload", [addr], None, ty)
        else:
            f.emit("load", v, addr, ty.size,
                   ty.kind == "int" and ty.signed, ty.kind == "float")
        return v

    def st(self, addr, v, ty):
        f = self.f
        if ty.kind == "vec":
            f.emit("intr", None, "vstore", [addr, v], None, ty)
        else:
            f.emit("store", addr, v, ty.size, ty.kind == "float")

    def err(self, node, msg):
        raise CheckError("%s:%d:%d: %s" % (
            (getattr(node, "_file", None) or self.file), node.line, node.col, msg))

    # -- loading -------------------------------------------------------------
    def search_dirs(self, here):
        """The folders an include is looked up in, in order: the including
        file's own folder, then the include folders."""
        return [here] + [os.path.abspath(x) for x in self.include_dirs]

    def include_path(self, here, inc):
        """The file an include name finds, or None."""
        for d in self.search_dirs(here):
            c = os.path.join(d, inc)
            if os.path.exists(c):
                return c
        return None

    def scan_generics(self, path, seen):
        """Names declared `@ name<...>` in a file or anything it includes.
        The parser needs them up front: only after such a name does `<`
        open a type-argument list rather than a comparison."""
        path = os.path.abspath(path)
        if path in seen or not os.path.exists(path):
            return set()
        seen.add(path)
        own, incs = self.scan_file(path)
        out = set(own)
        for c in incs:
            out |= self.scan_generics(c, seen)
        return out

    def scan_file(self, path):
        """The generic names a file declares itself, and the files it
        includes. Cached per file: `seen` is per call, so a cached result
        for the whole closure would depend on the call that filled it."""
        if path not in self.gcache:
            src = read_source(path)
            own = set(re.findall(r"(?m)^[ \t]*@[ \t]*(\w+)[ \t]*<", src))
            here = os.path.dirname(path)
            incs = []
            for inc in re.findall(r'(?m)^[ \t]*<<[ \t]*"([^"]+)"', src):
                c = self.include_path(here, inc)
                if c is not None:
                    incs.append(c)
            self.gcache[path] = (own, incs)
        return self.gcache[path]

    def load(self, path, ns=None, group=None):
        path = os.path.abspath(path)
        if (path, ns) in self.seen_files:
            return
        self.seen_files.add((path, ns))
        src = read_source(path)
        here = os.path.dirname(path)
        decls = parse(src, os.path.basename(path),
                      self.scan_generics(path, set()), here)
        # the program's own file is never a library file, even when it sits in an include folder
        std = path != self.root and any(path.startswith(os.path.abspath(x) + os.sep)
                                        for x in self.include_dirs)
        for d in decls:
            d._file = os.path.basename(path)
            d._std = std
        for d in decls:
            if isinstance(d, A.Include):
                c = self.include_path(here, d.path)
                if c is None:
                    raise CheckError("%s:%d: cannot find include %r; searched %s" %
                                     (os.path.basename(path), d.line, d.path,
                                      ", ".join(self.search_dirs(here))))
                if d.ns is not None and ns is None:
                    # a namespaced include: load its whole tree,
                    # then rename it in one go
                    if d.ns in self.namespaces:
                        raise CheckError(
                            "%s:%d: namespace %r is already in use"
                            % (os.path.basename(path), d.line, d.ns))
                    self.namespaces.add(d.ns)
                    grp = []
                    self.load(c, d.ns, grp)
                    only = [x for (_, x) in grp]
                    names.prefix(only, d.ns, names.declared(only))
                    self.decls.extend(grp)
                else:
                    self.load(c, ns, group)
            elif group is not None:
                group.append((os.path.basename(path), d))
            else:
                self.decls.append((os.path.basename(path), d))

    # -- type resolution -----------------------------------------------------
    def resolve(self, t, node=None):
        if isinstance(t, A.TName):
            if t.name in self.tbind:
                return self.tbind[t.name]
            if t.name in PRIMS:
                return PRIMS[t.name]
            if t.name in self.types:
                return self.types[t.name]
            self.err(t, "unknown type %r" % t.name)
        if isinstance(t, A.TPtr):
            return PtrT(self.resolve(t.to))
        if isinstance(t, A.TArr):
            n = t.n
            if isinstance(n, str):
                c = self.constants.get(n)
                if c is None:
                    self.err(t, "array length %r is not a $$ constant" % n)
                n = c[1]
            if n <= 0:
                self.err(t, "array length must be positive")
            if isinstance(n, float):
                self.err(t, "array length must be an integer constant")
            if n > (1 << 63) - 1:
                self.err(t, "array length %d is too big" % n)
            return ArrT(self.resolve(t.elem), n)
        if isinstance(t, A.TNamed):
            if t.targs:
                return self.inst_type(t)
            if t.name in self.ttypes:
                self.err(t, "%%%s is generic: write %%%s<type>"
                         % (t.name, t.name))
            if t.name in self.types:
                return self.types[t.name]
            self.err(t, "unknown type %%%s" % t.name)
        if isinstance(t, A.TFn):
            return FnT([self.resolve(p) for p in t.params],
                       self.resolve(t.ret))
        raise CheckError("internal: bad type node %r" % (t,))

    def inst_type(self, t):
        """The concrete type for %Name<args>, laid out on first use."""
        tmpl = self.ttypes.get(t.name)
        if tmpl is None:
            self.err(t, "%%%s is not a generic type" % t.name)
        fname, d = tmpl
        if len(t.targs) != len(d.tparams):
            self.err(t, "%%%s takes %d type argument(s), got %d"
                     % (t.name, len(d.tparams), len(t.targs)))
        args = [self.resolve(a) for a in t.targs]
        key = "%s<%s>" % (t.name, ",".join(str(a) for a in args))
        if key in self.types:
            return self.types[key]
        ty = StructT(key) if isinstance(d, A.StructDecl) else SumT(key)
        ty.template = t.name
        ty.targs = args
        self.types[key] = ty
        saved = (self.tbind, self.file)
        self.tbind = dict(zip(d.tparams, args))
        self.file = fname
        if isinstance(d, A.StructDecl):
            ty.layout([(n, self.resolve(x)) for (n, x) in d.fields])
        else:
            ty.layout([(n, [self.resolve(x) for x in ts])
                       for (n, ts) in d.variants])
        self.tbind, self.file = saved
        return ty

    def lit_type(self, e, want, kind):
        """The type named by a struct or sum literal. A generic name with no
        arguments takes them from the type the context expects."""
        if e.targs:
            ty = self.resolve(A.TNamed(e.tyname, e.targs,
                                       line=e.line, col=e.col))
        elif e.tyname in self.ttypes:
            if want is not None and getattr(want, "template", None) == e.tyname:
                ty = want
            else:
                self.err(e, "%%%s is generic: write %%%s<type>"
                         % (e.tyname, e.tyname))
        else:
            ty = self.types.get(e.tyname)
        if ty is None or ty.kind != kind:
            self.err(e, "unknown %s %%%s" % (
                "struct" if kind == "struct" else "sum type", e.tyname))
        return ty

    def unify(self, node, tast, ty, tparams, bind):
        """Match a parameter's type syntax against an argument's type,
        recording what each type parameter must be."""
        if isinstance(tast, A.TName) and tast.name in tparams:
            old = bind.get(tast.name)
            if old is None:
                bind[tast.name] = ty
            elif old != ty:
                self.err(node, "type parameter %s is both %s and %s"
                         % (tast.name, old, ty))
        elif isinstance(tast, A.TPtr):
            if ty.kind == "ptr":
                self.unify(node, tast.to, ty.to, tparams, bind)
            elif ty.kind == "arr":
                self.unify(node, tast.to, ty.elem, tparams, bind)
        elif isinstance(tast, A.TArr) and ty.kind == "arr":
            self.unify(node, tast.elem, ty.elem, tparams, bind)
        elif isinstance(tast, A.TNamed) and tast.targs \
                and getattr(ty, "template", None) == tast.name:
            for a, b in zip(tast.targs, ty.targs):
                self.unify(node, a, b, tparams, bind)
        elif isinstance(tast, A.TFn) and ty.kind == "fn":
            for a, b in zip(tast.params, ty.params):
                self.unify(node, a, b, tparams, bind)
            self.unify(node, tast.ret, ty.ret, tparams, bind)

    def generic_call(self, e, want, pre=None):
        fname, d = self.tfns[e.name]
        bind = {}
        pre = dict(pre or {})
        if e.targs:
            if len(e.targs) != len(d.tparams):
                self.err(e, "%s takes %d type argument(s), got %d"
                         % (e.name, len(d.tparams), len(e.targs)))
            bind = dict(zip(d.tparams, [self.resolve(a) for a in e.targs]))
        else:
            if len(e.args) != len(d.params):
                self.err(e, "%s takes %d argument(s), got %d"
                         % (e.name, len(d.params), len(e.args)))
            for k, (a, (_, ptast)) in enumerate(zip(e.args, d.params)):
                if k in pre:
                    self.unify(e, ptast, pre[k][1], d.tparams, bind)
                elif not self.is_lit(a):
                    pre[k] = self.rval(a, None)
                    self.unify(e, ptast, pre[k][1], d.tparams, bind)
            if want is not None:
                probe = dict(bind)
                self.unify(e, d.ret, want, d.tparams, probe)
                for k2, v2 in probe.items():
                    bind.setdefault(k2, v2)
            # a literal decides a parameter nothing else did: s64 or f64
            for k, (a, (_, ptast)) in enumerate(zip(e.args, d.params)):
                if k not in pre and isinstance(ptast, A.TName) \
                        and ptast.name in d.tparams \
                        and ptast.name not in bind:
                    lit = a.a if isinstance(a, A.Un) else a
                    bind[ptast.name] = F64 if isinstance(lit, A.FltLit) else S64
            missing = [p for p in d.tparams if p not in bind]
            if missing:
                self.err(e, "cannot infer %s for %s; write %s<type>(...)"
                         % (", ".join(missing), e.name, e.name))
        key = "%s<%s>" % (e.name, ",".join(str(bind[p]) for p in d.tparams))
        if key not in self.fns:
            saved = (self.tbind, self.file)
            self.tbind, self.file = bind, fname
            ps = [self.resolve(t) for (_, t) in d.params]
            rt = self.resolve(d.ret)
            self.tbind, self.file = saved
            self.fns[key] = FnT(ps, rt)
            self.ninst += 1
            if self.ninst > 2000 or len(key) > 400:
                self.err(e, "generic %s keeps creating new instances (%s); "
                            "recursion must reuse its own type arguments"
                         % (e.name, key[:80]))
            self.pending.append((fname, d, bind, key))
        return self.lower_call(e, name=key, pre=pre)

    def member_types(self, d):
        """Type syntax nodes this declaration embeds."""
        if isinstance(d, A.StructDecl):
            return [t for (_, t) in d.fields]
        out = []
        for (_, ts) in d.variants:
            out.extend(ts)
        return out

    def type_ready_fn(self, t):
        return True

    def type_ready(self, t):
        if isinstance(t, A.TFn):
            return True
        """True when t's size is already known. Pointers never need the
        pointee to be complete, which is what makes recursive types legal."""
        if isinstance(t, A.TPtr):
            return True
        if isinstance(t, A.TArr):
            if isinstance(t.n, str) and t.n not in self.constants:
                return False
            return self.type_ready(t.elem)
        if isinstance(t, A.TNamed) and t.targs:
            if not all(self.type_ready(a) for a in t.targs):
                return False
            return self.resolve(t).complete
        if isinstance(t, A.TNamed):
            nt = self.types.get(t.name)
            return nt is not None and nt.complete
        if isinstance(t, A.TName):
            if t.name in PRIMS or t.name in self.tbind:
                return True
            nt = self.types.get(t.name)
            return nt is not None and nt.complete
        return True

    def collect(self):
        # a program's own declaration replaces a library one of the same
        # name, so nothing in std.vibe can ever be in a program's way
        mine = set()
        for fn, d in self.decls:
            n = getattr(d, "name", None)
            if n and not getattr(d, "_std", False):
                mine.add((type(d).__name__, n))
        if mine:
            # the library keeps using its own version under a hidden name;
            # the program's version is what the program sees
            lib = [d for (fn, d) in self.decls if getattr(d, "_std", False)]
            clash = set(n for (kind, n) in mine
                        if any(type(d).__name__ == kind and
                               getattr(d, "name", None) == n for d in lib))
            if clash:
                MODNAMES.prefix(lib, "std", clash)
        generic = [(fn, d) for (fn, d) in self.decls
                   if getattr(d, "tparams", None)]
        self.decls = [(fn, d) for (fn, d) in self.decls
                      if not getattr(d, "tparams", None)]
        for fn, d in generic:
            self.file = fn
            table = self.tfns if isinstance(d, A.FnDecl) else self.ttypes
            if d.name in table or d.name in self.types:
                self.err(d, "%r declared twice" % d.name)
            table[d.name] = (fn, d)
        # 1. create named type shells
        for fname, d in self.decls:
            self.file = fname
            if isinstance(d, A.StructDecl):
                if d.name in self.types and d.name != "Str":
                    self.err(d, "type %r declared twice" % d.name)
                self.types[d.name] = StructT(d.name)
            elif isinstance(d, A.SumDecl):
                if d.name in self.types:
                    self.err(d, "type %r declared twice" % d.name)
                self.types[d.name] = SumT(d.name)
        # 2. resolve $$ constants and lay out named types together, to a
        #    fixpoint: an array length may be a constant, and a constant may
        #    be #T of a type that is still being laid out.
        pending = [(fn, d) for (fn, d) in self.decls
                   if isinstance(d, (A.StructDecl, A.SumDecl))]
        pending_c = [(fn, d) for (fn, d) in self.decls
                     if isinstance(d, A.GlobalDecl) and d.const]
        while pending or pending_c:
            rest = []
            rest_c = []
            progress = False
            for fname, d in pending_c:
                self.file = fname
                if d.init is None:
                    self.err(d, "a $$ constant needs a value")
                cv = self.const_eval(d.init)
                if cv is None and isinstance(d.ty, A.TName) \
                        and d.ty.name in ("f32", "f64"):
                    cv = self.const_float(d.init)
                if cv is None:
                    rest_c.append((fname, d))
                    continue
                if d.name in self.constants or d.name in self.globals:
                    self.err(d, "global %r declared twice" % d.name)
                ty = self.resolve(d.ty)
                if ty.kind == "float":
                    fv = self.const_float(d.init)
                    if fv is None:
                        self.err(d, "$$ %s needs a constant float value" % d.name)
                    if ty.bits == 32 and not f32_fits(fv):
                        self.err(d, "%g does not fit in f32" % fv)
                    self.fconstants[d.name] = fv
                    self.constants[d.name] = (ty, fv)
                    progress = True
                    continue
                if ty.kind not in ("int", "bool", "ptr"):
                    self.err(d, "a $$ constant must be a scalar")
                self.constants[d.name] = (ty, cv)
                progress = True
            pending_c = rest_c
            for fname, d in pending:
                self.file = fname
                if all(self.type_ready(t) for t in self.member_types(d)):
                    if isinstance(d, A.StructDecl):
                        fields = [(n, self.resolve(t)) for (n, t) in d.fields]
                        seen = set()
                        for (n, _) in fields:
                            if n in seen:
                                self.err(d, "duplicate field %r" % n)
                            seen.add(n)
                        self.types[d.name].layout(fields)
                    else:
                        vs = [(n, [self.resolve(t) for t in ts])
                              for (n, ts) in d.variants]
                        self.types[d.name].layout(vs)
                    progress = True
                else:
                    rest.append((fname, d))
            if not progress:
                if rest:
                    names = ", ".join("%" + d.name for _, d in rest)
                    self.file = rest[0][0]
                    self.err(rest[0][1],
                             "types contain each other by value: %s "
                             "(use a pointer to break the cycle)" % names)
                self.file = pending_c[0][0]
                self.err(pending_c[0][1],
                         "$$ constant %r cannot be computed at compile time"
                         % pending_c[0][1].name)
            pending = rest
        # 3. globals
        for fname, d in self.decls:
            self.file = fname
            if isinstance(d, A.GlobalDecl):
                ty = self.resolve(d.ty)
                if d.const:
                    continue        # already resolved in step 2
                if d.name in self.globals or d.name in self.constants:
                    self.err(d, "global %r declared twice" % d.name)
                label = "$g_" + d.name
                init = None
                if d.init is not None:
                    self.relocs = []
                    init = self.const_bytes(d, d.init, ty)
                    self.startup += [(label, at, kind, what, d)
                                     for (at, kind, what) in self.relocs]
                self.globals[d.name] = (ty, label, d.mut)
                self.prog.globals[label] = (ty.size, ty.align, init)
        # 4. function signatures
        for fname, d in self.decls:
            self.file = fname
            if isinstance(d, A.ExternDecl):
                if d.name in self.fns:
                    self.err(d, "function %r declared twice" % d.name)
                ps = [self.resolve(t) for t in d.params]
                rt = self.resolve(d.ret)
                for t in ps + [rt]:
                    if t.is_agg:
                        self.err(d, "an extern function takes and returns "
                                    "scalars and pointers only, not %s" % t)
                self.fns[d.name] = FnT(ps, rt)
                self.prog.externs[d.name] = (d.lib, ps, rt, d.variadic, d.csym)
            if isinstance(d, A.FnDecl):
                if d.name in self.fns:
                    self.err(d, "function %r declared twice" % d.name)
                if d.name == "b":
                    self.err(d, "a function cannot be named b: b(...) is the "
                                "bool cast; `b` is the bool type, pick another name")
                ps = [self.resolve(t) for (_, t) in d.params]
                rt = self.resolve(d.ret)
                if d.entry:
                    if ps:
                        self.err(d, "the entry function @! takes no parameters")
                    if rt != S64:
                        self.err(d, "the entry function @! must return s64")
                self.fns[d.name] = FnT(ps, rt)
        if "@!" not in self.fns:
            raise CheckError("no entry function: every program needs @! () s64")

    # -- constant folding ----------------------------------------------------
    def const_bytes(self, d, e, ty, at=0):
        """The bytes of a compile-time value of type ty: scalars, and arrays
        and structs built from them."""
        if ty == self.str_t and isinstance(e, (A.StrLit, A.Embed)):
            # the pointer is filled in at startup; see lower_fn
            data = e.v if isinstance(e, A.StrLit) else self.embed_bytes(e)
            self.relocs.append((at, "ro", self.prog.add_ro(data + b"\0")))
            return bytes(8) + len(data).to_bytes(8, "little")
        if ty.kind == "fn" and isinstance(e, A.FnRef):
            self.relocs.append((at, "fn", e))
            return bytes(8)
        if ty.kind == "float":
            fv = self.const_float(e)
            if fv is None:
                self.err(d, "a float global needs a literal value")
            if ty.bits == 32 and not f32_fits(fv):
                self.err(d, "%g does not fit in f32" % fv)
            return struct.pack("<d" if ty.bits == 64 else "<f", fv)
        if ty.kind in ("int", "bool", "ptr"):
            v = self.const_eval(e)
            if v is None:
                self.err(d, "global initialiser must be a constant")
            bits = 8 * ty.size
            # only a signed int stops at 2^(bits-1) - 1; bool and pointers keep the old bound
            hi = (1 << (bits - 1)) - 1 if ty.kind == "int" and ty.signed \
                else (1 << bits) - 1
            if not (-(1 << (bits - 1)) <= int(v) <= hi):
                self.err(d, "%d does not fit in %s" % (v, ty))
            return (int(v) & ((1 << bits) - 1)).to_bytes(ty.size, "little")
        if ty.kind == "arr" and isinstance(e, A.ArrLit):
            if len(e.items) > ty.n:
                self.err(d, "%d values for an array of %d"
                         % (len(e.items), ty.n))
            out = b"".join(self.const_bytes(d, x, ty.elem, at + k * ty.elem.size)
                           for k, x in enumerate(e.items))
            return out + b"\0" * (ty.size - len(out))
        if ty.kind == "struct" and isinstance(e, A.StructLit):
            if e.tyname != ty.name:
                self.err(d, "expected %s, got %%%s" % (ty, e.tyname))
            buf = bytearray(ty.size)
            offs = dict((n, (t, o)) for (n, t, o) in ty.fields)
            for (fname, fe) in e.inits:
                if fname not in offs:
                    self.err(d, "%s has no field %r" % (ty, fname))
                t, o = offs[fname]
                buf[o:o + t.size] = self.const_bytes(d, fe, t, at + o)
            return bytes(buf)
        self.err(d, "a global initialiser must be a constant scalar, array "
                    "or struct")

    def const_float(self, e):
        """A float literal, optionally negated."""
        if isinstance(e, A.FltLit):
            return e.v
        if isinstance(e, A.IntLit):
            try:
                return float(e.v)
            except OverflowError:
                return float("inf")
        if isinstance(e, A.Un) and e.op == "-":
            inner = self.const_float(e.a)
            return None if inner is None else -inner
        if isinstance(e, A.Cast):
            # f32(1.5), f64(x): a cast of a constant is a constant
            t = self.resolve(e.ty)
            if t.kind == "float":
                inner = self.const_float(e.e)
                if inner is None:
                    v = self.const_eval(e.e)
                    inner = None if v is None else int_float(v)
                if inner is not None and t.bits == 32:
                    inner = round32(inner)
                return inner
        if isinstance(e, A.Ident) and e.name in self.fconstants:
            return self.fconstants[e.name]
        if isinstance(e, A.Ident) and e.name in self.constants:
            return int_float(self.constants[e.name][1])
        if isinstance(e, A.Bin) and e.op in ("+", "-", "*", "/"):
            x, y = self.const_float(e.a), self.const_float(e.b)
            if x is None or y is None or (e.op == "/" and y == 0):
                return None
            return {"+": x + y, "-": x - y, "*": x * y, "/": x / y}[e.op]
        return None

    def const_eval(self, e):
        if isinstance(e, A.IntLit):
            return e.v
        if isinstance(e, A.Ident):
            c = self.constants.get(e.name)
            return c[1] if c is not None and c[0].kind != "float" else None
        if isinstance(e, A.SizeOf):
            if not self.type_ready(e.ty):
                return None
            return self.resolve(e.ty).size
        if isinstance(e, A.Un):
            a = self.const_eval(e.a)
            if a is None:
                return None
            if e.op == "-":
                return -a
            if e.op == "~":
                return ~a
            if e.op == "!":
                return 0 if a else 1
        if isinstance(e, A.Bin):
            a = self.const_eval(e.a)
            b = self.const_eval(e.b)
            if a is None or b is None:
                return None
            try:
                return {
                    "+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b,
                    "/": lambda: abs(a) // abs(b) * (1 if (a < 0) == (b < 0) else -1),
                    "%": lambda: a - (abs(a) // abs(b) * (1 if (a < 0) == (b < 0) else -1)) * b,
                    "&": lambda: a & b, "|": lambda: a | b, "^": lambda: a ^ b,
                    "<<": lambda: a << b, ">>": lambda: a >> b,
                    "==": lambda: int(a == b), "!=": lambda: int(a != b),
                    "<": lambda: int(a < b), ">": lambda: int(a > b),
                    "<=": lambda: int(a <= b), ">=": lambda: int(a >= b),
                }[e.op]()
            except (KeyError, ZeroDivisionError, ValueError):
                return None
        return None

    # ====================================================================
    #                          function lowering
    # ====================================================================
    def lower_all(self):
        errors = []
        for fname, d in self.decls:
            self.file = fname
            if isinstance(d, A.FnDecl):
                # one bad function does not hide the errors in the next
                try:
                    self.lower_fn(d)
                except CheckError as ex:
                    errors.append(str(ex))
        # generic functions, one copy per set of type arguments actually used
        while self.pending:
            fname, d, bind, key = self.pending.pop(0)
            self.file = fname
            self.tbind = bind
            try:
                self.lower_fn(d, key)
            except CheckError as ex:
                errors.append("%s (in %s)" % (ex, key if len(key) < 60 else key[:57] + "..."))
            self.tbind = {}
        if errors:
            raise CheckError("\n".join(errors))
        return self.prog

    def addr_taken(self, body):
        """Names whose address is taken anywhere in this function."""
        out = set()

        def walk(n):
            if isinstance(n, list):
                for x in n:
                    walk(x)
                return
            if not isinstance(n, A.Node):
                return
            if isinstance(n, A.Addr) and isinstance(n.e, A.Ident):
                out.add(n.e.name)
            for f in getattr(n, "__slots__", ()):
                v = getattr(n, f, None)
                if isinstance(v, (list, tuple)):
                    for x in v:
                        if isinstance(x, (A.Node, list, tuple)):
                            walk(list(x) if isinstance(x, tuple) else x)
                elif isinstance(v, A.Node):
                    walk(v)
        walk(body)
        return out

    def lower_fn(self, d, name=None):
        name = name or d.name
        sig = self.fns[name]
        sret = sig.ret.is_agg
        f = ir.Func(name, [], sig.ret, sret)
        self.f = f
        self.cur_ret = sig.ret
        self.scope = Scope()
        self.loops = []
        self.defers = [[]]
        taken = self.addr_taken(d.body)

        if sret:
            v = f.vreg()
            f.params.append(("$sret", PtrT(sig.ret), v))
            self.cur_sret = v
        else:
            self.cur_sret = None

        for (pname, pty_ast), pty in zip(d.params, sig.params):
            if pty.is_agg:
                # arrives as a pointer to the caller's copy; copy it locally
                pv = f.vreg()
                f.params.append((pname, PtrT(pty), pv))
                s = f.slot(pty.size, pty.align, pname)
                dst = f.vreg()
                f.emit("lea", dst, s)
                f.emit("memcpy", dst, pv, pty.size)
                self.scope.put(pname, ("slot", s, pty, False))
            else:
                pv = self.newv(pty)
                f.params.append((pname, pty, pv))
                if pname in taken:
                    s = f.slot(pty.size, pty.align, pname)
                    av = f.vreg()
                    f.emit("lea", av, s)
                    self.st(av, pv, pty)
                    self.scope.put(pname, ("slot", s, pty, True))
                else:
                    self.scope.put(pname, ("vreg", pv, pty, True))

        self.taken = taken
        if d.entry:
            for (label, at, kind, what, gd) in self.startup:
                g = f.vreg()
                f.emit("leag", g, label)
                o = f.vreg()
                f.emit("const", o, at)
                a2 = f.vreg()
                f.emit("bin", a2, "+", g, o, U64)
                v = f.vreg()
                if kind == "ro":
                    f.emit("leas", v, what)
                else:
                    if what.name not in self.fns or what.name in self.prog.externs:
                        self.err(gd, "unknown function %r" % what.name)
                    f.emit("leaf", v, what.name)
                f.emit("store", a2, v, 8, False)
        for st in d.body:
            self.stmt(st)

        if sig.ret != VOID and not self.returns(d.body):
            self.err(d, "function %r can reach its end without returning "
                        "a %s" % (d.name, sig.ret))
        self.run_defers(0)
        # implicit return for void functions
        if sig.ret == VOID:
            f.emit("ret", None, False)
        else:
            f.emit("trap")
        self.prog.funcs.append(f)
        if d.entry:
            self.prog.entry = f
        self.f = None

    # -- statements ----------------------------------------------------------
    def block(self, stmts):
        saved = self.scope
        self.scope = Scope(saved)
        self.defers.append([])
        for s in stmts:
            self.stmt(s)
        self.run_defers(len(self.defers) - 1)
        self.defers.pop()
        self.scope = saved

    def run_defers(self, down_to):
        """Emit the deferred statements of every open scope from the
        innermost down to index down_to, newest first."""
        pending = self.defers
        for k in range(len(pending) - 1, down_to - 1, -1):
            for d in reversed(pending[k]):
                # a deferred statement sees no defers of its own
                self.defers = pending[:k] + [[]]
                self.stmt(d)
        self.defers = pending

    def returns(self, stmts):
        """True when control cannot fall out of the bottom of stmts."""
        for s in stmts:
            if isinstance(s, A.Return):
                return True
            if isinstance(s, A.If) and s.els is not None:
                els = s.els if isinstance(s.els, list) else [s.els]
                if self.returns(s.then) and self.returns(els):
                    return True
            if isinstance(s, A.Match) and s.arms and all(
                    self.returns(body) for (_, body) in s.arms):
                return True
            if isinstance(s, A.While) and isinstance(s.cond, A.IntLit) \
                    and s.cond.v == 1 and not self.has_break(s.body):
                return True
            if isinstance(s, A.ExprStmt) and isinstance(s.expr, A.Call) \
                    and s.expr.name in ("ex", "exit"):
                return True
        return False

    def has_break(self, stmts):
        for s in stmts:
            if isinstance(s, A.Break):
                return True
            if isinstance(s, A.If):
                els = s.els if isinstance(s.els, list) else \
                    ([s.els] if s.els is not None else [])
                if self.has_break(s.then) or self.has_break(els):
                    return True
            if isinstance(s, A.Match) and any(
                    self.has_break(b) for (_, b) in s.arms):
                return True
        return False

    def stmt(self, s):
        f = self.f
        if isinstance(s, A.Let):
            ty = self.resolve(s.ty) if s.ty is not None else None
            if s.init is None:
                if self.scope.names.get(s.name) is not None:
                    self.err(s, "%r is already bound in this block" % s.name)
                # `$~ name T` with no value is zero-initialised
                if ty.is_agg:
                    slot = f.slot(ty.size, ty.align, s.name)
                    av = f.vreg()
                    f.emit("lea", av, slot)
                    f.emit("memzero", av, ty.size)
                    self.scope.put(s.name, ("slot", slot, ty, s.mut))
                    return
                z = self.newv(ty)
                if ty.kind == "vec":
                    f.emit("intr", z, "vzero", [], None, ty)
                elif ty.kind == "float":
                    f.emit("fconst", z, 0.0, ty.bits)
                else:
                    f.emit("const", z, 0)
                if s.name in self.taken:
                    slot = f.slot(ty.size, ty.align, s.name)
                    av = f.vreg()
                    f.emit("lea", av, slot)
                    self.st(av, z, ty)
                    self.scope.put(s.name, ("slot", slot, ty, s.mut))
                else:
                    self.scope.put(s.name, ("vreg", z, ty, s.mut))
                return
            v, vt = self.rval(s.init, ty)
            if ty is None:
                ty = vt
            else:
                self.assignable(s, ty, vt)
            if ty == VOID:
                self.err(s, "cannot bind a value of type v")
            if self.scope.names.get(s.name) is not None:
                self.err(s, "%r is already bound in this block" % s.name)
            if ty.is_agg:
                slot = f.slot(ty.size, ty.align, s.name)
                dst = f.vreg()
                f.emit("lea", dst, slot)
                f.emit("memcpy", dst, v, ty.size)
                self.scope.put(s.name, ("slot", slot, ty, s.mut))
            elif s.name in self.taken:
                slot = f.slot(ty.size, ty.align, s.name)
                av = f.vreg()
                f.emit("lea", av, slot)
                self.st(av, v, ty)
                self.scope.put(s.name, ("slot", slot, ty, s.mut))
            else:
                nv = self.newv(ty)
                f.emit("mov", nv, v)
                self.scope.put(s.name, ("vreg", nv, ty, s.mut))
            return

        if isinstance(s, A.Assign):
            if isinstance(s.target, A.Ident):
                ent = self.scope.get(s.target.name)
                if ent and not ent[3]:
                    self.err(s, "%r is immutable; declare it with $~ to assign"
                             % s.target.name)
                if ent and ent[0] == "vreg":
                    v, vt = self.rval(s.value, ent[2])
                    self.assignable(s, ent[2], vt)
                    f.emit("mov", ent[1], v)
                    return
                if ent is None:
                    if s.target.name in self.constants:
                        self.err(s, "%r is a $$ constant and cannot be "
                                    "assigned" % s.target.name)
                    g = self.globals.get(s.target.name)
                    if g is not None and not g[2]:
                        self.err(s, "%r is immutable; declare it with $~ to "
                                    "assign" % s.target.name)
            addr, ty = self.lval(s.target)
            v, vt = self.rval(s.value, ty)
            self.assignable(s, ty, vt)
            if ty.is_agg:
                if isinstance(s.value, (A.Deref, A.Index, A.Field)) and \
                        isinstance(s.target, (A.Deref, A.Index, A.Field)):
                    # both sides are memory that may overlap: the value is
                    # read in full before any of it is written
                    ts = f.slot(ty.size, ty.align, "asgn")
                    ta = f.vreg()
                    f.emit("lea", ta, ts)
                    f.emit("memcpy", ta, v, ty.size)
                    v = ta
                f.emit("memcpy", addr, v, ty.size)
            else:
                self.st(addr, v, ty)
            return

        if isinstance(s, A.Return):
            if s.value is None:
                if self.cur_ret != VOID:
                    self.err(s, "this function must return %s" % self.cur_ret)
                self.run_defers(0)
                f.emit("ret", None, False)
                return
            v, vt = self.rval(s.value, self.cur_ret)
            self.assignable(s, self.cur_ret, vt)
            if self.cur_ret.is_agg:
                f.emit("memcpy", self.cur_sret, v, self.cur_ret.size)
                self.run_defers(0)
                f.emit("ret", self.cur_sret, False)
            else:
                if any(self.defers):
                    # the value is fixed before the deferred code runs
                    keep = self.newv(self.cur_ret)
                    f.emit("mov", keep, v)
                    v = keep
                self.run_defers(0)
                f.emit("ret", v, isfp(self.cur_ret))
            return

        if isinstance(s, A.If):
            c, ct = self.rval(s.cond, BOOL)
            if ct != BOOL:
                self.err(s, "condition must be b, got %s" % ct)
            lt = f.label("then")
            le = f.label("else")
            lx = f.label("endif")
            f.emit("br", c, lt, le if s.els else lx)
            f.emit("label", lt)
            self.block(s.then)
            f.emit("jmp", lx)
            if s.els:
                f.emit("label", le)
                self.block(s.els)
                f.emit("jmp", lx)
            f.emit("label", lx)
            return

        if isinstance(s, A.While):
            # rotated: the test sits after the body, so one branch per
            # iteration instead of a jump and a branch
            lc = f.label("cond")
            lb = f.label("body")
            lx = f.label("endloop")
            f.emit("jmp", lc)
            f.emit("label", lb)
            self.loops.append((lc, lx, len(self.defers)))
            self.block(s.body)
            self.loops.pop()
            f.emit("jmp", lc)
            f.emit("label", lc)
            c, ct = self.rval(s.cond, BOOL)
            if ct != BOOL:
                self.err(s, "loop condition must be b, got %s" % ct)
            f.emit("br", c, lb, lx)
            f.emit("label", lx)
            return

        if isinstance(s, A.For):
            saved = self.scope
            self.scope = Scope(saved)
            pos = dict(line=s.line, col=s.col)
            i = A.Ident(s.name, **pos)
            if self.is_lit(s.lo):
                hv, ht = self.rval(s.hi, None)
                if ht.kind != "int":
                    self.err(s, "loop bound must be an integer, got %s" % ht)
                lv, lt = self.rval(s.lo, ht)
            else:
                lv, lt = self.rval(s.lo, None)
                if lt.kind != "int":
                    self.err(s, "loop start must be an integer, got %s" % lt)
                hv, ht = self.rval(s.hi, lt)
            if lt != ht:
                self.err(s, "loop bounds differ in type: %s and %s" % (lt, ht))
            iv = f.vreg()
            f.emit("mov", iv, lv)
            # the bound is read once: a snapshot, wherever the variable lives
            hk = f.vreg()
            f.emit("mov", hk, hv)
            hv = hk
            if s.name in self.taken:
                self.err(s, "the address of a loop counter cannot be taken")
            self.scope.put(s.name, ("vreg", iv, lt, False))
            lc = f.label("cond")
            lb = f.label("body")
            ls = f.label("step")
            lx = f.label("endloop")
            f.emit("jmp", lc)
            f.emit("label", lb)
            self.loops.append((ls, lx, len(self.defers)))
            self.block(s.body)
            self.loops.pop()
            f.emit("jmp", ls)
            f.emit("label", ls)
            one = f.vreg()
            f.emit("const", one, 1)
            nv = f.vreg()
            f.emit("bin", nv, "+", iv, one, lt)
            f.emit("mov", iv, nv)
            f.emit("jmp", lc)
            f.emit("label", lc)
            c = f.vreg()
            f.emit("cmp", c, "<", iv, hv, lt.signed)
            f.emit("br", c, lb, lx)
            f.emit("label", lx)
            self.scope = saved
            return

        if isinstance(s, A.Defer):
            self.defers[-1].append(s.stmt)
            return

        if isinstance(s, A.Break):
            if not self.loops:
                self.err(s, "*< outside a loop")
            self.run_defers(self.loops[-1][2])
            f.emit("jmp", self.loops[-1][1])
            return

        if isinstance(s, A.Continue):
            if not self.loops:
                self.err(s, "*> outside a loop")
            self.run_defers(self.loops[-1][2])
            f.emit("jmp", self.loops[-1][0])
            return

        if isinstance(s, A.Match):
            self.lower_match(s)
            return

        if isinstance(s, A.ExprStmt):
            self.rval(s.expr, None)
            return

        if isinstance(s, A.AsmBytes):
            f.emit("rawbytes", bytes(s.values))
            return

        raise CheckError("internal: unhandled statement %r" % (s,))

    def lower_match(self, s):
        f = self.f
        addr, ty = self.rval(s.subject, None)
        if ty.kind != "sum":
            self.err(s, "?? needs a sum type, got %s" % ty)
        tag = f.vreg()
        f.emit("load", tag, addr, 8, True, False)
        lx = f.label("endmatch")
        covered = set()
        has_wild = False
        arm_labels = []
        for (pat, body) in s.arms:
            arm_labels.append(f.label("arm"))
        for k, (pat, body) in enumerate(s.arms):
            if isinstance(pat, A.PWild):
                has_wild = True
                if k != len(s.arms) - 1:
                    self.err(pat, "|_ must be the final arm")
                f.emit("jmp", arm_labels[k])
                break
            idx, v = ty.variant(pat.variant)
            if idx is None:
                self.err(pat, "%s has no variant %r" % (ty, pat.variant))
            if pat.variant in covered:
                self.err(pat, "variant %r matched twice" % pat.variant)
            covered.add(pat.variant)
            if len(pat.binds) != len(v[1]):
                self.err(pat, "variant %r binds %d value(s), got %d"
                         % (pat.variant, len(v[1]), len(pat.binds)))
            c = f.vreg()
            k2 = f.vreg()
            f.emit("const", k2, idx)
            f.emit("cmp", c, "==", tag, k2, True)
            nxt = f.label("next")
            f.emit("br", c, arm_labels[k], nxt)
            f.emit("label", nxt)
        if not has_wild and len(covered) != len(ty.variants):
            missing = [v[0] for v in ty.variants if v[0] not in covered]
            self.err(s, "?? is not exhaustive; missing %s (add |_ to ignore)"
                     % ", ".join(missing))
        if not has_wild:
            f.emit("jmp", lx)
        for k, (pat, body) in enumerate(s.arms):
            f.emit("label", arm_labels[k])
            saved = self.scope
            self.scope = Scope(saved)
            if isinstance(pat, A.PVar):
                idx, v = ty.variant(pat.variant)
                for bname, bty, boff in zip(pat.binds, v[1], v[2]):
                    off = f.vreg()
                    f.emit("const", off, boff)
                    pa = f.vreg()
                    f.emit("bin", pa, "+", addr, off, U64)
                    if bty.is_agg:
                        # a private copy: the binder must not alias the subject
                        cs = f.slot(bty.size, bty.align, bname)
                        ca = f.vreg()
                        f.emit("lea", ca, cs)
                        f.emit("memcpy", ca, pa, bty.size)
                        self.scope.put(bname, ("addr", ca, bty, False))
                    else:
                        bv = self.ld(pa, bty)
                        self.scope.put(bname, ("vreg", bv, bty, False))
            self.defers.append([])
            for st in body:
                self.stmt(st)
            self.run_defers(len(self.defers) - 1)
            self.defers.pop()
            self.scope = saved
            f.emit("jmp", lx)
        f.emit("label", lx)

    # -- assignability -------------------------------------------------------
    def assignable(self, node, want, got):
        if want == got:
            return
        # array -> pointer decay
        if want.kind == "ptr" and got.kind == "arr" and want.to == got.elem:
            return
        if want.kind == "ptr" and got.kind == "ptr" and str(got.to) == "v":
            return
        if want.kind == "ptr" and got.kind == "ptr" and str(want.to) == "v":
            return
        self.err(node, "type mismatch: expected %s, got %s" % (want, got))

    # -- lvalues -------------------------------------------------------------
    def ns_fold(self, e):
        """g.name, where g is an include namespace, is one qualified name."""
        def qualified(x):
            if isinstance(x, A.Field) and isinstance(x.base, A.Ident) \
                    and x.base.name in self.namespaces \
                    and self.scope.get(x.base.name) is None:
                return "%s.%s" % (x.base.name, x.name)
            return None
        q = qualified(e)
        if q is not None:
            return A.Ident(q, line=e.line, col=e.col)
        if isinstance(e, A.CallP):
            q = qualified(e.callee)
            if q is not None:
                return A.Call(q, e.args, line=e.line, col=e.col)
        return e

    def lval(self, e):
        e = self.ns_fold(e)
        f = self.f
        if isinstance(e, A.Ident):
            ent = self.scope.get(e.name)
            if ent is None:
                if e.name in self.constants:
                    self.err(e, "%r is a $$ constant and has no address"
                             % e.name)
                if e.name in self.globals:
                    ty, label, mut = self.globals[e.name]
                    v = f.vreg()
                    f.emit("leag", v, label)
                    return v, ty
                self.err(e, "unknown name %r" % e.name)
            kind, val, ty, mut = ent
            if kind == "slot":
                v = f.vreg()
                f.emit("lea", v, val)
                return v, ty
            if kind == "addr":
                return val, ty
            self.err(e, "%r has no address here" % e.name)
        if isinstance(e, A.Deref):
            v, ty = self.rval(e.p, None)
            if ty.kind != "ptr":
                self.err(e, "cannot dereference %s" % ty)
            return v, ty.to
        if isinstance(e, A.Field):
            base, bty = self.field_base(e)
            if bty.kind != "struct":
                self.err(e, "%s has no fields" % bty)
            fld = bty.field(e.name)
            if fld is None:
                self.err(e, "%s has no field %r" % (bty, e.name))
            off = f.vreg()
            f.emit("const", off, fld[2])
            r = f.vreg()
            f.emit("bin", r, "+", base, off, U64)
            return r, fld[1]
        if isinstance(e, A.Index):
            base, bty = self.rval(e.base, None)
            if bty.kind == "arr":
                elem = bty.elem
            elif bty.kind == "ptr":
                elem = bty.to
            else:
                self.err(e, "cannot index %s" % bty)
            iv, ity = self.rval(e.idx, S64)
            if ity.kind != "int":
                self.err(e, "index must be an integer, got %s" % ity)
            if self.check and bty.kind == "arr":
                lim = f.vreg()
                f.emit("const", lim, bty.n)
                okv = f.vreg()
                f.emit("cmp", okv, "<", iv, lim, False)
                self.guard(e, okv, "index out of range for %s" % bty)
            sz = f.vreg()
            f.emit("const", sz, elem.size)
            off = f.vreg()
            f.emit("bin", off, "*", iv, sz, U64)
            r = f.vreg()
            f.emit("bin", r, "+", base, off, U64)
            return r, elem
        self.err(e, "not assignable")

    def guard(self, node, okv, what):
        """--check: unless okv holds, report file:line and exit 134."""
        f = self.f
        good = f.label("ok")
        bad = f.label("bad")
        f.emit("br", okv, good, bad)
        f.emit("label", bad)
        msg = ("%s:%d:%d: %s\n" % (self.file, node.line, node.col,
                                   what)).encode()
        p = f.vreg()
        f.emit("leas", p, self.prog.add_ro(msg))
        fd = f.vreg()
        f.emit("const", fd, 2)
        n = f.vreg()
        f.emit("const", n, len(msg))
        f.emit("syscall", f.vreg(), 1, [fd, p, n])
        code = f.vreg()
        f.emit("const", code, 134)
        f.emit("syscall", f.vreg(), 60, [code])
        f.emit("trap")
        f.emit("label", good)
        f.calls = True

    def field_base(self, e):
        """Address of the struct a field access applies to (auto-derefs *%S)."""
        f = self.f
        b = e.base
        v, ty = self.rval(b, None)
        if ty.kind == "ptr" and ty.to.kind == "struct":
            return v, ty.to
        if ty.kind == "struct":
            return v, ty
        self.err(e, "%s has no fields" % ty)

    def lower_try(self, e):
        """x! on a %Res<T,E> yields the T, or returns %Res|Err(e) from the
        enclosing function; on a %Opt<T> yields the T or returns None."""
        f = self.f
        v, ty = self.rval(e.e, None)
        # a namespaced include renames its copy of Res to ns.Res: the bare name decides
        tmpl = getattr(ty, "template", None)
        tmpl = tmpl and tmpl.split(".")[-1]
        if tmpl not in ("Res", "Opt"):
            self.err(e, "! applies to a %%Res or %%Opt value, not %s" % ty)
        rt = self.cur_ret
        if (getattr(rt, "template", None) or "").split(".")[-1] != tmpl:
            self.err(e, "! returns a %s failure, but this function returns %s"
                     % (ty, rt))
        if tmpl == "Res" and rt.targs[1] != ty.targs[1]:
            self.err(e, "! would return an %s error from a function whose "
                        "error type is %s" % (ty.targs[1], rt.targs[1]))
        good = ty.variant("Ok" if tmpl == "Res" else "Some")[1]
        tag = f.vreg()
        f.emit("load", tag, v, 8, False, False)
        z = f.vreg()
        f.emit("const", z, 0)
        ok = f.vreg()
        f.emit("cmp", ok, "==", tag, z, False)
        lok = f.label("try_ok")
        lbad = f.label("try_bad")
        f.emit("br", ok, lok, lbad)
        f.emit("label", lbad)
        # build the failure in the return slot, then leave
        one = f.vreg()
        f.emit("const", one, 1)
        f.emit("store", self.cur_sret, one, 8, False)
        if tmpl == "Res":
            bad = ty.variant("Err")[1]
            rbad = rt.variant("Err")[1]
            et = bad[1][0]
            src = f.vreg()
            o1 = f.vreg()
            f.emit("const", o1, bad[2][0])
            f.emit("bin", src, "+", v, o1, U64)
            dst = f.vreg()
            o2 = f.vreg()
            f.emit("const", o2, rbad[2][0])
            f.emit("bin", dst, "+", self.cur_sret, o2, U64)
            f.emit("memcpy", dst, src, et.size)
        self.run_defers(0)
        f.emit("ret", self.cur_sret, False)
        f.emit("label", lok)
        pt = good[1][0]
        pa = f.vreg()
        po = f.vreg()
        f.emit("const", po, good[2][0])
        f.emit("bin", pa, "+", v, po, U64)
        if pt.is_agg:
            return pa, pt
        r = self.ld(pa, pt)
        return r, pt

    def splat_const(self, e, vec, named=False):
        """A splat of a literal, or with named a $$ constant of the lane type, as
        the rodata label of one 16-byte constant. None when it is not such a
        splat: the caller then lowers it as before, and reports any type error."""
        if vec.size != 16 or vec.kind != "vec":
            return None
        if isinstance(e, A.Ident):
            if not named or e.name not in self.constants \
                    or self.constants[e.name][0] != vec.elem:
                return None
        elif not self.is_lit(e):
            return None
        elem = vec.elem
        v = self.const_float(e) if elem.kind == "float" else None
        if v is None:
            v = self.const_eval(e)
        if v is None:
            return None
        try:
            if elem.kind == "float":
                # not a constant f32 when it is out of range: the caller lowers
                # it, which reports a literal or rounds a cast to inf
                if elem.bits == 32 and not f32_fits(float(v)):
                    return None
                lane = struct.pack("<d" if elem.bits == 64 else "<f", float(v))
            else:
                bits = 8 * elem.size
                hi = (1 << (bits - 1)) - 1 if elem.kind == "int" and elem.signed \
                    else (1 << bits) - 1
                if not -(1 << (bits - 1)) <= int(v) <= hi:
                    return None
                lane = (int(v) & ((1 << bits) - 1)).to_bytes(elem.size, "little")
        except (OverflowError, struct.error):
            return None
        return self.prog.add_ro(lane * vec.n)

    def no_bool_call(self, e):
        """b(x) is the bool cast, never a call. So a function or a function
        pointer named b cannot be called: say so, rather than fail on a cast."""
        ent = self.scope.get("b") if self.scope is not None else None
        if (ent is not None and ent[2].kind == "fn") or "b" in self.fns:
            self.err(e, "`b(...)` is the bool cast, so the function or function "
                        "pointer named b cannot be called here; "
                        "`b` is the bool type, pick another name")

    def str_value(self, lbl, n):
        """A %Str on the stack that points at read-only bytes lbl, n long."""
        f = self.f
        s = f.slot(self.str_t.size, self.str_t.align, "str")
        base = f.vreg()
        f.emit("lea", base, s)
        p = f.vreg()
        f.emit("leas", p, lbl)
        f.emit("store", base, p, 8, False)
        off = f.vreg()
        f.emit("const", off, 8)
        a2 = f.vreg()
        f.emit("bin", a2, "+", base, off, U64)
        nv = f.vreg()
        f.emit("const", nv, n)
        f.emit("store", a2, nv, 8, False)
        return base, self.str_t

    def embed_bytes(self, e):
        """The bytes of the file named by \\embed, read now, at compile time.
        The name is relative to the source file that holds the \\embed."""
        path = os.path.join(e.base, e.path)
        if not os.path.isfile(path):
            self.err(e, "\\embed: cannot find %r (looked for %s)"
                     % (e.path, path))
        with open(path, "rb") as fh:
            return fh.read()

    # -- rvalues -------------------------------------------------------------
    def rval(self, e, want):
        f = self.f
        e = self.ns_fold(e)

        if want is not None and want.kind == "vec":
            lbl = self.splat_const(e, want)
            if lbl is not None:
                d = self.newv(want)
                f.emit("intr", d, "vconst", [], lbl, want)
                return d, want
        if want is not None and want.kind == "vec" and self.is_lit(e):
            v, vt = self.rval(e, want.elem)
            d = self.newv(want)
            f.emit("intr", d, "vsplat", [v], None, want)
            return d, want

        if isinstance(e, A.IntLit) and want is not None \
                and want.kind == "float":
            try:
                fv = float(e.v)
            except OverflowError:
                fv = float("inf")
            if want.bits == 32 and not f32_fits(fv):
                self.err(e, "%d does not fit in %s" % (e.v, want))
            v = f.vreg(True)
            f.emit("fconst", v, fv, want.bits)
            return v, want

        if isinstance(e, A.IntLit):
            ty = want if (want is not None and want.kind in ("int", "ptr", "bool")) else S64
            if ty.kind == "bool" and e.v not in (0, 1):
                ty = S64
            if ty.kind == "int" and ty.size < 8:
                bits = ty.size * 8
                top = (1 << (bits - 1)) - 1 if ty.signed else (1 << bits) - 1
                if e.v > top:
                    self.err(e, "%d does not fit in %s" % (e.v, ty))
            elif ty.kind == "int" and ty.signed and e.v > (1 << 63):
                if want is None:
                    ty = U64          # too big for s64: it is a u64 literal
                else:
                    self.err(e, "%d does not fit in %s" % (e.v, ty))
            elif ty.kind == "int" and e.v >= (1 << 64):
                self.err(e, "%d does not fit in %s" % (e.v, ty))
            v = f.vreg()
            f.emit("const", v, e.v & 0xFFFFFFFFFFFFFFFF if e.v >= 0 else e.v)
            return v, ty

        if isinstance(e, A.FltLit):
            ty = want if (want is not None and want.kind == "float") else F64
            if ty.bits == 32 and not f32_fits(e.v):
                self.err(e, "%g does not fit in %s" % (e.v, ty))
            v = f.vreg(True)
            f.emit("fconst", v, e.v, ty.bits)
            return v, ty

        if isinstance(e, A.StrLit):
            return self.str_value(self.prog.add_ro(e.v + b"\0"), len(e.v))

        if isinstance(e, A.Embed):
            data = self.embed_bytes(e)
            return self.str_value(self.prog.add_ro(data + b"\0"), len(data))

        if isinstance(e, A.SizeOf):
            v = f.vreg()
            f.emit("const", v, self.resolve(e.ty).size)
            return v, S64
        if isinstance(e, A.Try):
            return self.lower_try(e)

        if isinstance(e, A.Ident):
            ent = self.scope.get(e.name)
            if ent is None:
                if e.name in self.constants:
                    cty, cv = self.constants[e.name]
                    if cty.kind == "float":
                        cvr = f.vreg(True)
                        f.emit("fconst", cvr, cv, cty.bits)
                        return cvr, cty
                    cvr = f.vreg()
                    f.emit("const", cvr, cv & 0xFFFFFFFFFFFFFFFF)
                    return cvr, cty
                if e.name in self.globals:
                    ty, label, _ = self.globals[e.name]
                    a = f.vreg()
                    f.emit("leag", a, label)
                    if ty.is_agg:
                        return a, ty
                    v = self.ld(a, ty)
                    return v, ty
                self.err(e, "unknown name %r" % e.name)
            kind, val, ty, mut = ent
            if kind == "vreg":
                return val, ty
            if kind == "addr":
                if ty.is_agg:
                    return val, ty
                v = self.ld(val, ty)
                return v, ty
            a = f.vreg()
            f.emit("lea", a, val)
            if ty.is_agg:
                return a, ty
            v = self.ld(a, ty)
            return v, ty

        if isinstance(e, A.Addr):
            a, ty = self.lval(e.e)
            return a, PtrT(ty)

        if isinstance(e, A.Deref):
            a, ty = self.lval(e)
            if ty.is_agg:
                return a, ty
            v = self.ld(a, ty)
            return v, ty

        if isinstance(e, (A.Field, A.Index)):
            a, ty = self.lval(e)
            if ty.is_agg:
                return a, ty
            v = self.ld(a, ty)
            return v, ty

        if isinstance(e, A.Cast):
            return self.lower_cast(e, want)

        if isinstance(e, A.Un):
            return self.lower_un(e, want)

        if isinstance(e, A.Bin):
            return self.lower_bin(e, want)

        if isinstance(e, A.Call):
            return self.lower_call(e, want)

        if isinstance(e, A.CallP):
            m = self.method_call(e, want)
            if m is not None:
                return m
            fv, ft = self.rval(e.callee, None)
            if ft.kind != "fn":
                self.err(e, "cannot call a value of type %s" % ft)
            return self.lower_indirect(e, fv, ft, e.args)

        if isinstance(e, A.FnRef):
            sig = self.fns.get(e.name)
            if sig is None:
                self.err(e, "unknown function %r" % e.name)
            if e.name in self.prog.externs:
                self.err(e, "the address of a C function cannot be taken; "
                            "wrap it in a VIBE function")
            v = f.vreg()
            f.emit("leaf", v, e.name)
            return v, sig

        if isinstance(e, A.Intrinsic):
            return self.lower_intrinsic(e, want)

        if isinstance(e, A.Syscall):
            args = []
            if len(e.args) > 6:
                self.err(e, "a syscall takes at most 6 arguments")
            for a in e.args:
                av, at = self.rval(a, S64)
                if at.kind not in ("int", "ptr", "bool"):
                    if at.kind == "arr":
                        pass
                    else:
                        self.err(e, "syscall arguments must be scalar, got %s" % at)
                args.append(av)
            d = f.vreg()
            f.emit("syscall", d, e.num, args)
            f.calls = True
            return d, S64

        if isinstance(e, A.StructLit):
            ty = self.lit_type(e, want, "struct")
            given = {}
            for (fn, fe) in e.inits:
                if fn in given:
                    self.err(e, "field %r initialised twice" % fn)
                given[fn] = fe
            missing = [x[0] for x in ty.fields if x[0] not in given]
            if missing:
                self.err(e, "struct literal missing field(s): %s" % ", ".join(missing))
            extra = [k for k in given if ty.field(k) is None]
            if extra:
                self.err(e, "%s has no field %r" % (ty, extra[0]))
            s = f.slot(ty.size, ty.align, e.tyname)
            base = f.vreg()
            f.emit("lea", base, s)
            for (fn, fty, foff) in ty.fields:
                v, vt = self.rval(given[fn], fty)
                self.assignable(e, fty, vt)
                off = f.vreg()
                f.emit("const", off, foff)
                a = f.vreg()
                f.emit("bin", a, "+", base, off, U64)
                if fty.is_agg:
                    f.emit("memcpy", a, v, fty.size)
                else:
                    self.st(a, v, fty)
            return base, ty

        if isinstance(e, A.SumLit):
            ty = self.lit_type(e, want, "sum")
            idx, v = ty.variant(e.variant)
            if idx is None:
                self.err(e, "%s has no variant %r" % (ty, e.variant))
            if len(e.args) != len(v[1]):
                self.err(e, "variant %r takes %d value(s), got %d"
                         % (e.variant, len(v[1]), len(e.args)))
            s = f.slot(ty.size, ty.align, e.tyname)
            base = f.vreg()
            f.emit("lea", base, s)
            t = f.vreg()
            f.emit("const", t, idx)
            f.emit("store", base, t, 8, False)
            for arg, aty, aoff in zip(e.args, v[1], v[2]):
                av, avt = self.rval(arg, aty)
                self.assignable(e, aty, avt)
                off = f.vreg()
                f.emit("const", off, aoff)
                a = f.vreg()
                f.emit("bin", a, "+", base, off, U64)
                if aty.is_agg:
                    f.emit("memcpy", a, av, aty.size)
                else:
                    self.st(a, av, aty)
            return base, ty

        if isinstance(e, A.ArrLit):
            if not e.items:
                self.err(e, "empty array literal needs a declared type")
            elem = want.elem if (want is not None and want.kind == "arr") else None
            vals = []
            for it in e.items:
                v, vt = self.rval(it, elem)
                if elem is None:
                    elem = vt
                else:
                    self.assignable(e, elem, vt)
                vals.append(v)
            ty = ArrT(elem, len(vals))
            s = f.slot(ty.size, ty.align, "arr")
            base = f.vreg()
            f.emit("lea", base, s)
            for k, v in enumerate(vals):
                off = f.vreg()
                f.emit("const", off, k * elem.size)
                a = f.vreg()
                f.emit("bin", a, "+", base, off, U64)
                if elem.is_agg:
                    f.emit("memcpy", a, v, elem.size)
                else:
                    self.st(a, v, elem)
            return base, ty

        raise CheckError("internal: unhandled expression %r" % (e,))

    # -- casts ---------------------------------------------------------------
    # name -> number of arguments
    INTRINSICS = {"sqrt": 1, "bits": 1, "fbits": 1, "popcnt": 1, "clz": 1,
                  "ctz": 1, "bswap": 1, "rdtsc": 0, "cas": 3, "xadd": 2,
                  "pause": 0, "clone": 4, "load": 1, "store": 2,
                  "fmt": -1, "print": -1, "eprint": -1,
                  "vsum": 1, "vget": 2, "vsqrt": 1, "vmin": 2, "vmax": 2}

    def lower_intrinsic(self, e, want):
        f = self.f
        n = self.INTRINSICS.get(e.name)
        if n is None:
            self.err(e, "unknown intrinsic \\%s (have: %s)"
                     % (e.name, ", ".join(sorted(self.INTRINSICS))))
        name = e.name
        if n == -1:
            return self.lower_format(e)
        if len(e.args) != n:
            self.err(e, "\\%s takes %d argument(s)" % (e.name, n))

        def word(t):
            return (t.kind in ("int", "ptr")) and t.size == 8

        if name in ("vsum", "vget", "vsqrt", "vmin", "vmax"):
            v, t = self.rval(e.args[0], want if name not in ("vsum", "vget")
                             else None)
            if t.kind != "vec":
                self.err(e, "\\%s needs a vector, got %s" % (name, t))
            if name == "vsum":
                d = self.newv(t.elem)
                f.emit("intr", d, name, [v], None, t)
                return d, t.elem
            if name == "vget":
                if not isinstance(e.args[1], A.IntLit) \
                        or not (0 <= e.args[1].v < t.n):
                    self.err(e, "\\vget takes a literal lane 0..%d" % (t.n - 1))
                d = self.newv(t.elem)
                f.emit("intr", d, name, [v], e.args[1].v, t)
                return d, t.elem
            if name == "vsqrt":
                if t.elem.kind != "float":
                    self.err(e, "\\vsqrt needs a float vector, got %s" % t)
                d = self.newv(t)
                f.emit("intr", d, name, [v], None, t)
                return d, t
            w, wt = self.rval(e.args[1], t)
            if wt != t:
                self.err(e, "\\%s: expected %s, got %s" % (name, t, wt))
            d = self.newv(t)
            f.emit("intr", d, name, [v, w], None, t)
            return d, t
        if name == "sqrt":
            v, t = self.rval(e.args[0], want)
            if t.kind != "float":
                self.err(e, "\\sqrt needs a float, got %s" % t)
            d = f.vreg(True)
            f.emit("intr", d, name, [v], None, t.bits)
            return d, t
        if name == "bits":
            v, t = self.rval(e.args[0], F64)
            if t != F64:
                self.err(e, "\\bits needs an f64, got %s" % t)
            d = f.vreg()
            f.emit("intr", d, name, [v])
            return d, U64
        if name == "fbits":
            v, t = self.rval(e.args[0], U64)
            if t != U64:
                self.err(e, "\\fbits needs a u64, got %s" % t)
            d = f.vreg(True)
            f.emit("intr", d, name, [v])
            return d, F64
        if name in ("popcnt", "clz", "ctz", "bswap"):
            v, t = self.rval(e.args[0], want if want is not None
                             and want.kind == "int" and want.size == 8
                             else U64)
            if not (t.kind == "int" and t.size == 8):
                self.err(e, "\\%s needs a 64-bit integer, got %s"
                         % (name, t))
            d = f.vreg()
            f.emit("intr", d, name, [v])
            return d, t
        if name == "rdtsc":
            d = f.vreg()
            f.emit("intr", d, name, [])
            return d, U64
        if name == "pause":
            f.emit("intr", None, name, [])
            return None, VOID
        if name == "clone":
            # clone(fn @(s64) v, arg s64, stack_top *u8, tid *s64) s64
            fv, ft = self.rval(e.args[0], None)
            if not (ft.kind == "fn" and len(ft.params) == 1
                    and ft.params[0] == S64 and ft.ret == VOID):
                self.err(e, "\\clone runs a @(s64) v function, got %s" % ft)
            av, at = self.rval(e.args[1], S64)
            sv, st = self.rval(e.args[2], None)
            tv, tt = self.rval(e.args[3], None)
            if at != S64 or st.kind != "ptr" or tt.kind != "ptr":
                self.err(e, "\\clone(fn, arg s64, stack_top *u8, tid *s64)")
            d = f.vreg()
            f.emit("intr", d, name, [fv, av, sv, tv])
            f.calls = True
            return d, S64
        # cas(p, old, new) b  /  xadd(p, delta) old  /  load(p)  /  store(p, x)
        p, pt = self.rval(e.args[0], None)
        if not (pt.kind == "ptr" and word(pt.to)):
            self.err(e, "\\%s needs a pointer to a 64-bit integer or "
                        "pointer, got %s" % (name, pt))
        vals = []
        for a in e.args[1:]:
            v, t = self.rval(a, pt.to)
            if t != pt.to:
                self.err(e, "\\%s: expected %s, got %s" % (name, pt.to, t))
            vals.append(v)
        if name == "store":
            f.emit("intr", None, name, [p] + vals)
            return None, VOID
        d = f.vreg()
        f.emit("intr", d, name, [p] + vals)
        return d, (BOOL if name == "cas" else pt.to)

    def lower_format(self, e):
        """\\fmt("x={} y={.2}", x, y) builds a %Str on the heap;
        \\print / \\eprint write it to stdout / stderr instead.

        {}   any value, by its type      {.N}  float with N decimals
        {x}  integer in hex              {c}   u8 as a character
        {{ and }} are literal braces."""
        f = self.f
        if not e.args or not isinstance(e.args[0], A.StrLit):
            self.err(e, "\\%s needs a literal format string first" % e.name)
        for need in ("bnew", "bps", "bpn", "bpf", "bpx", "bpc", "bpb",
                     "bstr", "bfree", "wr", "bpu", "bpcs"):
            if need not in self.fns:
                self.err(e, "\\%s needs <<\"heap.vibe\"" % e.name)
        buf_t = self.types.get("Buf")
        if buf_t is None:
            self.err(e, "\\%s needs <<\"heap.vibe\"" % e.name)
        text = e.args[0].v.decode("utf-8")
        args = list(e.args[1:])
        # the buffer
        slot = f.slot(buf_t.size, buf_t.align, "fmt")
        b = f.vreg()
        f.emit("lea", b, slot)
        z = f.vreg()
        f.emit("const", z, 0)
        f.emit("memzero", b, buf_t.size)
        bp = (b, PtrT(buf_t))
        dummy = A.IntLit(0, line=e.line, col=e.col)

        def call(fn, *vals):
            node = A.Call(fn, [dummy] * len(vals), None,
                          line=e.line, col=e.col)
            pre = dict((k, v) for k, v in enumerate(vals))
            return self.lower_call(node, None, pre=pre)

        def lit(txt):
            if txt:
                lbl = self.prog.add_ro(txt.encode("utf-8") + b"\0")
                p = f.vreg()
                f.emit("leas", p, lbl)
                n = f.vreg()
                f.emit("const", n, len(txt.encode("utf-8")))
                call("bpb", bp, (p, PtrT(U8)), (n, S64))

        i = 0
        chunk = ""
        while i < len(text):
            ch = text[i]
            if ch == "{" and text[i + 1:i + 2] == "{":
                chunk += "{"
                i += 2
                continue
            if ch == "}" and text[i + 1:i + 2] == "}":
                chunk += "}"
                i += 2
                continue
            if ch != "{":
                chunk += ch
                i += 1
                continue
            j = text.find("}", i)
            if j < 0:
                self.err(e, "unclosed { in format string")
            spec = text[i + 1:j]
            i = j + 1
            lit(chunk)
            chunk = ""
            if not args:
                self.err(e, "format string has more {} than arguments")
            a = args.pop(0)
            v, t = self.rval(a, None)
            if spec.startswith("."):
                if t.kind != "float":
                    self.err(e, "{%s} needs a float, got %s" % (spec, t))
                # the decimals: an optional sign, then digits, and nothing else
                dec = 6
                if spec[1:]:
                    digits = spec[2:] if spec[1:2] in ("+", "-") else spec[1:]
                    if not digits or any(c not in "0123456789" for c in digits):
                        self.err(e, "unknown format {%s}" % spec)
                    dec = int(spec[1:])
                dp = f.vreg()
                f.emit("const", dp, dec)
                if t.bits == 32:
                    w = f.vreg(True)
                    f.emit("cvt", w, v, t, F64)
                    v = w
                call("bpf", bp, (v, F64), (dp, S64))
            elif spec == "x":
                if t.kind not in ("int", "ptr"):
                    self.err(e, "{x} needs an integer, got %s" % t)
                if t.kind == "int" and t.size < 8:
                    w = f.vreg()
                    f.emit("cvt", w, v, t, {1: U8, 2: U16, 4: U32}[t.size])
                    v = w
                call("bpx", bp, (v, U64))
            elif spec == "c":
                call("bpc", bp, (v, U8))
            elif spec == "":
                if t == self.str_t:
                    call("bps", bp, (v, t))
                elif t.kind == "float":
                    dp = f.vreg()
                    f.emit("const", dp, 6)
                    if t.bits == 32:
                        w = f.vreg(True)
                        f.emit("cvt", w, v, t, F64)
                        v = w
                    call("bpf", bp, (v, F64), (dp, S64))
                elif t.kind == "ptr" and t.to == U8:
                    call("bpcs", bp, (v, t))
                elif t.kind == "ptr":
                    call("bpx", bp, (v, U64))
                elif t.kind == "int" and not t.signed and t.size == 8:
                    call("bpu", bp, (v, U64))
                elif t.kind in ("int", "bool"):
                    call("bpn", bp, (v, S64))
                else:
                    self.err(e, "cannot format a %s" % t)
            else:
                self.err(e, "unknown format {%s}" % spec)
        lit(chunk)
        if args:
            self.err(e, "format string has fewer {} than arguments")
        if e.name == "fmt":
            return call("bstr", bp)
        fd = f.vreg()
        f.emit("const", fd, 1 if e.name == "print" else 2)
        pv = f.vreg()
        f.emit("load", pv, b, 8, False, False)
        o8 = f.vreg()
        f.emit("const", o8, 8)
        na = f.vreg()
        f.emit("bin", na, "+", b, o8, U64)
        nv = f.vreg()
        f.emit("load", nv, na, 8, True, False)
        r = f.vreg()
        f.emit("call", r, "wr", [fd, pv, nv], [False] * 3, False)
        f.emit("call", None, "bfree", [b], [False], False)
        f.calls = True
        return None, VOID

    def lower_cast(self, e, want):
        f = self.f
        if isinstance(e.ty, A.TName) and e.ty.name == "b":
            self.no_bool_call(e)
        to = self.resolve(e.ty)
        if to.kind == "vec":
            # f32x4(x): every lane gets x; a constant x is one constant in rodata
            lbl = self.splat_const(e.e, to, named=True)
            if lbl is not None:
                d = self.newv(to)
                f.emit("intr", d, "vconst", [], lbl, to)
                return d, to
            v, vt = self.rval(e.e, to.elem)
            if vt == to:
                return v, to
            if vt != to.elem:
                self.err(e, "%s(...) broadcasts a %s, got %s"
                         % (to, to.elem, vt))
            d = self.newv(to)
            f.emit("intr", d, "vsplat", [v], None, to)
            return d, to
        v, vt = self.rval(e.e, None)
        if vt.kind == "vec":
            self.err(e, "a vector converts only to itself; use \\vget or "
                        "\\vsum to get a scalar out")
        if vt.is_agg or to.is_agg:
            self.err(e, "cannot cast aggregates")
        if to == vt:
            return v, to
        if to == BOOL and vt.kind in ("int", "ptr"):
            z = f.vreg()
            f.emit("const", z, 0)
            d = f.vreg()
            f.emit("cmp", d, "!=", v, z, False)
            return d, to
        d = self.newv(to)
        f.emit("cvt", d, v, vt, to)
        return d, to

    # -- unary ---------------------------------------------------------------
    def lower_un(self, e, want):
        f = self.f
        if e.op == "-" and isinstance(e.a, A.IntLit) and want is not None \
                and want.kind == "int" and want.signed and want.size < 8 \
                and e.a.v == 1 << (want.size * 8 - 1):
            v = f.vreg()
            f.emit("const", v, -e.a.v)
            return v, want
        if e.op == "!":
            v, ty = self.rval(e.a, BOOL)
            if ty != BOOL:
                self.err(e, "! needs b, got %s" % ty)
            z = f.vreg()
            f.emit("const", z, 0)
            d = f.vreg()
            f.emit("cmp", d, "==", v, z, False)
            return d, BOOL
        v, ty = self.rval(e.a, want)
        if e.op == "-" and ty.kind == "vec":
            z = self.newv(ty)
            f.emit("intr", z, "vzero", [], None, ty)
            d = self.newv(ty)
            f.emit("intr", d, "vbin", [z, v], "-", ty)
            return d, ty
        if e.op == "-":
            if ty.kind == "float":
                d = f.vreg(True)
                f.emit("fun", d, "-", v, ty.bits)
                return d, ty
            if ty.kind != "int":
                self.err(e, "- needs a number, got %s" % ty)
            d = f.vreg()
            f.emit("un", d, "-", v, ty)
            return d, ty
        if e.op == "~":
            if ty.kind != "int":
                self.err(e, "~ needs an integer, got %s" % ty)
            d = f.vreg()
            f.emit("un", d, "~", v, ty)
            return d, ty
        raise CheckError("internal: unary %r" % e.op)

    # -- binary --------------------------------------------------------------
    def lower_bin(self, e, want):
        f = self.f
        op = e.op

        if op in ("&&", "||"):
            a, at = self.rval(e.a, BOOL)
            if at != BOOL:
                self.err(e, "%s needs b, got %s" % (op, at))
            d = f.vreg()
            lrhs = f.label("sc")
            lend = f.label("scend")
            f.emit("mov", d, a)
            if op == "&&":
                f.emit("br", a, lrhs, lend)
            else:
                f.emit("br", a, lend, lrhs)
            f.emit("label", lrhs)
            b, bt = self.rval(e.b, BOOL)
            if bt != BOOL:
                self.err(e, "%s needs b, got %s" % (op, bt))
            f.emit("mov", d, b)
            f.emit("jmp", lend)
            f.emit("label", lend)
            return d, BOOL

        if self.is_lit(e.a) and not self.is_lit(e.b):
            # `(5 == x)`: the literal takes its type from the other side
            b, bt = self.rval(e.b, want if op not in CMP else None)
            a, at = self.rval(e.a, S64 if bt.kind == "ptr" else bt)
            return self.finish_bin(e, op, a, at, b, bt)
        a, at = self.rval(e.a, want if op not in CMP else None)
        # a literal offset on a pointer is a count, not another pointer
        b, bt = self.rval(e.b, S64 if (at.kind == "ptr" and op not in CMP)
                          else at)
        return self.finish_bin(e, op, a, at, b, bt)

    def is_lit(self, e):
        if isinstance(e, A.Un) and e.op == "-":
            return self.is_lit(e.a)
        return isinstance(e, (A.IntLit, A.FltLit))

    def finish_bin(self, e, op, a, at, b, bt):
        f = self.f
        if at.kind == "vec" or bt.kind == "vec":
            if at != bt:
                self.err(e, "type mismatch: %s %s %s (broadcast a scalar "
                            "with %s(x))" % (at, op, bt,
                                             at if at.kind == "vec" else bt))
            ok = ("+", "-", "*", "/") if at.elem.kind == "float" \
                else ("+", "-", "*", "&", "|", "^")
            if op not in ok:
                self.err(e, "operator %r is not defined on %s" % (op, at))
            d = self.newv(at)
            f.emit("intr", d, "vbin", [a, b], op, at)
            return d, at
        if op in CMP and (at.is_agg or bt.is_agg):
            if at == bt and at == self.types.get("Str") \
                    and op in ("==", "!=") and "seq" in self.fns:
                d = f.vreg()
                f.emit("call", d, "seq", [a, b], [False, False], False)
                f.calls = True
                if op == "!=":
                    z = f.vreg()
                    f.emit("const", z, 0)
                    n = f.vreg()
                    f.emit("cmp", n, "==", d, z, False)
                    d = n
                return d, BOOL
            self.err(e, "%s cannot be applied to %s; compare the fields "
                        "(strings: include std.vibe, or use seq)" % (op, at))

        if op in CMP:
            if at.kind == "float" or bt.kind == "float":
                if at != bt:
                    self.err(e, "cannot compare %s with %s" % (at, bt))
                d = f.vreg()
                f.emit("fcmp", d, op, a, b, at.bits)
                return d, BOOL
            ok = (at == bt) or (at.kind == "ptr" and bt.kind == "ptr")
            if not ok:
                self.err(e, "cannot compare %s with %s" % (at, bt))
            signed = (at.kind == "int" and at.signed)
            d = f.vreg()
            f.emit("cmp", d, op, a, b, signed)
            return d, BOOL

        # pointer arithmetic: *T + int  /  *T - int
        if at.kind == "ptr" and bt.kind == "int" and op in ("+", "-"):
            sz = f.vreg()
            f.emit("const", sz, at.to.size)
            scaled = f.vreg()
            f.emit("bin", scaled, "*", b, sz, U64)
            d = f.vreg()
            f.emit("bin", d, op, a, scaled, U64)
            return d, at
        if at.kind == "ptr" and bt.kind == "ptr" and op == "-":
            diff = f.vreg()
            f.emit("bin", diff, "-", a, b, U64)
            sz = f.vreg()
            f.emit("const", sz, at.to.size)
            d = f.vreg()
            f.emit("bin", d, "/", diff, sz, S64)
            return d, S64

        if at.kind == "float":
            if at != bt:
                self.err(e, "type mismatch: %s %s %s" % (at, op, bt))
            if op not in FLT_BIN:
                self.err(e, "operator %r is not defined on %s" % (op, at))
            d = f.vreg(True)
            f.emit("fbin", d, op, a, b, at.bits)
            return d, at

        if at.kind != "int" or bt.kind != "int":
            self.err(e, "operator %r needs numbers, got %s and %s" % (op, at, bt))
        if at != bt:
            self.err(e, "type mismatch: %s %s %s (VIBE never converts silently)"
                     % (at, op, bt))
        if op not in INT_BIN:
            self.err(e, "operator %r is not defined on %s" % (op, at))
        if self.check and op in ("/", "%"):
            z = f.vreg()
            f.emit("const", z, 0)
            nz = f.vreg()
            f.emit("cmp", nz, "!=", b, z, False)
            self.guard(e, nz, "division by zero")
        d = f.vreg()
        f.emit("bin", d, op, a, b, at)
        return d, at

    # -- calls ---------------------------------------------------------------
    def lower_call(self, e, want=None, name=None, pre=None):
        f = self.f
        pre = pre or {}
        if name is None:
            if e.name in self.tbind and len(e.args) == 1:
                # T(x) inside a generic function is a cast
                return self.lower_cast(A.Cast(
                    A.TName(e.name, line=e.line, col=e.col), e.args[0],
                    line=e.line, col=e.col), want)
            if e.name in self.tfns:
                return self.generic_call(e, want, pre)
            name = e.name
        sig = self.fns.get(name)
        if sig is None:
            # a local or global holding a function pointer is callable too
            ent = self.scope.get(e.name)
            known = (ent is not None or e.name in self.globals)
            if known:
                fv, ft = self.rval(A.Ident(e.name, line=e.line, col=e.col), None)
                if ft.kind != "fn":
                    self.err(e, "%r is not callable (it is %s)" % (e.name, ft))
                return self.lower_indirect(e, fv, ft, e.args)
            self.err(e, "unknown function %r" % e.name)
        ext = self.prog.externs.get(name)
        extra = []
        if ext is not None and ext[3] and len(e.args) > len(sig.params):
            extra = e.args[len(sig.params):]
        elif len(e.args) != len(sig.params):
            self.err(e, "%s takes %d argument(s), got %d"
                     % (e.name, len(sig.params), len(e.args)))
        f.calls = True
        argv = []
        argf = []
        retslot = None
        if sig.ret.is_agg:
            retslot = f.slot(sig.ret.size, sig.ret.align, "ret")
            rv = f.vreg()
            f.emit("lea", rv, retslot)
            argv.append(rv)
            argf.append(False)
        for k, (a, pt) in enumerate(zip(e.args, sig.params)):
            v, vt = pre[k] if k in pre else self.rval(a, pt)
            self.assignable(e, pt, vt)
            if pt.is_agg:
                # pass a private copy by reference
                s = f.slot(pt.size, pt.align, "argcopy")
                c = f.vreg()
                f.emit("lea", c, s)
                f.emit("memcpy", c, v, pt.size)
                argv.append(c)
                argf.append(False)
            else:
                argv.append(v)
                argf.append(isfp(pt))
        for a in extra:
            # variadic tail: integers and pointers as 64-bit, floats as f64
            v, vt = self.rval(a, None)
            if vt.is_agg and vt == self.types.get("Str"):
                self.err(e, "pass s.p, not a %Str, to a C function")
            if vt.is_agg:
                self.err(e, "cannot pass %s to a variadic C function" % vt)
            if vt == F32:
                d2 = f.vreg(True)
                f.emit("cvt", d2, v, F32, F64)
                v = d2
            argv.append(v)
            argf.append(isfp(vt))
        if sig.ret == VOID:
            f.emit("call", None, name, argv, argf, False)
            return None, VOID
        d = self.newv(sig.ret)
        f.emit("call", d, name, argv, argf, isfp(sig.ret))
        if sig.ret.is_agg:
            return d, sig.ret
        return d, sig.ret


    def method_call(self, e, want):
        """x.f(a) is f(x, a) when x has no field f but a function f exists.
        The receiver is passed by address when f's first parameter is a
        pointer, so `v.push(3)` reaches `@ push (v *%Vec, x s64)`."""
        c = e.callee
        if not isinstance(c, A.Field):
            return None
        name = c.name
        if name in self.tbind or (name not in self.fns
                                  and name not in self.tfns):
            return None
        # the receiver is lowered exactly once: as a place when it is one
        # (so its address is available), otherwise as a value
        placeable = isinstance(c.base, (A.Ident, A.Index, A.Field, A.Deref))
        if placeable:
            try:
                ba, bt = self.lval(c.base)
                is_place = True
            except CheckError:
                is_place = False
                ba = None
        else:
            is_place = False
        if not is_place:
            bv, bt = self.rval(c.base, None)
        st = bt.to if bt.kind == "ptr" else bt
        if st.kind == "struct" and st.field(name) is not None:
            # a field holding a function pointer: leave it to the caller,
            # which lowers the receiver again; refuse if that would repeat
            # a side effect
            if has_side_effects(c.base):
                self.err(e, "'.%s' here is a field holding a function; bind "
                            "the receiver to a name first" % name)
            return None
        if is_place:
            if bt.is_agg:
                bv = ba           # an aggregate value is its address
            else:
                bv = self.ld(ba, bt)
        if name in self.fns:
            p0 = self.fns[name].params[0] if self.fns[name].params else None
            want_ptr = p0 is not None and p0.kind == "ptr"
        else:
            _, d = self.tfns[name]
            want_ptr = bool(d.params) and isinstance(d.params[0][1], A.TPtr)
        if want_ptr and bt.kind != "ptr":
            if bt.is_agg:
                # an aggregate value already is its address
                bv, bt = bv, PtrT(bt)
            elif is_place:
                bv, bt = ba, PtrT(bt)
            else:
                self.err(e, "%s wants the address of its receiver, but this "
                            "receiver is a value" % name)
        elif not want_ptr and bt.kind == "ptr" and bt.to.is_agg:
            # a pointer to a struct passed where the struct is expected:
            # the address is the value
            bt = bt.to
        call = A.Call(name, [c.base] + list(e.args), None,
                      line=e.line, col=e.col)
        return self.lower_call(call, want, pre={0: (bv, bt)})

    def lower_indirect(self, e, fv, sig, argexprs):
        """Call through a function pointer. Same ABI as a direct call."""
        f = self.f
        if len(argexprs) != len(sig.params):
            self.err(e, "this function takes %d argument(s), got %d"
                     % (len(sig.params), len(argexprs)))
        f.calls = True
        argv = []
        argf = []
        if sig.ret.is_agg:
            rs = f.slot(sig.ret.size, sig.ret.align, "ret")
            rv = f.vreg()
            f.emit("lea", rv, rs)
            argv.append(rv)
            argf.append(False)
        for a, pt in zip(argexprs, sig.params):
            v, vt = self.rval(a, pt)
            self.assignable(e, pt, vt)
            if pt.is_agg:
                sl = f.slot(pt.size, pt.align, "argcopy")
                c = f.vreg()
                f.emit("lea", c, sl)
                f.emit("memcpy", c, v, pt.size)
                argv.append(c)
                argf.append(False)
            else:
                argv.append(v)
                argf.append(isfp(pt))
        if sig.ret == VOID:
            f.emit("calli", None, fv, argv, argf, False)
            return None, VOID
        d = self.newv(sig.ret)
        f.emit("calli", d, fv, argv, argf, isfp(sig.ret))
        return d, sig.ret


def build_front(path, include_dirs=(), check=False):
    """The steps of build(), kept apart so the dump can also read the front end's
    global types. Returns (front end, program)."""
    fe = Front(include_dirs)
    fe.check = check
    fe.root = os.path.abspath(path)
    fe.load(path)
    fe.collect()
    return fe, fe.lower_all()


def build(path, include_dirs=(), check=False):
    return build_front(path, include_dirs, check)[1]
