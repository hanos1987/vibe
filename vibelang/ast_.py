"""VIBE AST nodes. Deliberately flat and uniform: every node carries `line`
so diagnostics are always precise."""


class Node:
    __slots__ = ("line", "col", "ty", "_file", "_std")

    def __init__(self, line=0, col=0):
        self.line = line
        self.col = col
        self.ty = None
        self._file = None
        self._std = False


def _mk(name, fields):
    """Build a small AST node class with the given extra fields."""
    ns = {"__slots__": tuple(fields), "NAME": name}

    def __init__(self, *args, line=0, col=0):
        Node.__init__(self, line, col)
        assert len(args) <= len(fields), (name, len(args), len(fields))
        args = list(args) + [None] * (len(fields) - len(args))
        for f, a in zip(fields, args):
            setattr(self, f, a)

    def __repr__(self):
        return "%s(%s)" % (name, ", ".join(repr(getattr(self, f)) for f in fields))

    ns["__init__"] = __init__
    ns["__repr__"] = __repr__
    return type(name, (Node,), ns)


# ---- type expressions (syntax, resolved later) -----------------------------
TName = _mk("TName", ["name"])            # s64, b, v ...
TPtr = _mk("TPtr", ["to"])
TArr = _mk("TArr", ["n", "elem"])
TNamed = _mk("TNamed", ["name", "targs"])          # %Point
TFn = _mk("TFn", ["params", "ret"])       # @(s64, s64) s64

# ---- declarations ----------------------------------------------------------
ExternDecl = _mk("ExternDecl", ["lib", "name", "params", "ret", "variadic", "csym"])
FnDecl = _mk("FnDecl", ["name", "params", "ret", "body", "entry", "pub", "tparams"])
StructDecl = _mk("StructDecl", ["name", "fields", "tparams"])
SumDecl = _mk("SumDecl", ["name", "variants", "tparams"])
GlobalDecl = _mk("GlobalDecl", ["name", "ty", "init", "mut", "const"])
Include = _mk("Include", ["path", "ns"])

# ---- statements ------------------------------------------------------------
Let = _mk("Let", ["name", "ty", "init", "mut"])
Assign = _mk("Assign", ["target", "value"])
Return = _mk("Return", ["value"])
If = _mk("If", ["cond", "then", "els"])
While = _mk("While", ["cond", "body"])
For = _mk("For", ["name", "lo", "hi", "body"])     # * i lo hi { }
Defer = _mk("Defer", ["stmt"])                  # ~ stmt
Break = _mk("Break", [])
Continue = _mk("Continue", [])
Match = _mk("Match", ["subject", "arms"])   # arms: [(Pattern, [stmt])]
ExprStmt = _mk("ExprStmt", ["expr"])
AsmBytes = _mk("AsmBytes", ["values"])

# ---- patterns --------------------------------------------------------------
PVar = _mk("PVar", ["variant", "binds"])    # |Var(a, b)
PWild = _mk("PWild", [])                    # |_

# ---- expressions -----------------------------------------------------------
IntLit = _mk("IntLit", ["v"])
FltLit = _mk("FltLit", ["v"])
StrLit = _mk("StrLit", ["v"])
Ident = _mk("Ident", ["name"])
Intrinsic = _mk("Intrinsic", ["name", "args"])   # \sqrt(x)
Embed = _mk("Embed", ["path", "base"])    # \embed("f"): the bytes of a file, at compile time
Bin = _mk("Bin", ["op", "a", "b"])
Un = _mk("Un", ["op", "a"])
Call = _mk("Call", ["name", "args", "targs"])
CallP = _mk("CallP", ["callee", "args"])
FnRef = _mk("FnRef", ["name"])            # @name  -- address of a function
Syscall = _mk("Syscall", ["num", "args"])
Index = _mk("Index", ["base", "idx"])
Field = _mk("Field", ["base", "name"])
Deref = _mk("Deref", ["p"])
Try = _mk("Try", ["e"])                     # e!  unwrap Ok/Some or return the Err/None
Addr = _mk("Addr", ["e"])
Cast = _mk("Cast", ["ty", "e"])
SizeOf = _mk("SizeOf", ["ty"])
StructLit = _mk("StructLit", ["tyname", "inits", "targs"])
ArrLit = _mk("ArrLit", ["items"])
SumLit = _mk("SumLit", ["tyname", "variant", "args", "targs"])
