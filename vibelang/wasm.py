"""VIBE WebAssembly backend: optimised IR to one wasm module, as bytes.

No toolchain: the module is written here, byte by byte. Three parts:

  encoder     LEB128, sections, the opcodes used
  structurer  IR control flow to nested block/loop/if, with the dominator
              tree (Ramsey, "Beyond Relooper", ICFP 2022)
  lowering    one wasm function per IR function; every vreg is a local

The contract with the JavaScript host (exports, imports, memory layout) is
in vibelang/web/vibe.js and vibelang/web/gpu.js.
"""

import math
import struct
import sys

from .opt import prune, optimise


class WasmError(Exception):
    pass


DATA_BASE = 4096            # 0..4096 stays unused: a null pointer reads zeros
STACK_SIZE = 1 << 20       # the shadow stack for slots, below the heap
PAGE = 65536
FREE = 1                    # the global with the first free range (global 0 is the stack pointer)
U64 = (1 << 64) - 1
I64_MIN = -(1 << 63)

# ---- value types and opcodes ------------------------------------------------

I32, I64, F32, F64, V128, FUNCREF = 0x7F, 0x7E, 0x7D, 0x7C, 0x7B, 0x70
EMPTY = 0x40                # block type with no result

UNREACHABLE, BLOCK, LOOP, IF, ELSE, END = 0x00, 0x02, 0x03, 0x04, 0x05, 0x0B
BR, RETURN, CALL, CALL_INDIRECT, DROP = 0x0C, 0x0F, 0x10, 0x11, 0x1A
BR_IF = 0x0D
LOCAL_GET, LOCAL_SET, LOCAL_TEE, GLOBAL_GET, GLOBAL_SET = 0x20, 0x21, 0x22, 0x23, 0x24
I64_LOAD, F32_LOAD, F64_LOAD = 0x29, 0x2A, 0x2B
# (size, signed) -> opcode of an integer load that widens to i64
LOAD_I64 = {(1, True): 0x30, (1, False): 0x31, (2, True): 0x32, (2, False): 0x33,
            (4, True): 0x34, (4, False): 0x35, (8, True): 0x29, (8, False): 0x29}
I64_STORE, F32_STORE, F64_STORE = 0x37, 0x38, 0x39
STORE_I64 = {1: 0x3C, 2: 0x3D, 4: 0x3E, 8: 0x37}
MEM_SIZE, MEM_GROW = 0x3F, 0x40
I32_CONST, I64_CONST, F64_CONST = 0x41, 0x42, 0x44
I32_EQ, I32_ADD, I32_SUB, I32_LT_U, I32_AND = 0x46, 0x6A, 0x6B, 0x49, 0x71
I32_MUL, I32_OR, I32_XOR, I32_NE = 0x6C, 0x72, 0x73, 0x47
I32_LOAD, I32_STORE = 0x28, 0x36
I64_EQ, I64_NE, I64_GT_U = 0x51, 0x52, 0x56
I64_LT_S, I64_LT_U, I64_GE_U = 0x53, 0x54, 0x5A
I64_CMP = {"==": (0x51, 0x51), "!=": (0x52, 0x52), "<": (0x53, 0x54), "<=": (0x57, 0x58),
           ">": (0x55, 0x56), ">=": (0x59, 0x5A)}          # (signed, unsigned)
# the same comparisons on i32: each opcode is 11 below its i64 one
I32_CMP = {o: (s_ - 11, u_ - 11) for o, (s_, u_) in I64_CMP.items()}
# the operators whose low 32 bits depend only on the low 32 bits of the operands
W32_OPS = {"+": I32_ADD, "-": I32_SUB, "*": I32_MUL, "&": I32_AND, "|": I32_OR, "^": I32_XOR}
F64_CMP = {"==": 0x61, "!=": 0x62, "<": 0x63, ">": 0x64, "<=": 0x65, ">=": 0x66}
F64_GE, F64_LT = 0x66, 0x63
I64_CLZ, I64_CTZ, I64_POPCNT = 0x79, 0x7A, 0x7B
I64_ADD, I64_SUB, I64_MUL, I64_DIV_S, I64_DIV_U, I64_REM_S, I64_REM_U = (
    0x7C, 0x7D, 0x7E, 0x7F, 0x80, 0x81, 0x82)
I64_AND, I64_OR, I64_XOR, I64_SHL, I64_SHR_S, I64_SHR_U = 0x83, 0x84, 0x85, 0x86, 0x87, 0x88
I64_EXT8_S, I64_EXT16_S, I64_EXT32_S = 0xC2, 0xC3, 0xC4
F32_SQRT, F32_ADD, F32_SUB, F32_MUL, F32_DIV = 0x91, 0x92, 0x93, 0x94, 0x95
F32_NEG, F32_CONST = 0x8C, 0x43
F32_CMP = {"==": 0x5B, "!=": 0x5C, "<": 0x5D, ">": 0x5E, "<=": 0x5F, ">=": 0x60}
F64_NEG, F64_SQRT, F64_ADD, F64_SUB, F64_MUL, F64_DIV = 0x9A, 0x9F, 0xA0, 0xA1, 0xA2, 0xA3
I32_WRAP_I64 = 0xA7
I64_TRUNC_F64_S, I64_TRUNC_F64_U = 0xB0, 0xB1
I64_EXTEND_I32_S, I64_EXTEND_I32_U = 0xAC, 0xAD
F32_CONVERT_I64_S, F32_CONVERT_I64_U = 0xB4, 0xB5
F32_DEMOTE_F64, F64_CONVERT_I64_S, F64_CONVERT_I64_U, F64_PROMOTE_F32 = 0xB6, 0xB9, 0xBA, 0xBB
I64_REINTERPRET_F64, F64_REINTERPRET_I64 = 0xBD, 0xBF
PREFIX_FC, PREFIX_FD = 0xFC, 0xFD
FC_I64_TRUNC_SAT_F64_S = 0x06
FC_MEMORY_COPY, FC_MEMORY_FILL = 0x0A, 0x0B
SIMD_V128_LOAD, SIMD_V128_STORE, SIMD_V128_CONST, SIMD_BITSELECT = 0x00, 0x0B, 0x0C, 0x52
# SIMD128 per lane type: tag -> opcodes
SIMD_SPLAT = {"f32": 0x13, "f64": 0x14, "i32": 0x11}
SIMD_EXTRACT = {"f32": 0x1F, "f64": 0x21, "i32": 0x1B}
SIMD_ADD = {"f32": 0xE4, "f64": 0xF0, "i32": 0xAE}
SIMD_SUB = {"f32": 0xE5, "f64": 0xF1, "i32": 0xB1}
SIMD_MUL = {"f32": 0xE6, "f64": 0xF2, "i32": 0xB5}
SIMD_DIV = {"f32": 0xE7, "f64": 0xF3}
SIMD_SQRT = {"f32": 0xE3, "f64": 0xEF}
SIMD_LT = {"f32": 0x43, "f64": 0x49, "i32": 0x39}
SIMD_BITOPS = {"&": 0x4E, "|": 0x50, "^": 0x51}          # whole-vector, integer lanes
SIMD_GT = {"f32": 0x44, "f64": 0x4A, "i32": 0x3B}
SCALAR_ADD = {"f32": F32_ADD, "f64": F64_ADD, "i32": I32_ADD}

# The helper functions: name -> (params, result). Bodies are in helper_body.
HELPERS = {
    "f2i": ((F64,), (I64,)),
    "f2u": ((F64,), (I64,)),
    "srem": ((I64, I64), (I64,)),
    "bswap": ((I64,), (I64,)),
    "mmap": ((I64,), (I64,)),
    "munmap": ((I64, I64), (I64,)),
    "clock": ((I64,), (I64,)),
}

# The host core, module "vibe". Order and types are the contract.
VIBE_IMPORTS = (
    ("write", (I32, I32, I32), (I32,)),
    ("exit", (I32,), ()),
    ("now", (), (F64,)),
    ("sys", (I32, I64, I64, I64, I64, I64, I64), (I64,)),
)
TERMINATORS = ("jmp", "br", "brc", "fbrc", "ret", "trap")


# ---- binary encoding ---------------------------------------------------------

def uleb(n):
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def sleb(n):
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if (n == 0 and not byte & 0x40) or (n == -1 and byte & 0x40):
            out.append(byte)
            return bytes(out)
        out.append(byte | 0x80)


def vec(items):
    return uleb(len(items)) + b"".join(items)


def name_bytes(s):
    data = s.encode()
    return uleb(len(data)) + data


def section(sid, payload):
    return bytes([sid]) + uleb(len(payload)) + payload


def f64_bytes(x):
    return struct.pack("<d", x)


def round_f32(x):
    try:
        return struct.unpack("<f", struct.pack("<f", x))[0]
    except OverflowError:
        return math.copysign(math.inf, x)


def is_wide(t):
    """A 256-bit vector: held as two v128 locals (low and high half)."""
    return t.kind == "vec" and t.size == 32


def kind_of(t):
    """The wasm value type of an IR value of type t."""
    if t.kind == "vec":
        return V128
    if t.kind == "float":
        return F64
    return I64


def ext_type(t):
    """The wasm type of a C extern's parameter or result."""
    if t.kind == "float":
        return F32 if t.bits == 32 else F64
    if t.kind == "int" and t.size == 8:
        return I64
    if t.kind in ("int", "bool", "ptr"):
        return I32
    if t.kind == "fn":
        return I32          # a function pointer: its table index
    raise WasmError("extern values of type %s are not available on the wasm target"
                    % t)


def vkind(f, v):
    if v in f.vec_vregs:
        return V128
    if v in f.float_vregs:
        return F64
    return I64


def fits(x, form):
    """Whether the integer x is exact in a 32-bit form: "s" sign-extended, "z" zero-extended."""
    if form == "s":
        return -0x80000000 <= x < 0x80000000
    return 0 <= x < 0x100000000


def forms_fitting(x):
    return {f for f in ("s", "z") if fits(x, f)}


def int32(ty):
    return ty is not None and ty.kind == "int" and ty.size == 4


def zero_of(kind):
    if kind == F64:
        return bytes([F64_CONST]) + bytes(8)
    if kind == V128:
        return bytes([PREFIX_FD]) + uleb(SIMD_V128_CONST) + bytes(16)
    return bytes([I64_CONST, 0])


# ---- the memory helpers: mmap and munmap ---------------------------------------
#
# Wasm memory only grows, so freed memory is kept in the module and used again.
# The free ranges are a list sorted by address, and no two overlap or touch. The
# global FREE holds the address of the first one (0 = none). The first 16 bytes of
# a range are its header: [+0] the next range, [+8] the range's end address.
# Addresses are i64 here, because the top of memory can be 2^32.

def h_get(k):
    return bytes([LOCAL_GET, k])


def h_set(k):
    return bytes([LOCAL_SET, k])


def h_const(n):
    return bytes([I64_CONST]) + sleb(n)


def h_load(at, off):
    """The i64 at off from the address in local at."""
    return h_get(at) + bytes([I32_WRAP_I64, I64_LOAD, 3, off])


def h_store(at, off, val):
    """Local val stored at off from the address in local at."""
    return h_get(at) + bytes([I32_WRAP_I64]) + h_get(val) + bytes([I64_STORE, 3, off])


def h_fail(err):
    """Return err when the i32 on the stack is not 0."""
    return bytes([IF, EMPTY]) + h_const(err) + bytes([RETURN, END])


def h_top():
    """The size of the memory in bytes."""
    return bytes([MEM_SIZE, 0, I64_EXTEND_I32_U]) + h_const(16) + bytes([I64_SHL])


def h_grow():
    """memory.grow by the bytes on the stack: the old size in pages, or -1."""
    return h_const(16) + bytes([I64_SHR_U, I32_WRAP_I64, MEM_GROW, 0, I64_EXTEND_I32_S])


def h_link(prev, val):
    """Local val becomes the range after the one in prev, or the first when prev is 0."""
    return (h_get(prev) + h_const(0) + bytes([I64_NE, IF, EMPTY]) + h_store(prev, 0, val)
            + bytes([ELSE]) + h_get(val) + bytes([GLOBAL_SET, FREE, END]))


def h_fill(at, size):
    """Zeros from the address in local at; size is the code that pushes the i64 length."""
    return (h_get(at) + bytes([I32_WRAP_I64, I32_CONST, 0]) + size
            + bytes([I32_WRAP_I64, PREFIX_FC, FC_MEMORY_FILL, 0]))


def mmap_body():
    """mmap(n): zeroed memory, whole 64 KiB pages. The first free range that fits gives
    its front; else a range at the top of memory is grown by what is missing; else the
    memory grows by the whole size. -22 (EINVAL) for n == 0, -12 (ENOMEM) when the
    memory cannot grow (the free list is then unchanged)."""
    n, size, prev, cur, end, nxt = range(6)
    b = bytearray()
    # size = the pages that hold n bytes; no overflow for any n
    b += h_get(n) + h_const(16) + bytes([I64_SHR_U]) + h_get(n) + h_const(65535)
    b += bytes([I64_AND]) + h_const(0) + bytes([I64_NE, I64_EXTEND_I32_U, I64_ADD]) + h_set(size)
    b += h_get(size) + h_const(0) + bytes([I64_EQ]) + h_fail(-22)
    b += h_get(size) + h_const(PAGE) + bytes([I64_GT_U]) + h_fail(-12)
    # size in bytes
    b += h_get(size) + h_const(16) + bytes([I64_SHL]) + h_set(size)
    b += bytes([GLOBAL_GET, FREE]) + h_set(cur)
    # the list is empty: nothing to search
    b += h_get(cur) + h_const(0) + bytes([I64_NE, IF, EMPTY, LOOP, EMPTY])
    b += h_load(cur, 8) + h_set(end) + h_load(cur, 0) + h_set(nxt)
    b += h_get(end) + h_get(cur) + bytes([I64_SUB]) + h_get(size) + bytes([I64_GE_U, IF, EMPTY])
    # it fits. What is left of it (n is now its address) takes its place in the list
    b += h_get(cur) + h_get(size) + bytes([I64_ADD]) + h_set(n)
    b += h_get(n) + h_get(end) + bytes([I64_NE, IF, EMPTY])
    b += h_store(n, 0, nxt) + h_store(n, 8, end) + h_get(n) + h_set(nxt) + bytes([END])
    b += h_link(prev, nxt) + h_fill(cur, h_get(size)) + h_get(cur) + bytes([RETURN, END])
    # on to the next range; at the last one, cur and end stay on it
    b += h_get(nxt) + h_const(0) + bytes([I64_NE, IF, EMPTY])
    b += h_get(cur) + h_set(prev) + h_get(nxt) + h_set(cur) + bytes([BR, 1, END, END])
    # none fits. If the last range ends at the top of memory, grow by the shortfall (nxt is 0 here)
    b += h_get(end) + h_top() + bytes([I64_EQ, IF, EMPTY])
    b += h_get(size) + h_get(end) + h_get(cur) + bytes([I64_SUB, I64_SUB]) + h_grow()
    b += h_const(-1) + bytes([I64_EQ]) + h_fail(-12) + h_link(prev, nxt)
    b += h_fill(cur, h_get(end) + h_get(cur) + bytes([I64_SUB]))
    b += h_get(cur) + bytes([RETURN, END, END])
    # new memory, already zero
    b += h_get(size) + h_grow() + h_set(cur)
    b += h_get(cur) + h_const(-1) + bytes([I64_EQ]) + h_fail(-12)
    b += h_get(cur) + h_const(16) + bytes([I64_SHL])
    return bytes(b)


def munmap_body(base):
    """munmap(a, n): the range a .. a + n (n rounded up to 64 KiB) becomes free, merged
    with every free range it overlaps or touches, so freeing twice does no harm. base is
    the initial memory size: the data and the stack below it are never freed. -22
    (EINVAL) for a range that is not whole pages of the memory above base, else 0."""
    a, n, end, prev, cur, e = range(6)
    b = bytearray()
    b += h_get(a) + h_const(65535) + bytes([I64_AND]) + h_const(0) + bytes([I64_NE])
    b += h_get(n) + h_const(0) + bytes([I64_EQ, I32_OR])
    b += h_get(n) + h_const(1 << 32) + bytes([I64_GT_U, I32_OR])
    # signed, so an address of 2^63 or more fails here and a + n below cannot wrap
    b += h_get(a) + h_const(base) + bytes([I64_LT_S, I32_OR]) + h_fail(-22)
    b += h_get(a) + h_get(n) + h_const(65535) + bytes([I64_ADD]) + h_const(-65536)
    b += bytes([I64_AND, I64_ADD]) + h_set(end)
    b += h_get(end) + h_top() + bytes([I64_GT_U]) + h_fail(-22)
    b += bytes([GLOBAL_GET, FREE]) + h_set(cur)
    # skip the ranges that end before a
    b += bytes([BLOCK, EMPTY, LOOP, EMPTY])
    b += h_get(cur) + h_const(0) + bytes([I64_EQ, BR_IF, 1])
    b += h_load(cur, 8) + h_get(a) + bytes([I64_GE_U, BR_IF, 1])
    b += h_get(cur) + h_set(prev) + h_load(cur, 0) + h_set(cur) + bytes([BR, 0, END, END])
    # take in every range that starts at or before end
    b += bytes([BLOCK, EMPTY, LOOP, EMPTY])
    b += h_get(cur) + h_const(0) + bytes([I64_EQ, BR_IF, 1])
    b += h_get(cur) + h_get(end) + bytes([I64_GT_U, BR_IF, 1])
    b += h_get(cur) + h_get(a) + bytes([I64_LT_U, IF, EMPTY]) + h_get(cur) + h_set(a) + bytes([END])
    b += h_load(cur, 8) + h_set(e)
    b += h_get(e) + h_get(end) + bytes([I64_GT_U, IF, EMPTY]) + h_get(e) + h_set(end) + bytes([END])
    b += h_load(cur, 0) + h_set(cur) + bytes([BR, 0, END, END])
    b += h_store(a, 0, cur) + h_store(a, 8, end) + h_link(prev, a) + h_const(0)
    return bytes(b)


def helper_body(name, helper, vibe, base):
    """(local groups, code) of a helper. helper(name) gives a function index,
    vibe(name) the index of a host import, base the initial memory size."""
    b = bytearray()
    if name == "f2i":
        # (x >= -2^63 && x < 2^63) ? trunc(x) : INT64_MIN, as vibe_f2i
        b += bytes([0x20, 0, F64_CONST]) + f64_bytes(-2.0 ** 63) + bytes([F64_GE])
        b += bytes([0x20, 0, F64_CONST]) + f64_bytes(2.0 ** 63) + bytes([F64_LT, I32_AND])
        b += bytes([IF, I64, 0x20, 0, I64_TRUNC_F64_S, ELSE, I64_CONST])
        b += sleb(I64_MIN) + bytes([END])
        return [], bytes(b)
    if name == "f2u":
        # !(x >= 0) -> f2i; x < 2^64 -> unsigned trunc; else INT64_MIN
        b += bytes([0x20, 0, F64_CONST]) + f64_bytes(0.0) + bytes([F64_GE, IF, I64])
        b += bytes([0x20, 0, F64_CONST]) + f64_bytes(2.0 ** 64) + bytes([F64_LT, IF, I64])
        b += bytes([0x20, 0, I64_TRUNC_F64_U, ELSE, I64_CONST]) + sleb(I64_MIN)
        b += bytes([END, ELSE, 0x20, 0, 0x10]) + uleb(helper("f2i")) + bytes([END])
        return [], bytes(b)
    if name == "srem":
        # INT64_MIN % -1 traps, as on x86; wasm would give 0
        b += bytes([0x20, 0, I64_CONST]) + sleb(I64_MIN) + bytes([I64_EQ])
        b += bytes([0x20, 1, I64_CONST]) + sleb(-1) + bytes([I64_EQ, I32_AND])
        b += bytes([IF, EMPTY, UNREACHABLE, END, 0x20, 0, 0x20, 1, I64_REM_S])
        return [], bytes(b)
    if name == "bswap":
        for mask, shift in ((0x00FF00FF00FF00FF, 8), (0x0000FFFF0000FFFF, 16)):
            b += bytes([0x20, 0, I64_CONST]) + sleb(mask) + bytes([I64_AND, I64_CONST])
            b += sleb(shift) + bytes([I64_SHL, 0x20, 0, I64_CONST]) + sleb(shift)
            b += bytes([I64_SHR_U, I64_CONST]) + sleb(mask) + bytes([I64_AND, I64_OR, LOCAL_SET, 0])
        b += bytes([0x20, 0, I64_CONST, 32, I64_SHL, 0x20, 0, I64_CONST, 32, I64_SHR_U])
        b += bytes([I64_OR, LOCAL_SET, 0, LOCAL_GET, 0])
        return [], bytes(b)
    if name == "mmap":
        return [(5, I64)], mmap_body()
    if name == "munmap":
        return [(4, I64)], munmap_body(base)
    if name == "clock":
        # clock_gettime: sec and nsec from the host's ms clock, written to ts
        b += bytes([0x10]) + uleb(vibe("now")) + bytes([F64_CONST]) + f64_bytes(1e6) + bytes([F64_MUL])
        b += bytes([PREFIX_FC]) + uleb(FC_I64_TRUNC_SAT_F64_S) + bytes([LOCAL_SET, 1])
        b += bytes([0x20, 0, I32_WRAP_I64, 0x20, 1, I64_CONST]) + sleb(10 ** 9)
        b += bytes([I64_DIV_S, I64_STORE, 3, 0])
        b += bytes([0x20, 0, I32_WRAP_I64, 0x20, 1, I64_CONST]) + sleb(10 ** 9)
        b += bytes([I64_REM_S, I64_STORE, 3, 8, I64_CONST, 0])
        return [(1, I64)], bytes(b)
    raise WasmError("no helper %s" % name)


# ---- the structurer ----------------------------------------------------------

class Block:
    """A basic block: a label, straight-line ops and an optional terminator."""

    def __init__(self):
        self.label = None
        self.body = []
        self.term = None


class FuncGen:
    """Lowers one IR function to a wasm function body."""

    def __init__(self, gen, f):
        self.g = gen
        self.f = f
        self.out = bytearray()
        self.lid = {}
        self.hid = {}           # wide vector vreg -> local of its high half
        self.f32 = set()        # float vregs held as f32 locals
        self.remat = {}         # constant vreg -> value, written at each read
        self.a32 = set()        # integer vregs held as i32 locals (addr_vregs)
        self.w32 = {}           # integer vregs held as i32 locals, with their form
        self.used = set()       # vregs some instruction reads or writes
        self.param_kinds = []
        for _, pty, _ in f.params:
            self.param_kinds += [V128, V128] if is_wide(pty) else [kind_of(pty)]
        self.results = [V128, V128] if is_wide(f.ret) else [kind_of(f.ret)]

    # -- entry point -------------------------------------------------------
    def lower(self):
        f = self.f
        self.f32 = self.f32_vregs()
        self.build_frame()
        self.split()
        if self.blocks:
            self.analyse()
            self.remat = self.remat_vregs()
        self.a32 = self.addr_vregs()
        self.w32 = self.w32_vregs()
        self.used = used_vregs(f)
        self.build_locals()
        if f.slots:
            # sp = global.sp - frame; trap if it would run into the data
            self.out += bytes([GLOBAL_GET, 0, I32_CONST]) + sleb(self.frame)
            self.out += bytes([I32_SUB, LOCAL_TEE]) + uleb(self.sp)
            self.out += bytes([I32_CONST]) + sleb(self.g.stack_limit)
            self.out += bytes([I32_LT_U, IF, EMPTY, UNREACHABLE, END])
            self.out += bytes([LOCAL_GET]) + uleb(self.sp) + bytes([GLOBAL_SET, 0])
        if self.blocks:
            self.do_tree(0, [])
        self.out.append(UNREACHABLE)
        groups = []
        for kind in self.kinds:
            if groups and groups[-1][1] == kind:
                groups[-1][0] += 1
            else:
                groups.append([1, kind])
        decl = vec([uleb(n) + bytes([k]) for n, k in groups])
        return decl + bytes(self.out) + bytes([END])

    # -- constants written at each use ---------------------------------------
    def remat_vregs(self):
        """Integer constants that need no local: a vreg written once, by a const,
        whose every read is dominated by that write. Such a read writes the
        constant itself. Returns {vreg: value}."""
        writes, reads = {}, {}
        for b, blk in enumerate(self.blocks):
            seq = blk.body + ([blk.term] if blk.term is not None else [])
            for p, ins in enumerate(seq):
                for v in ins_writes(ins):
                    writes.setdefault(v, []).append((b, p, ins))
                for v in ins_reads(ins):
                    reads.setdefault(v, []).append((b, p))
        params = {pv for _, _, pv in self.f.params}
        out = {}
        for v, ws in writes.items():
            if len(ws) != 1 or v in params or ws[0][2].op != "const":
                continue
            db, dp, ins = ws[0]
            # a read in unreachable code never runs, so it needs no dominance
            if all((ub == db and up > dp) or ub not in self.rpo
                   or (ub != db and self.dominates(db, ub))
                   for ub, up in reads.get(v, [])):
                out[v] = to_signed(ins.b)
        return out

    # -- address vregs: i32 locals ---------------------------------------------
    def addr_vregs(self):
        """The integer vregs that can be i32 locals.

        A vreg qualifies when every read of it is a memory address, or an add,
        subtract or multiply whose result is itself such a vreg. Only the low
        32 bits of such a value are ever used, and address maths mod 2^32 is
        the same as the 64-bit maths followed by a wrap, so the i64 adds and
        the wrap at every access go away. Arithmetic whose type narrows below
        32 bits is left out, since the narrowing would change those bits.
        The set is the largest one that holds: a vreg drops out when one of
        its reads stops qualifying, and the rest is checked again."""
        f = self.f
        cand = set()
        for i in f.ins:
            cand.update(v for v in ins_writes(i) + ins_reads(i) if v is not None)
        cand -= set(f.float_vregs) | set(f.vec_vregs) | set(self.remat)
        cand -= {pv for _, _, pv in f.params}
        A = set(cand)
        changed = True
        while changed:
            changed = False
            for i in f.ins:
                for v, ok in self.address_reads(i, A):
                    if not ok and v in A:
                        A.discard(v)
                        changed = True
        return A

    # -- 32-bit integer locals: i32 where the values are s32 or u32 -----------
    def w32_vregs(self):
        """The integer vregs that can be i32 locals, each with its form.

        An i32 local keeps the low 32 bits of its value. The value is that local
        sign-extended (form "s", an s32 value) or zero-extended (form "z", a u32
        value, or a 0 or 1 compare result), and a read that needs the 64-bit value
        extends it so. A vreg qualifies when every write gives it one such form:
        an s32 or u32 add, subtract, multiply, and, or, xor, negation or
        complement (the low 32 bits of those depend only on the low 32 bits of
        the operands), a 4-byte load, a compare, a constant that fits the form,
        or a copy of such a vreg. Copies tie vregs into one form, as in
        f32_vregs. Shifts, divisions and remainders are left out: their results
        depend on bits above the low 32."""
        f = self.f
        cand = set()
        for i in f.ins:
            cand.update(v for v in ins_writes(i) + ins_reads(i) if v is not None)
        cand -= set(f.float_vregs) | set(f.vec_vregs) | set(self.remat) | set(self.a32)
        cand -= {pv for _, _, pv in f.params}
        need, allow, bad = {}, {}, set()
        parent = {}

        def find(v):
            parent.setdefault(v, v)
            while parent[v] != v:
                parent[v] = parent[parent[v]]
                v = parent[v]
            return v

        for i in f.ins:
            if i.op not in WRITES or i.a is None or i.a not in cand:
                continue
            v, op = i.a, i.op
            if op == "const":
                allow[v] = allow.get(v, {"s", "z"}) & forms_fitting(to_signed(i.b))
            elif op in ("bin", "bini"):
                if i.b in W32_OPS and int32(i.e):
                    need.setdefault(v, set()).add("s" if i.e.signed else "z")
                else:
                    bad.add(v)
            elif op == "un":
                if int32(i.d):
                    need.setdefault(v, set()).add("s" if i.d.signed else "z")
                else:
                    bad.add(v)
            elif op in ("cmp", "cmpi", "fcmp"):
                need.setdefault(v, set()).add("z")
            elif op in ("load", "loadd", "loadx"):
                size, signed, isf = (i.c, i.d, i.e) if op == "load" else i.d
                if size == 4 and not isf:
                    need.setdefault(v, set()).add("s" if signed else "z")
                else:
                    bad.add(v)
            elif op == "mov":
                src = i.b
                if src in self.remat:
                    allow[v] = allow.get(v, {"s", "z"}) & forms_fitting(self.remat[src])
                elif src in cand:
                    parent[find(v)] = find(src)
                else:
                    bad.add(v)
            else:
                bad.add(v)
        groups = {}
        for v in cand:
            groups.setdefault(find(v), []).append(v)
        out = {}
        for members in groups.values():
            if any(v in bad for v in members):
                continue
            needs = set()
            ok = {"s", "z"}
            for v in members:
                needs |= need.get(v, set())
                ok &= allow.get(v, {"s", "z"})
            if len(needs) > 1 or not ok or (needs and not needs <= ok):
                continue
            form = needs.pop() if needs else ("s" if "s" in ok else "z")
            for v in members:
                out[v] = form
        return out

    @staticmethod
    def address_reads(i, A):
        """(vreg, ok) for each read of instruction i. ok means the read takes
        the low 32 bits of the vreg and so suits an i32 local in A."""
        op = i.op
        if op in ("load", "loadd"):
            return [(i.b, True)]
        if op == "loadx":
            return [(i.b, True), (i.c[0], True)]
        if op in ("store", "stored"):
            return [(i.a, True), (i.b if op == "store" else i.c, False)]
        if op == "storex":
            return [(i.a, True), (i.b[0], True), (i.c, False)]
        if op in ("memcpy", "memzero"):
            return [(i.a, True)] + ([(i.b, True)] if op == "memcpy" else [])
        if op == "intr" and i.b in ("load", "store", "vload", "vstore"):
            # a memory access takes its address as the low 32 bits; a stored value is not one
            return [(i.c[0], True)] + [(v, False) for v in i.c[1:]]
        if op == "mov":
            return [(i.b, i.a in A)]
        if addr_arith(i, A):
            return [(v, True) for v in ins_reads(i)]
        return [(v, False) for v in ins_reads(i)]

    # -- float locals: f32 where the values are f32 ---------------------------
    def f32_vregs(self):
        """The float vregs that can be f32 locals.

        A vreg qualifies when every op that writes it makes an exact f32 value
        (fconst 32, fbin 32, f32 load, cvt to 32 bits, sqrt 32, or a copy or
        negation of such a vreg) and no op reads it as f64. Copies, negations
        and comparisons tie their vregs together, so a tied group is f32 or
        f64 as a whole. Values stay bit-identical: the f64 locals held exactly
        these f32 values, and demote of them was the identity."""
        f = self.f
        floats = f.float_vregs
        parent = {}

        def find(v):
            parent.setdefault(v, v)
            while parent[v] != v:
                parent[v] = parent[parent[v]]
                v = parent[v]
            return v

        def link(a, b):
            if a in floats and b in floats:
                parent[find(a)] = find(b)

        f64_needed, f32_def = set(), set()

        def touch(v, bits, is_def):
            if v is None or v not in floats or v in f.vec_vregs:
                return
            find(v)
            if bits == 64:
                f64_needed.add(v)
            elif is_def:
                f32_def.add(v)

        for _, _, pv in f.params:
            touch(pv, 64, False)
        for i in f.ins:
            op = i.op
            if op == "fconst":
                touch(i.a, i.c, True)
            elif op == "fbin":
                touch(i.a, i.e, True)
                touch(i.c, i.e, False)
                touch(i.d, i.e, False)
            elif op == "fun":
                link(i.a, i.c)
            elif op == "fcmp":
                link(i.c, i.d)
            elif op == "mov":
                link(i.a, i.b)
            elif op == "load":
                if i.e:
                    touch(i.a, 8 * i.c, True)
            elif op == "loadd" or op == "loadx":
                if i.d[2]:
                    touch(i.a, 8 * i.d[0], True)
            elif op == "store":
                if i.d:
                    touch(i.b, 8 * i.c, False)
            elif op in ("stored", "storex"):
                if i.d[1]:
                    touch(i.c, 8 * i.d[0], False)
            elif op == "cvt":
                if i.c.kind == "float":
                    touch(i.b, i.c.bits, False)
                if i.d.kind == "float":
                    touch(i.a, i.d.bits, True)
            elif op == "intr":
                if i.b == "sqrt":
                    touch(i.a, i.e, True)
                    touch(i.c[0], i.e, False)
                elif i.b == "vsplat":
                    # a splat reads its scalar at the lane width: no f64 for an f32 lane
                    touch(i.c[0], i.e.elem.bits if i.e.elem.kind == "float" else 64, False)
                elif i.b == "bits":
                    touch(i.c[0], 64, False)
                elif i.b == "fbits":
                    touch(i.a, 64, True)
                else:
                    for v in i.c:
                        touch(v, 64, False)
                    touch(i.a, 64, True)
            elif op in ("call", "calli"):
                for v in i.c:
                    touch(v, 64, False)
                touch(i.a, 64, True)
            elif op == "ret":
                touch(i.a, 64, False)
            elif op == "fbrc":
                link(i.b, i.c)
        bad = {find(v) for v in f64_needed}
        good = {find(v) for v in f32_def}
        return {v for v in parent if find(v) in good and find(v) not in bad}

    def lkind(self, v):
        if v in self.f32:
            return F32
        if v in self.a32 or v in self.w32:
            return I32
        return vkind(self.f, v)

    def fconv(self, have, want):
        """Convert the float on the stack from have bits to want bits."""
        if have == 32 and want == 64:
            self.out.append(F64_PROMOTE_F32)
        elif have == 64 and want == 32:
            self.out.append(F32_DEMOTE_F64)

    def fpush(self, v, bits):
        """Push float vreg v as an f{bits} value."""
        self.get(v)
        self.fconv(32 if v in self.f32 else 64, bits)

    def fpop(self, v, bits):
        """Pop an f{bits} value into float vreg v, or drop it when v is None."""
        if v is None:
            self.out.append(DROP)
            return
        self.fconv(bits, 32 if v in self.f32 else 64)
        self.put(v)

    # -- locals, frame ------------------------------------------------------
    def build_locals(self):
        f = self.f
        pvs = set()
        k = 0
        for _, pty, pv in f.params:
            pvs.add(pv)
            self.lid[pv] = k
            if is_wide(pty):
                self.hid[pv] = k + 1
            k += 2 if is_wide(pty) else 1
        n = len(self.param_kinds)
        self.kinds = []
        for kind in (I64, F64, F32, I32, V128):
            for v in range(f.nvreg):
                if v in pvs or v in self.remat or v not in self.used or self.lkind(v) != kind:
                    continue
                self.lid[v] = n
                n += 1
                self.kinds.append(kind)
                if v in f.vec_vregs and is_wide(f.vec_vregs[v]):
                    self.hid[v] = n
                    n += 1
                    self.kinds.append(V128)
        self.sp = None
        if f.slots:
            self.sp = n
            n += 1
            self.kinds.append(I32)
        self.t32 = n
        self.kinds.append(I32)
        self.t64 = n + 1
        self.kinds.append(I64)
        self.nparams = len(self.param_kinds)

    def build_frame(self):
        off = 0
        self.slot_off = {}
        for s in self.f.slots:
            a = max(s.align, 1)
            off = (off + a - 1) // a * a
            self.slot_off[s.idx] = off
            off += s.size
        self.frame = (off + 15) & ~15

    # -- small emitters -----------------------------------------------------
    def get(self, v):
        """Push v. A wide vector pushes its low half, then its high half."""
        if v in self.remat:
            self.i64c(self.remat[v])
            return
        self.out += bytes([LOCAL_GET]) + uleb(self.lid[v])
        if v in self.a32:
            self.out.append(I64_EXTEND_I32_U)
        elif v in self.w32:
            self.out.append(I64_EXTEND_I32_S if self.w32[v] == "s" else I64_EXTEND_I32_U)
        if v in self.hid:
            self.out += bytes([LOCAL_GET]) + uleb(self.hid[v])

    def put(self, v):
        if v is None:
            self.out.append(DROP)
        else:
            if v in self.hid:
                self.out += bytes([LOCAL_SET]) + uleb(self.hid[v])
            if v in self.a32 or v in self.w32:
                self.out.append(I32_WRAP_I64)
            self.out += bytes([LOCAL_SET]) + uleb(self.lid[v])

    def get32(self, v):
        """Push the low 32 bits of v: an address part, or an operand of i32 maths."""
        if v in self.remat:
            self.out += bytes([I32_CONST]) + sleb(s32(self.remat[v]))
        elif v in self.a32 or v in self.w32:
            self.out += bytes([LOCAL_GET]) + uleb(self.lid[v])
        else:
            self.get(v)
            self.out.append(I32_WRAP_I64)

    def put32(self, v):
        """Pop an i32 into an i32 local of v."""
        self.out += bytes([LOCAL_SET]) + uleb(self.lid[v])

    def get_half(self, v, h):
        self.out += bytes([LOCAL_GET]) + uleb(self.lid[v] if h == 0 else self.hid[v])

    def put_half(self, v, h):
        self.out += bytes([LOCAL_SET]) + uleb(self.lid[v] if h == 0 else self.hid[v])

    def i64c(self, n):
        self.out += bytes([I64_CONST]) + sleb(n)

    def memarg(self, align, off):
        self.out += uleb(align) + uleb(off)

    def narrow(self, ty):
        """Re-narrow an i64 on the stack to the type's width, as cback.narrow."""
        if ty is None:
            return
        if ty.kind == "bool":
            self.i64c(0xFF)
            self.out.append(I64_AND)
        elif ty.kind == "int" and ty.size < 8:
            if ty.signed:
                self.out.append({1: I64_EXT8_S, 2: I64_EXT16_S, 4: I64_EXT32_S}[ty.size])
            else:
                self.i64c((1 << (ty.size * 8)) - 1)
                self.out.append(I64_AND)

    def sp_restore(self):
        if self.f.slots:
            self.out += bytes([LOCAL_GET]) + uleb(self.sp) + bytes([I32_CONST])
            self.out += sleb(self.frame) + bytes([I32_ADD, GLOBAL_SET, 0])

    def mem_addr(self, push, disp):
        """Push an i32 address for push() + disp. Returns the memarg offset."""
        if 0 <= disp < (1 << 31):
            push()
            return disp
        push()
        self.out += bytes([I32_CONST]) + sleb(s32(disp)) + bytes([I32_ADD])
        return 0

    def push_vreg(self, v):
        return lambda: self.get32(v)

    def push_indexed(self, base, idx, scale, disp):
        def push():
            self.get32(base)
            self.get32(idx)
            if scale != 1:
                self.out += bytes([I32_CONST]) + sleb(s32(scale)) + bytes([I32_MUL])
            self.out.append(I32_ADD)
        return push, disp

    def load(self, d, push, disp, size, signed, isf):
        off = self.mem_addr(push, disp)
        if isf and size == 4:
            self.out += bytes([F32_LOAD])
            self.memarg(2, off)
            self.fpop(d, 32)
        elif isf:
            self.out += bytes([F64_LOAD])
            self.memarg(3, off)
            self.fpop(d, 64)
        elif d in self.w32 and size == 4:
            self.out.append(I32_LOAD)
            self.memarg(2, off)
            self.put32(d)
        else:
            self.out.append(LOAD_I64[(size, bool(signed))])
            self.memarg({1: 0, 2: 1, 4: 2, 8: 3}[size], off)
            self.put(d)

    def store(self, push, disp, val, size, isf):
        off = self.mem_addr(push, disp)
        if isf and size == 4:
            self.fpush(val, 32)
            self.out += bytes([F32_STORE])
            self.memarg(2, off)
        elif isf:
            self.fpush(val, 64)
            self.out += bytes([F64_STORE])
            self.memarg(3, off)
        elif size == 4:                        # the low 32 bits, as i64.store32 wrote them
            self.get32(val)
            self.out.append(I32_STORE)
            self.memarg(2, off)
        else:
            self.get(val)
            self.out.append(STORE_I64[size])
            self.memarg({1: 0, 2: 1, 4: 2, 8: 3}[size], off)

    def call_helper(self, name):
        self.out += bytes([CALL]) + uleb(self.g.helper(name))

    # -- structurer: blocks and successors ---------------------------------
    def split(self):
        blocks = []
        cur = Block()
        for ins in self.f.ins:
            if ins.op == "label":
                if cur.label is not None or cur.body or cur.term is not None:
                    blocks.append(cur)
                    cur = Block()
                cur.label = ins.a
            elif ins.op in TERMINATORS:
                cur.term = ins
                blocks.append(cur)
                cur = Block()
            else:
                cur.body.append(ins)
        if cur.label is not None or cur.body:
            blocks.append(cur)
        self.blocks = blocks
        self.lab = {b.label: i for i, b in enumerate(blocks) if b.label is not None}

    def target(self, label):
        if label not in self.lab:
            raise WasmError("jump to unknown label %s in %s" % (label, self.f.name))
        return self.lab[label]

    def succs(self, i):
        t = self.blocks[i].term
        if t is None:
            return [i + 1] if i + 1 < len(self.blocks) else []
        if t.op == "jmp":
            return [self.target(t.a)]
        if t.op == "br":
            return [self.target(t.b), self.target(t.c)]
        if t.op in ("brc", "fbrc"):
            return [self.target(t.e[0]), self.target(t.e[1])]
        return []

    def analyse(self):
        """Reverse postorder, dominators, loop headers and merge nodes."""
        n = len(self.blocks)
        succ = [self.succs(i) for i in range(n)]
        seen = [False] * n
        seen[0] = True
        post = []
        stack = [(0, iter(succ[0]))]
        while stack:
            node, it = stack[-1]
            for s in it:
                if not seen[s]:
                    seen[s] = True
                    stack.append((s, iter(succ[s])))
                    break
            else:
                post.append(node)
                stack.pop()
        order = list(reversed(post))
        rpo = {b: k for k, b in enumerate(order)}
        preds = {b: [] for b in order}
        for x in order:
            for t in succ[x]:
                preds[t].append(x)
        # Cooper, Harvey and Kennedy: iterate to a fixpoint over RPO
        idom = {0: 0}
        changed = True
        while changed:
            changed = False
            for b in order[1:]:
                new = None
                for p in preds[b]:
                    if p in idom:
                        new = p if new is None else self.intersect(p, new, idom, rpo)
                if idom.get(b) != new:
                    idom[b] = new
                    changed = True
        self.rpo, self.idom, self.order = rpo, idom, order
        self.loop, self.merge = set(), set()
        for x in order:
            for t in succ[x]:
                if rpo[t] <= rpo[x]:
                    if not self.dominates(t, x):
                        raise WasmError("irreducible control flow in %s" % self.f.name)
                    self.loop.add(t)
        for t in order:
            if sum(1 for p in preds[t] if rpo[p] < rpo[t]) >= 2:
                self.merge.add(t)
        self.kids = {b: [] for b in order}
        for b in order[1:]:
            self.kids[idom[b]].append(b)

    @staticmethod
    def intersect(a, b, idom, rpo):
        while a != b:
            while rpo[a] > rpo[b]:
                a = idom[a]
            while rpo[b] > rpo[a]:
                b = idom[b]
        return a

    def dominates(self, a, b):
        while True:
            if b == a:
                return True
            if b == 0:
                return False
            b = self.idom[b]

    # -- structurer: the tree walk (Ramsey, Beyond Relooper) --------------
    def do_tree(self, x, ctx):
        kids = sorted((c for c in self.kids[x] if c in self.merge),
                      key=lambda c: -self.rpo[c])
        if x in self.loop:
            self.out += bytes([LOOP, EMPTY])
            self.node_within(x, kids, [("L", x)] + ctx)
            self.out.append(END)
        else:
            self.node_within(x, kids, ctx)

    def node_within(self, x, ys, ctx):
        if not ys:
            self.block_body(x)
            self.terminator(x, ctx)
            return
        y = ys[0]
        self.out += bytes([BLOCK, EMPTY])
        self.node_within(x, ys[1:], [("B", y)] + ctx)
        self.out.append(END)
        self.do_tree(y, ctx)

    def branch(self, x, t, ctx):
        if self.rpo[t] <= self.rpo[x]:
            self.br_to(("L", t), ctx)
        elif t in self.merge:
            self.br_to(("B", t), ctx)
        else:
            self.do_tree(t, ctx)

    def br_to(self, label, ctx):
        if label not in ctx:
            raise WasmError("irreducible control flow in %s" % self.f.name)
        self.out += bytes([BR]) + uleb(ctx.index(label))

    def terminator(self, x, ctx):
        blocks = self.blocks
        t = blocks[x].term
        if t is None:
            if x + 1 < len(blocks):
                self.branch(x, x + 1, ctx)
            else:
                self.out.append(UNREACHABLE)
            return
        if t.op == "jmp":
            self.branch(x, self.target(t.a), ctx)
        elif t.op in ("br", "brc", "fbrc"):
            self.cond(t)
            if t.op == "br":
                lt, lf = self.target(t.b), self.target(t.c)
            else:
                lt, lf = self.target(t.e[0]), self.target(t.e[1])
            self.out += bytes([IF, EMPTY])
            inner = [("I", None)] + ctx
            self.branch(x, lt, inner)
            self.out.append(ELSE)
            self.branch(x, lf, inner)
            self.out.append(END)
        elif t.op == "ret":
            if t.a is None:
                for kind in self.results:
                    self.out += zero_of(kind)
            else:
                self.get(t.a)
            self.sp_restore()
            self.out.append(RETURN)
        else:
            self.out.append(UNREACHABLE)

    def exact32(self, v, signed):
        """Whether v's low 32 bits are its value in the form a compare with this
        signedness reads: sign-extended for signed, zero-extended for unsigned."""
        form = "s" if signed else "z"
        if v in self.remat:
            return fits(self.remat[v], form)
        return self.w32.get(v) == form

    def put_bool(self, v):
        """Pop a compare's i32 0 or 1 into v: an i32 local, or an i64 as is."""
        if v is None:
            self.out.append(DROP)
        elif v in self.w32:
            self.put32(v)
        else:
            self.out.append(I64_EXTEND_I32_U)
            self.put(v)

    def cond(self, t):
        """Push the i32 truth value of a branch's condition."""
        if t.op == "br":
            if t.a in self.w32:
                self.get32(t.a)
                self.out += bytes([I32_CONST, 0, I32_NE])
            else:
                self.get(t.a)
                self.i64c(0)
                self.out.append(I64_NE)
        elif t.op == "brc":
            o = t.a
            signed, imm = t.d
            if self.exact32(t.b, signed) and (
                    fits(imm, "s" if signed else "z") if t.c is None
                    else self.exact32(t.c, signed)):
                self.get32(t.b)
                if t.c is None:
                    self.out += bytes([I32_CONST]) + sleb(s32(imm))
                else:
                    self.get32(t.c)
                self.out.append(I32_CMP[o][0 if signed else 1])
                return
            self.get(t.b)
            if t.c is None:
                self.i64c(imm)
            else:
                self.get(t.c)
            self.out.append(I64_CMP[o][0 if signed else 1])
        else:
            bits = 32 if t.b in self.f32 else 64
            self.fpush(t.b, bits)
            self.fpush(t.c, bits)
            self.out.append((F32_CMP if bits == 32 else F64_CMP)[t.a])

    def block_body(self, x):
        for ins in self.blocks[x].body:
            self.ins(ins)

    # -- lowering of one instruction ----------------------------------------
    def ins(self, i):
        op = i.op
        if op == "const":
            if i.a in self.a32 or i.a in self.w32:
                self.out += bytes([I32_CONST]) + sleb(s32(i.b))
                self.put32(i.a)
            elif i.a not in self.remat:
                self.i64c(to_signed(i.b))
                self.put(i.a)
        elif op == "fconst":
            x = float(i.b)
            if i.c == 32:
                x = round_f32(x)
            if i.a in self.f32:
                self.out += bytes([F32_CONST]) + struct.pack("<f", x)
            else:
                self.out += bytes([F64_CONST]) + f64_bytes(x)
            self.put(i.a)
        elif op == "mov":
            if i.a in self.a32 or i.a in self.w32:
                self.get32(i.b)
                self.put32(i.a)
            else:
                self.get(i.b)
                self.put(i.a)
        elif op == "lea":
            self.out += bytes([LOCAL_GET]) + uleb(self.sp) + bytes([I32_CONST])
            self.out += sleb(self.slot_off[i.b.idx]) + bytes([I32_ADD])
            if i.a in self.a32:
                self.put32(i.a)
            else:
                self.out.append(I64_EXTEND_I32_U)
                self.put(i.a)
        elif op == "leaf":
            self.i64c(self.g.table_index(i.b))
            self.put(i.a)
        elif op in ("leag", "leas"):
            self.i64c(self.g.address(i.b))
            self.put(i.a)
        elif addr_arith(i, self.a32):
            self.get32(i.c)
            if op == "bin":
                self.get32(i.d)
            else:
                self.out += bytes([I32_CONST]) + sleb(s32(i.d))
            self.out.append({"+": I32_ADD, "-": I32_SUB, "*": I32_MUL}[i.b])
            self.put32(i.a)
        elif op in ("bin", "bini") and i.a in self.w32:
            self.get32(i.c)
            if op == "bin":
                self.get32(i.d)
            else:
                self.out += bytes([I32_CONST]) + sleb(s32(i.d))
            self.out.append(W32_OPS[i.b])
            self.put32(i.a)
        elif op == "un" and i.a in self.w32:
            if i.b == "-":
                self.out += bytes([I32_CONST, 0])
                self.get32(i.c)
                self.out.append(I32_SUB)
            else:
                self.get32(i.c)
                self.out += bytes([I32_CONST]) + sleb(-1) + bytes([I32_XOR])
            self.put32(i.a)
        elif op == "bin":
            self.get(i.c)
            self.get(i.d)
            self.binop(i.b, i.e)
            self.put(i.a)
        elif op == "bini":
            self.get(i.c)
            self.i64c(i.d)
            self.binop(i.b, i.e)
            self.put(i.a)
        elif op == "un":
            if i.b == "-":
                self.i64c(0)
                self.get(i.c)
                self.out.append(I64_SUB)
            else:
                self.get(i.c)
                self.i64c(-1)
                self.out.append(I64_XOR)
            self.narrow(i.d)
            self.put(i.a)
        elif op in ("cmp", "cmpi"):
            form = "s" if i.e else "z"
            if self.exact32(i.c, i.e) and (fits(i.d, form) if op == "cmpi"
                                           else self.exact32(i.d, i.e)):
                self.get32(i.c)
                if op == "cmp":
                    self.get32(i.d)
                else:
                    self.out += bytes([I32_CONST]) + sleb(s32(i.d))
                self.out.append(I32_CMP[i.b][0 if i.e else 1])
            else:
                self.get(i.c)
                if op == "cmp":
                    self.get(i.d)
                else:
                    self.i64c(i.d)
                self.out.append(I64_CMP[i.b][0 if i.e else 1])
            self.put_bool(i.a)
        elif op == "fcmp":
            bits = 32 if i.c in self.f32 else 64
            self.fpush(i.c, bits)
            self.fpush(i.d, bits)
            self.out.append((F32_CMP if bits == 32 else F64_CMP)[i.b])
            self.put_bool(i.a)
        elif op == "fbin":
            self.fbin(i)
        elif op == "fun":
            bits = 32 if i.c in self.f32 else 64
            self.fpush(i.c, bits)
            self.out.append(F32_NEG if bits == 32 else F64_NEG)
            self.fpop(i.a, bits)
        elif op == "load":
            self.load(i.a, self.push_vreg(i.b), 0, i.c, i.d, i.e)
        elif op == "loadd":
            self.load(i.a, self.push_vreg(i.b), i.c, i.d[0], i.d[1], i.d[2])
        elif op == "loadx":
            push, disp = self.push_indexed(i.b, *i.c)
            self.load(i.a, push, disp, i.d[0], i.d[1], i.d[2])
        elif op == "store":
            self.store(self.push_vreg(i.a), 0, i.b, i.c, i.d)
        elif op == "stored":
            self.store(self.push_vreg(i.a), i.b, i.c, i.d[0], i.d[1])
        elif op == "storex":
            push, disp = self.push_indexed(i.a, *i.b)
            self.store(push, disp, i.c, i.d[0], i.d[1])
        elif op == "memcpy":
            if i.c:
                self.get32(i.a)
                self.get32(i.b)
                self.out += bytes([I32_CONST]) + sleb(size32(i.c))
                self.out += bytes([PREFIX_FC]) + uleb(FC_MEMORY_COPY) + b"\0\0"
        elif op == "memzero":
            if i.b:
                self.get32(i.a)
                self.out += bytes([I32_CONST, 0, I32_CONST]) + sleb(size32(i.b))
                self.out += bytes([PREFIX_FC]) + uleb(FC_MEMORY_FILL) + b"\0"
        elif op == "call":
            self.call(i)
        elif op == "calli":
            self.calli(i)
        elif op == "syscall":
            self.syscall(i)
        elif op == "cvt":
            self.cvt(i)
        elif op == "intr":
            self.intr(i)
        elif op == "label":
            pass
        elif op == "rawbytes":
            raise WasmError("raw machine bytes cannot run on the wasm target")
        else:
            raise WasmError("wasm backend: unhandled IR op %r" % op)

    def binop(self, o, ty):
        """Both operands are on the stack; leave the narrowed result."""
        signed = ty is not None and ty.kind == "int" and ty.signed
        simple = {"+": I64_ADD, "-": I64_SUB, "*": I64_MUL, "&": I64_AND,
                  "|": I64_OR, "^": I64_XOR, "<<": I64_SHL}
        if o in simple:
            self.out.append(simple[o])
        elif o == "/":
            self.out.append(I64_DIV_S if signed else I64_DIV_U)
        elif o == "%":
            if signed:
                self.call_helper("srem")
            else:
                self.out.append(I64_REM_U)
        elif o == ">>":
            self.out.append(I64_SHR_S if signed else I64_SHR_U)
        else:
            raise WasmError("wasm backend: unknown integer operator %r" % o)
        self.narrow(ty)

    def fbin(self, i):
        o, bits = i.b, i.e
        if bits == 32:
            ops = {"+": F32_ADD, "-": F32_SUB, "*": F32_MUL, "/": F32_DIV}
        else:
            ops = {"+": F64_ADD, "-": F64_SUB, "*": F64_MUL, "/": F64_DIV}
        self.fpush(i.c, bits)
        self.fpush(i.d, bits)
        self.out.append(ops[o])
        self.fpop(i.a, bits)

    def call(self, i):
        if i.b in self.g.externs_used:
            self.extern_call(i)
            return
        index, callee = self.g.function(i.b)
        for v in i.c:
            self.get(v)
        self.out += bytes([CALL]) + uleb(index)
        if i.a is None and is_wide(callee.ret):
            self.out += bytes([DROP, DROP])
        else:
            self.put(i.a)

    def extern_call(self, i):
        lib, ps, rt, variadic, csym = self.g.prog.externs[i.b]
        if variadic:
            raise WasmError("variadic C functions are not available on the wasm target")
        for k, v in enumerate(i.c):
            self.get(v)
            if k < len(ps):
                t = ps[k]
                if t.kind == "float" and t.bits == 32:
                    self.out.append(F32_DEMOTE_F64)
                elif ext_type(t) == I32:
                    self.out.append(I32_WRAP_I64)
        self.out += bytes([CALL]) + uleb(self.g.extern_index(i.b))
        if rt.kind == "void":
            if i.a is not None:
                self.i64c(0)
                self.put(i.a)
            return
        t = ext_type(rt)
        if t == F32:
            self.out.append(F64_PROMOTE_F32)
        elif t == I32:
            self.out.append(I64_EXTEND_I32_S if rt.kind == "int" and rt.signed
                            else I64_EXTEND_I32_U)
            self.narrow(rt)
        if i.a is None:
            self.out.append(DROP)
        else:
            self.put(i.a)

    def calli(self, i):
        for v in i.c:
            if vkind(self.f, v) == V128:
                raise WasmError("vector arguments to a function pointer are not available")
        params = tuple(F64 if flag else I64 for flag in i.d)
        results = (F64 if i.e else I64,)
        for v in i.c:
            self.get(v)
        self.get(i.b)
        self.out.append(I32_WRAP_I64)
        self.out += bytes([CALL_INDIRECT]) + uleb(self.g.type_index(params, results)) + b"\0"
        self.put(i.a)

    def syscall(self, i):
        num, a = i.b, i.c + [None] * (6 - len(i.c))

        def arg(k):
            if a[k] is None:
                self.i64c(0)
            else:
                self.get(a[k])

        if num in (60, 231):
            arg(0)
            self.out.append(I32_WRAP_I64)
            self.out += bytes([CALL]) + uleb(self.g.vibe("exit")) + bytes([UNREACHABLE])
            return
        if num == 1:
            for k in range(3):
                arg(k)
                self.out.append(I32_WRAP_I64)
            self.out += bytes([CALL]) + uleb(self.g.vibe("write")) + bytes([I64_EXTEND_I32_S])
        elif num == 9:
            arg(1)
            self.call_helper("mmap")
        elif num == 10:
            self.i64c(0)
        elif num == 11:
            arg(0)
            arg(1)
            self.call_helper("munmap")
        elif num == 228:
            arg(1)
            self.call_helper("clock")
        else:
            self.out += bytes([I32_CONST]) + sleb(num)
            for k in range(6):
                arg(k)
            self.out += bytes([CALL]) + uleb(self.g.vibe("sys"))
        self.put(i.a)

    def cvt(self, i):
        ft, tt = i.c, i.d
        if ft.kind == "float" and tt.kind == "float":
            # rounds to the target width, as demote and promote did
            self.fpush(i.b, tt.bits)
            self.fpop(i.a, tt.bits)
            return
        self.get(i.b)
        unsigned64 = ft.kind == "int" and not ft.signed and ft.size == 8
        if ft.kind == "float":
            self.fconv(32 if i.b in self.f32 else 64, 64)
            if tt.kind == "int" and not tt.signed and tt.size == 8:
                self.call_helper("f2u")
            else:
                self.call_helper("f2i")
                self.narrow(tt)
        elif tt.kind == "float":
            if tt.bits == 32:
                self.out.append(F32_CONVERT_I64_U if unsigned64 else F32_CONVERT_I64_S)
                self.fpop(i.a, 32)
                return
            self.out.append(F64_CONVERT_I64_U if unsigned64 else F64_CONVERT_I64_S)
            self.fpop(i.a, 64)
            return
        else:
            self.narrow(tt)
        self.put(i.a)

    def intr(self, i):
        name, d = i.b, i.a
        x = i.c
        if name in ("vload", "vstore", "vsplat", "vconst", "vzero", "vbin", "vsum",
                    "vget", "vsqrt", "vmin", "vmax"):
            return self.vector_op(i)
        if name == "sqrt":
            bits = 32 if i.e == 32 else 64
            self.fpush(x[0], bits)
            self.out.append(F32_SQRT if bits == 32 else F64_SQRT)
            self.fpop(d, bits)
            return
        elif name == "bits":
            self.get(x[0])
            self.out.append(I64_REINTERPRET_F64)
        elif name == "fbits":
            self.get(x[0])
            self.out.append(F64_REINTERPRET_I64)
        elif name in ("popcnt", "clz", "ctz"):
            self.get(x[0])
            self.out.append({"popcnt": I64_POPCNT, "clz": I64_CLZ, "ctz": I64_CTZ}[name])
        elif name == "bswap":
            self.get(x[0])
            self.call_helper("bswap")
        elif name == "rdtsc":
            self.out += bytes([CALL]) + uleb(self.g.vibe("now")) + bytes([F64_CONST])
            self.out += f64_bytes(1e6) + bytes([F64_MUL, PREFIX_FC])
            self.out += uleb(FC_I64_TRUNC_SAT_F64_S)
        elif name == "pause":
            return
        elif name == "cas":
            # old == expected ? (store new, 1) : 0
            self.get(x[0])
            self.out += bytes([I32_WRAP_I64, LOCAL_TEE]) + uleb(self.t32)
            self.out += bytes([I64_LOAD, 3, 0])
            self.get(x[1])
            self.out.append(I64_EQ)
            self.out += bytes([IF, I64, LOCAL_GET]) + uleb(self.t32)
            self.get(x[2])
            self.out += bytes([I64_STORE, 3, 0, I64_CONST, 1, ELSE, I64_CONST, 0, END])
        elif name == "xadd":
            self.get(x[0])
            self.out += bytes([I32_WRAP_I64, LOCAL_TEE]) + uleb(self.t32)
            self.out += bytes([I64_LOAD, 3, 0, LOCAL_SET]) + uleb(self.t64)
            self.out += bytes([LOCAL_GET]) + uleb(self.t32)
            self.out += bytes([LOCAL_GET]) + uleb(self.t64)
            self.get(x[1])
            self.out += bytes([I64_ADD, I64_STORE, 3, 0])
            self.out += bytes([LOCAL_GET]) + uleb(self.t64)
        elif name == "load":
            self.get32(x[0])
            self.out += bytes([I64_LOAD, 3, 0])
        elif name == "store":
            self.get32(x[0])
            self.get(x[1])
            self.out += bytes([I64_STORE, 3, 0])
            return
        elif name == "clone":
            raise WasmError("threads are not available on the wasm target yet")
        else:
            raise WasmError("wasm backend: unknown intrinsic %r" % name)
        self.put(d)

    def vector_op(self, i):
        t, name, x = i.e, i.b, i.c
        if t.size == 32:
            return self.wide_op(i)
        tag = "f%d" % t.elem.bits if t.elem.kind == "float" else "i32"
        if name == "vload":
            off = self.mem_addr(self.push_vreg(x[0]), 0)
            self.out += bytes([PREFIX_FD]) + uleb(SIMD_V128_LOAD) + uleb(0) + uleb(off)
            self.put(i.a)
        elif name == "vstore":
            off = self.mem_addr(self.push_vreg(x[0]), 0)
            self.get(x[1])
            self.out += bytes([PREFIX_FD]) + uleb(SIMD_V128_STORE) + uleb(0) + uleb(off)
        elif name == "vsplat":
            self.splat_source(x[0], tag)
            self.simd(SIMD_SPLAT[tag])
            self.put(i.a)
        elif name == "vconst":
            # a constant splat: one v128.const holding the 16 bytes in rodata
            self.out += bytes([PREFIX_FD]) + uleb(SIMD_V128_CONST) + self.const16(i.d)
            self.put(i.a)
        elif name == "vzero":
            self.out += zero_of(V128)
            self.put(i.a)
        elif name == "vbin":
            self.get(x[0])
            self.get(x[1])
            self.simd(simd_binop(i.d, tag, t))
            self.put(i.a)
        elif name == "vsum":
            self.vsum(self.lid[x[0]], tag, 0, t.n)
            if tag == "f32":
                self.out.append(F64_PROMOTE_F32)
            elif tag == "i32":
                self.out.append(I64_EXTEND_I32_S)
            self.put(i.a)
        elif name == "vget":
            self.get(x[0])
            self.simd(SIMD_EXTRACT[tag], i.d)
            if tag == "f32":
                self.out.append(F64_PROMOTE_F32)
            elif tag == "i32":
                self.out.append(I64_EXTEND_I32_S)
            self.put(i.a)
        elif name == "vsqrt":
            if tag not in SIMD_SQRT:
                raise WasmError("vector square root needs a float vector, got %s" % t)
            self.get(x[0])
            self.simd(SIMD_SQRT[tag])
            self.put(i.a)
        else:
            # min: x < y ? x : y per lane, max: x > y ? x : y (NaN picks y)
            cmp = SIMD_LT[tag] if name == "vmin" else SIMD_GT[tag]
            self.get(x[0])
            self.get(x[1])
            self.get(x[0])
            self.get(x[1])
            self.simd(cmp)
            self.simd(SIMD_BITSELECT)
            self.put(i.a)

    def vsum(self, src, tag, lo, hi):
        """Sum lanes lo..hi of the v128 local src, in the same pairwise order as
        cback: halves, recursively."""
        if hi - lo == 1:
            self.out += bytes([LOCAL_GET]) + uleb(src)
            self.simd(SIMD_EXTRACT[tag], lo)
            return
        mid = (lo + hi) // 2
        self.vsum(src, tag, lo, mid)
        self.vsum(src, tag, mid, hi)
        self.out.append(SCALAR_ADD[tag])

    def wide_op(self, i):
        """A 256-bit vector op as two v128 ops, one per half. Lane k is in the low
        half for k < n/2, else in the high half at lane k - n/2."""
        t, name, x = i.e, i.b, i.c
        half = t.n // 2
        tag = "f%d" % t.elem.bits if t.elem.kind == "float" else "i32"
        halves = (0, 1)
        if name == "vload":
            for h in halves:
                off = self.mem_addr(self.push_vreg(x[0]), 16 * h)
                self.out += bytes([PREFIX_FD]) + uleb(SIMD_V128_LOAD) + uleb(0) + uleb(off)
                self.put_half(i.a, h)
        elif name == "vstore":
            for h in halves:
                off = self.mem_addr(self.push_vreg(x[0]), 16 * h)
                self.get_half(x[1], h)
                self.out += bytes([PREFIX_FD]) + uleb(SIMD_V128_STORE) + uleb(0) + uleb(off)
        elif name == "vsplat":
            self.splat_source(x[0], tag)
            self.simd(SIMD_SPLAT[tag])
            self.out += bytes([LOCAL_TEE]) + uleb(self.lid[i.a])
            self.put_half(i.a, 1)
        elif name == "vzero":
            for h in halves:
                self.out += zero_of(V128)
                self.put_half(i.a, h)
        elif name == "vbin":
            op = simd_binop(i.d, tag, t)
            for h in halves:
                self.get_half(x[0], h)
                self.get_half(x[1], h)
                self.simd(op)
                self.put_half(i.a, h)
        elif name == "vsum":
            self.vsum(self.lid[x[0]], tag, 0, half)
            self.vsum(self.hid[x[0]], tag, 0, half)
            self.out.append(SCALAR_ADD[tag])
            if tag == "f32":
                self.out.append(F64_PROMOTE_F32)
            elif tag == "i32":
                self.out.append(I64_EXTEND_I32_S)
            self.put(i.a)
        elif name == "vget":
            h, lane = divmod(i.d, half)
            self.get_half(x[0], h)
            self.simd(SIMD_EXTRACT[tag], lane)
            if tag == "f32":
                self.out.append(F64_PROMOTE_F32)
            elif tag == "i32":
                self.out.append(I64_EXTEND_I32_S)
            self.put(i.a)
        elif name == "vsqrt":
            if tag not in SIMD_SQRT:
                raise WasmError("vector square root needs a float vector, got %s" % t)
            for h in halves:
                self.get_half(x[0], h)
                self.simd(SIMD_SQRT[tag])
                self.put_half(i.a, h)
        else:
            cmp = SIMD_LT[tag] if name == "vmin" else SIMD_GT[tag]
            for h in halves:
                self.get_half(x[0], h)
                self.get_half(x[1], h)
                self.get_half(x[0], h)
                self.get_half(x[1], h)
                self.simd(cmp)
                self.simd(SIMD_BITSELECT)
                self.put_half(i.a, h)

    def const16(self, label):
        """The 16 bytes of the rodata constant label, for v128.const."""
        blob = dict(self.g.prog.rodata)[label]
        assert len(blob) == 16, label
        return blob

    def splat_source(self, v, tag):
        """Push the scalar a splat fills every lane with, at the lane's width."""
        if tag == "i32":
            self.get32(v)
        else:
            self.fpush(v, 32 if tag == "f32" else 64)

    def simd(self, sub, lane=None):
        self.out += bytes([PREFIX_FD]) + uleb(sub)
        if lane is not None:
            self.out.append(lane)


def simd_binop(op, tag, t):
    """The SIMD opcode of a vector operator on one v128 of lane type tag."""
    if op in SIMD_BITOPS and tag == "i32":
        return SIMD_BITOPS[op]
    table = {"+": SIMD_ADD, "-": SIMD_SUB, "*": SIMD_MUL, "/": SIMD_DIV}
    if op not in table or tag not in table[op]:
        raise WasmError("vector operator %s is not available for %s" % (op, t))
    return table[op][tag]


WRITES = {"const", "fconst", "mov", "lea", "leaf", "leag", "leas", "bin", "bini", "un",
          "cmp", "cmpi", "fcmp", "fbin", "fun", "load", "loadd", "loadx", "cvt", "call",
          "calli", "syscall", "intr"}


def ins_writes(i):
    """The vreg an IR instruction writes, if any."""
    if i.op in WRITES and i.a is not None:
        return [i.a]
    return []


def ins_reads(i):
    """The vregs an IR instruction (or block terminator) reads, as ins() reads them."""
    op = i.op
    if op == "mov" or op == "load" or op == "loadd" or op == "cvt":
        vs = [i.b]
    elif op in ("bin", "fbin", "fcmp", "cmp"):
        vs = [i.c, i.d]
    elif op in ("bini", "un", "fun", "cmpi"):
        vs = [i.c]
    elif op == "loadx":
        vs = [i.b, i.c[0]]
    elif op == "store" or op == "memcpy":
        vs = [i.a, i.b]
    elif op == "stored":
        vs = [i.a, i.c]
    elif op == "storex":
        vs = [i.a, i.b[0], i.c]
    elif op == "memzero":
        vs = [i.a]
    elif op in ("call", "syscall", "intr"):
        vs = list(i.c)
    elif op == "calli":
        vs = list(i.c) + [i.b]
    elif op == "br":
        vs = [i.a]
    elif op == "brc":
        vs = [i.b] + ([i.c] if i.c is not None else [])
    elif op == "fbrc":
        vs = [i.b, i.c]
    elif op == "ret":
        vs = [i.a] if i.a is not None else []
    else:
        vs = []
    return [v for v in vs if v is not None]


def used_vregs(f):
    """Every vreg a parameter or an instruction names."""
    used = {pv for _, _, pv in f.params}
    for i in f.ins:
        used.update(v for v in ins_writes(i) + ins_reads(i) if v is not None)
    return used


def to_signed(v):
    v &= U64
    return v - (1 << 64) if v >> 63 else v


def s32(v):
    """The low 32 bits of v as a signed i32 constant."""
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v >> 31 else v


def addr_arith(i, A):
    """True when i is an add, subtract or multiply that writes an i32 local in A.
    Its type must not narrow below 32 bits, or the low 32 bits would change."""
    ty = i.e
    return (i.op in ("bin", "bini") and i.a in A and i.b in ("+", "-", "*")
            and (ty is None or ty.kind == "ptr" or (ty.kind == "int" and ty.size >= 4)))


def size32(n):
    if n >= 1 << 31:
        raise WasmError("a copy or clear of %d bytes is too big for wasm32" % n)
    return n


# ---- the module --------------------------------------------------------------

class WasmGen:
    def __init__(self, prog):
        self.prog = prog
        self.types = []
        self.type_ids = {}
        self.helpers = []
        self.ext = []
        self.imports = []

    def type_index(self, params, results):
        key = (tuple(params), tuple(results))
        if key not in self.type_ids:
            self.type_ids[key] = len(self.types)
            self.types.append(key)
        return self.type_ids[key]

    def function(self, name):
        if name not in self.index:
            raise WasmError("call to unknown function %s" % name)
        return self.index[name], self.funcs[name]

    def extern_index(self, name):
        return len(self.vibe_list) + self.ext.index(name)

    def vibe(self, name):
        """The index of a host import; records that the module uses it."""
        self.vibe_seen.add(name)
        return self.vibe_list.index(name)

    def helper(self, name):
        if name not in self.helpers:
            self.helpers.append(name)
        return self.helper_base + self.helpers.index(name)

    def table_index(self, name):
        if name not in self.table:
            self.table.append(name)
        return self.table.index(name) + 1

    def address(self, label):
        if label not in self.addr:
            raise WasmError("no data item %s" % label)
        return self.addr[label]

    def layout(self):
        """Data from DATA_BASE: rodata, initialised globals, the argv block, then
        zeroed globals (no bytes in the file). The shadow stack follows."""
        buf = bytearray()
        self.addr = {}

        def place(label, align, blob):
            buf.extend(b"\0" * (-len(buf) % align))
            self.addr[label] = DATA_BASE + len(buf)
            buf.extend(blob)

        for label, blob in self.prog.rodata:
            place(label, 8, blob)
        zeroed = []
        for label, (size, align, init) in self.prog.globals.items():
            if init is None:
                zeroed.append((label, size, max(align, 1)))
                continue
            place(label, max(align, 1), bytes(init) + bytes(size - len(init)))
        # kernel-style start block for __sp: argc=1, argv[0], NULL, empty envp
        argv_addr = DATA_BASE + len(buf) + (-len(buf) % 8)
        place("$argv", 8, struct.pack("<qqqq", 1, argv_addr + 32, 0, 0) + b"vibe\0")
        end = len(buf)
        for label, size, align in zeroed:
            end += -end % align
            self.addr[label] = DATA_BASE + end
            end += size
        self.data = bytes(buf).rstrip(b"\0")
        self.argv_addr = argv_addr
        self.stack_limit = (DATA_BASE + end + 15) & ~15
        self.stack_top = self.stack_limit + STACK_SIZE
        self.pages = max(2, -(-self.stack_top // PAGE))

    def run(self):
        prog = self.prog
        self.layout()
        called = {i.b for f in prog.funcs for i in f.ins if i.op == "call"}
        self.externs_used = {n for n in prog.externs if n in called}
        self.ext = [n for n in prog.externs if n in self.externs_used]
        every = [n for n, _, _ in VIBE_IMPORTS]
        code = self.generate(every)
        if self.vibe_seen != set(every):
            # a second pass with only the host imports the code calls
            code = self.generate([n for n in every if n in self.vibe_seen])
        return code

    def generate(self, names):
        """The module with the host imports in names, in VIBE_IMPORTS order."""
        prog = self.prog
        self.types, self.type_ids, self.helpers = [], {}, []
        self.vibe_list = names
        self.vibe_seen = set()
        self.imports = [("vibe", n, self.type_index(p, r), n)
                        for n, p, r in VIBE_IMPORTS if n in names]
        for n in self.ext:
            lib, ps, rt, variadic, csym = prog.externs[n]
            pt = tuple(ext_type(p) for p in ps)
            rtt = () if rt.kind == "void" else (ext_type(rt),)
            self.imports.append((lib, csym, self.type_index(pt, rtt), csym))
        base = len(self.imports)
        self.funcs = {f.name: f for f in prog.funcs}
        self.index = {f.name: base + k for k, f in enumerate(prog.funcs)}
        if "@!" not in self.index:
            raise WasmError("no entry point @!")
        self.start_index = base + len(prog.funcs)
        self.helper_base = self.start_index + 1
        self.table = []
        for f in prog.funcs:
            for i in f.ins:
                if i.op == "leaf":
                    self.table_index(i.b)
        codes = []
        for f in prog.funcs:
            fg = FuncGen(self, f)
            codes.append((self.type_index(tuple(fg.param_kinds), tuple(fg.results)),
                          fg.lower()))
        codes.append((self.type_index((), (I32,)), self.start_body()))
        k = 0
        while k < len(self.helpers):
            name = self.helpers[k]
            params, results = HELPERS[name]
            groups, body = helper_body(name, self.helper, self.vibe, self.pages * PAGE)
            decl = vec([uleb(n) + bytes([t]) for n, t in groups])
            codes.append((self.type_index(params, results), decl + body + bytes([END])))
            k += 1
        return self.assemble(codes)

    def start_body(self):
        b = bytearray()
        if "$g___sp" in self.addr:
            b += bytes([I32_CONST]) + sleb(self.addr["$g___sp"])
            b += bytes([I64_CONST]) + sleb(self.argv_addr) + bytes([I64_STORE, 3, 0])
        b += bytes([CALL]) + uleb(self.index["@!"])
        b += bytes([I32_WRAP_I64, END])
        return vec([]) + bytes(b)

    def assemble(self, codes):
        out = bytearray(b"\0asm\x01\0\0\0")
        out += section(1, vec([b"\x60" + vec([bytes([t]) for t in p])
                               + vec([bytes([t]) for t in r]) for p, r in self.types]))
        out += section(2, vec([name_bytes(m) + name_bytes(fld) + b"\x00" + uleb(tid)
                               for m, fld, tid, _ in self.imports]))
        out += section(3, vec([uleb(tid) for tid, _ in codes]))
        out += section(4, vec([bytes([FUNCREF, 0]) + uleb(len(self.table) + 1)]))
        out += section(5, vec([b"\x00" + uleb(self.pages)]))
        globs = [bytes([I32, 1, I32_CONST]) + sleb(self.stack_top) + bytes([END])]
        if "mmap" in self.helpers or "munmap" in self.helpers:
            # FREE, the first free range of the memory helpers: none yet
            globs.append(bytes([I64, 1, I64_CONST, 0, END]))
        out += section(6, vec(globs))
        out += section(7, vec([name_bytes("memory") + b"\x02\x00",
                               name_bytes("_start") + b"\x00" + uleb(self.start_index),
                               name_bytes("__indirect_function_table") + b"\x01\x00"]))
        if self.table:
            seg = b"\x00" + bytes([I32_CONST]) + sleb(1) + bytes([END])
            seg += vec([uleb(self.index[n]) for n in self.table])
            out += section(9, vec([seg]))
        out += section(10, vec([uleb(len(c)) + c for _, c in codes]))
        if self.data:
            seg = b"\x00" + bytes([I32_CONST]) + sleb(DATA_BASE) + bytes([END])
            out += section(11, vec([seg + uleb(len(self.data)) + self.data]))
        names = [(k, n) for k, (_, n, _, _) in enumerate(self.imports)]
        names += [(len(self.imports) + k, f.name) for k, f in enumerate(self.prog.funcs)]
        names += [(self.start_index, "_start")]
        names += [(self.helper_base + k, "$" + n) for k, n in enumerate(self.helpers)]
        body = vec([uleb(i) + name_bytes(n) for i, n in names])
        out += section(0, name_bytes("name") + bytes([1]) + uleb(len(body)) + body)
        return bytes(out)



def compile_program_wasm(prog, opt=True):
    """The wasm module for prog, as bytes. Same passes as codegen.CodeGen.run."""
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(limit, 20000))
    try:
        prune(prog)
        if opt:
            optimise(prog)
        return WasmGen(prog).run()
    finally:
        sys.setrecursionlimit(limit)
