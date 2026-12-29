"""A strict structural check of a WebAssembly binary, in pure Python.

  from wasm_check import check_module
  check_module(data)        # raises WasmFormatError at the first malformed field

It walks every section and every byte of it: LEB128 lengths and counts (no more
than the 5 or 10 bytes a 32- or 64-bit value may take), the size of each section
and each function body, every name (valid UTF-8 and inside its section), indices
into the type, function, table, memory and global spaces, and the immediates of
each instruction the backend can emit, so that a body must end exactly at its
size. The custom "name" section is checked too: each subsection's size, its
count, and each index and name in it. This does not type-check the code; the
suite still runs WebAssembly.validate for that.
"""


class WasmFormatError(Exception):
    pass


VALTYPES = {0x7F, 0x7E, 0x7D, 0x7C, 0x7B, 0x70, 0x6F}   # i32 i64 f32 f64 v128 funcref externref
SECTION_IDS = range(0, 13)
SECTION_ORDER = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7, 8: 8, 9: 9, 12: 9.5, 10: 10, 11: 11}
EXTERN_KINDS = range(0, 4)                               # func table memory global


class Reader:
    def __init__(self, data, pos=0, end=None, what="module"):
        self.d = data
        self.p = pos
        self.end = len(data) if end is None else end
        self.what = what

    def fail(self, msg):
        raise WasmFormatError("%s at byte %d: %s" % (self.what, self.p, msg))

    def byte(self):
        if self.p >= self.end:
            self.fail("unexpected end")
        b = self.d[self.p]
        self.p += 1
        return b

    def uleb(self, bits=32):
        """An unsigned LEB128 of at most ceil(bits / 7) bytes, value below 2**bits."""
        limit = -(-bits // 7)
        result, shift, n = 0, 0, 0
        while True:
            b = self.byte()
            n += 1
            if n > limit:
                self.fail("LEB128 longer than %d bytes" % limit)
            result |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                break
        if result >= 1 << bits:
            self.fail("LEB128 value %d does not fit in %d bits" % (result, bits))
        return result

    def sleb(self, bits):
        """A signed LEB128 of at most ceil(bits / 7) bytes, in the range of a bits-bit int."""
        limit = -(-bits // 7)
        result, shift, n = 0, 0, 0
        while True:
            b = self.byte()
            n += 1
            if n > limit:
                self.fail("signed LEB128 longer than %d bytes" % limit)
            result |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                break
        if b & 0x40:
            result -= 1 << shift
        if not -(1 << (bits - 1)) <= result < (1 << (bits - 1)):
            self.fail("signed LEB128 value %d does not fit in %d bits" % (result, bits))
        return result

    def take(self, n):
        if n < 0 or self.p + n > self.end:
            self.fail("%d bytes run past the end" % n)
        out = self.d[self.p:self.p + n]
        self.p += n
        return out

    def name(self):
        n = self.uleb()
        raw = self.take(n)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            self.fail("name is not valid UTF-8")

    def vec_count(self):
        return self.uleb()

    def valtype(self):
        t = self.byte()
        if t not in VALTYPES:
            self.fail("bad value type 0x%02x" % t)
        return t

    def limits(self, max_min):
        flag = self.byte()
        if flag not in (0, 1):
            self.fail("bad limits flag %d" % flag)
        lo = self.uleb()
        if lo > max_min:
            self.fail("limit %d is too large" % lo)
        if flag == 1:
            hi = self.uleb()
            if hi < lo or hi > max_min:
                self.fail("maximum %d below minimum %d" % (hi, lo))
        return lo

    def at_end(self):
        return self.p == self.end


def skip_const_expr(r, n_globals, n_funcs):
    """A constant expression: one constant instruction, then end."""
    op = r.byte()
    if op == 0x41:
        r.sleb(32)
    elif op == 0x42:
        r.sleb(64)
    elif op == 0x43:
        r.take(4)
    elif op == 0x44:
        r.take(8)
    elif op == 0x23:
        g = r.uleb()
        if g >= n_globals:
            r.fail("global %d out of range" % g)
    elif op == 0xD2:
        f = r.uleb()
        if f >= n_funcs:
            r.fail("function %d out of range" % f)
    elif op == 0xD0:
        r.byte()
    else:
        r.fail("opcode 0x%02x is not allowed in a constant expression" % op)
    if r.byte() != 0x0B:
        r.fail("constant expression does not end")


def read_blocktype(r):
    b = r.d[r.p] if r.p < r.end else None
    if b == 0x40 or b in VALTYPES:
        r.p += 1
        return
    r.sleb(33)       # a type index


MEMARG_OPS = set(range(0x28, 0x3F))                   # loads and stores: align, offset
NO_IMM = {0x00, 0x01, 0x0F, 0x1A, 0x1B, 0xD1} | set(range(0x45, 0xC5))
SIMD_MEMARG = set(range(0x00, 0x0C)) | {0x5C, 0x5D}  # v128 loads and stores (0x0B is store)
SIMD_MEMARG_LANE = set(range(0x54, 0x5C))             # load and store of one lane
SIMD_LANE_OPS = set(range(0x15, 0x23))                # extract_lane and replace_lane
SIMD_NO_IMM = set(range(0x0E, 0x15)) | set(range(0x23, 0x54)) | set(range(0x5E, 0x100))


def read_body(r, n_types, n_funcs, n_globals, n_tables, n_mems, n_datas):
    """Decode the instructions of a body up to its final end, checking each immediate."""
    depth = 0
    while True:
        op = r.byte()
        if op in (0x02, 0x03, 0x04):          # block, loop, if
            read_blocktype(r)
            depth += 1
        elif op == 0x05:                       # else
            if depth == 0:
                r.fail("else without if")
        elif op == 0x0B:                       # end
            if depth == 0:
                return
            depth -= 1
        elif op in (0x0C, 0x0D):              # br, br_if
            r.uleb()
        elif op == 0x0E:                       # br_table
            for _ in range(r.vec_count() + 1):
                r.uleb()
        elif op == 0x10:                       # call
            if r.uleb() >= n_funcs:
                r.fail("call to an unknown function")
        elif op == 0x11:                       # call_indirect
            if r.uleb() >= n_types:
                r.fail("call_indirect with an unknown type")
            r.uleb()
        elif op == 0x1C:                       # select with types
            for _ in range(r.vec_count()):
                r.valtype()
        elif op in (0x20, 0x21, 0x22, 0x23, 0x24):   # local and global access
            idx = r.uleb()
            if op in (0x23, 0x24) and idx >= n_globals:
                r.fail("global %d out of range" % idx)
        elif op in (0x25, 0x26):               # table.get, table.set
            if r.uleb() >= n_tables:
                r.fail("table out of range")
        elif op in MEMARG_OPS:
            r.uleb()                           # align
            r.uleb()                           # offset
            if n_mems == 0:
                r.fail("memory access without a memory")
        elif op in (0x3F, 0x40):               # memory.size, memory.grow
            if r.byte() != 0 or n_mems == 0:
                r.fail("bad memory index")
        elif op == 0x41:
            r.sleb(32)
        elif op == 0x42:
            r.sleb(64)
        elif op == 0x43:
            r.take(4)
        elif op == 0x44:
            r.take(8)
        elif op == 0xD0:                       # ref.null
            r.byte()
        elif op == 0xD2:                       # ref.func
            if r.uleb() >= n_funcs:
                r.fail("ref.func out of range")
        elif op == 0xFC:                       # saturating truncations, bulk memory
            sub = r.uleb()
            if sub <= 7:
                pass
            elif sub == 8:                     # memory.init
                r.uleb()
                r.byte()
            elif sub == 9:                     # data.drop
                if r.uleb() >= n_datas:
                    r.fail("data.drop out of range")
            elif sub == 10:                    # memory.copy
                r.byte()
                r.byte()
            elif sub == 11:                    # memory.fill
                r.byte()
            else:
                r.fail("prefix 0xFC op %d is not used by the backend" % sub)
        elif op == 0xFD:                       # SIMD
            sub = r.uleb()
            if sub in SIMD_MEMARG:
                r.uleb()
                r.uleb()
            elif sub in (0x0C, 0x0D):          # v128.const, i8x16.shuffle: 16 bytes
                r.take(16)
            elif sub in SIMD_LANE_OPS:
                r.byte()
            elif sub in SIMD_MEMARG_LANE:
                r.uleb()
                r.uleb()
                r.byte()
            elif sub not in SIMD_NO_IMM:
                r.fail("SIMD op %d is not known" % sub)
        elif op in NO_IMM:
            pass
        else:
            r.fail("opcode 0x%02x is not known" % op)


def check_name_section(payload, total):
    """The custom section named "name": subsections 0 (module), 1 (functions), 2 (locals)."""
    r = Reader(payload, 0, len(payload), "name section")
    while not r.at_end():
        sid = r.byte()
        size = r.uleb()
        end = r.p + size
        if end > r.end:
            r.fail("subsection %d runs past the section" % sid)
        sub = Reader(payload, r.p, end, "name subsection %d" % sid)
        if sid == 0:
            sub.name()
        elif sid in (1, 2):
            count = sub.uleb()
            last = -1
            for _ in range(count):
                idx = sub.uleb()
                if idx >= total:
                    sub.fail("name for index %d, but only %d functions exist" % (idx, total))
                if idx <= last:
                    sub.fail("name indices are not in increasing order")
                last = idx
                if sid == 1:
                    sub.name()
                else:
                    n = sub.uleb()
                    prev = -1
                    for _ in range(n):
                        li = sub.uleb()
                        if li <= prev:
                            sub.fail("local indices are not in increasing order")
                        prev = li
                        sub.name()
        elif sid > 11:
            sub.fail("unknown name subsection %d" % sid)
        else:                                  # 3..11 (labels, types, ...): size only
            sub.p = sub.end
        if not sub.at_end():
            sub.fail("subsection has %d bytes left over" % (sub.end - sub.p))
        r.p = end


def check_module(data):
    """Raise WasmFormatError at the first malformed field of the module, else return None."""
    if data[:8] != b"\0asm\x01\x00\x00\x00":
        raise WasmFormatError("bad magic or version")
    r = Reader(data, 8, len(data), "module")
    types, imports, funcs, tables, mems, globs = [], [], [], [], [], []
    exports, bodies, datas = [], [], 0
    last_order = 0
    n_func_imports = 0
    while not r.at_end():
        sid = r.byte()
        size = r.uleb()
        if sid not in SECTION_IDS:
            r.fail("section id %d is not known" % sid)
        if r.p + size > len(data):
            r.fail("section %d of %d bytes runs past the end" % (sid, size))
        sec = Reader(data, r.p, r.p + size, "section %d" % sid)
        r.p += size
        if sid == 0:
            if sec.name() == "name":
                check_name_section(data[sec.p:sec.end], len(funcs))
            continue
        if sid != 0:                           # custom sections may sit anywhere
            order = SECTION_ORDER[sid]
            if order <= last_order:
                raise WasmFormatError("section %d out of order" % sid)
            last_order = order
        if sid == 1:
            for _ in range(sec.vec_count()):
                if sec.byte() != 0x60:
                    sec.fail("type is not a function type")
                params = tuple(sec.valtype() for _ in range(sec.vec_count()))
                results = tuple(sec.valtype() for _ in range(sec.vec_count()))
                types.append((params, results))
        elif sid == 2:
            for _ in range(sec.vec_count()):
                mod, fld = sec.name(), sec.name()
                kind = sec.byte()
                if kind == 0:
                    t = sec.uleb()
                    if t >= len(types):
                        sec.fail("import of an unknown type")
                    funcs.append(t)
                    n_func_imports += 1
                elif kind == 1:
                    sec.byte()
                    sec.limits(0xFFFFFFFF)
                    tables.append(1)
                elif kind == 2:
                    mems.append(sec.limits(65536))
                elif kind == 3:
                    sec.valtype()
                    sec.byte()
                    globs.append(1)
                else:
                    sec.fail("import kind %d is not known" % kind)
                imports.append((mod, fld))
        elif sid == 3:
            for _ in range(sec.vec_count()):
                t = sec.uleb()
                if t >= len(types):
                    sec.fail("function of an unknown type")
                funcs.append(t)
        elif sid == 4:
            for _ in range(sec.vec_count()):
                if sec.byte() not in (0x70, 0x6F):
                    sec.fail("table of a bad element type")
                sec.limits(0xFFFFFFFF)
                tables.append(1)
        elif sid == 5:
            for _ in range(sec.vec_count()):
                mems.append(sec.limits(65536))
        elif sid == 6:
            for _ in range(sec.vec_count()):
                sec.valtype()
                if sec.byte() not in (0, 1):
                    sec.fail("bad global mutability")
                skip_const_expr(sec, len(globs), len(funcs))
                globs.append(1)
        elif sid == 7:
            names = set()
            for _ in range(sec.vec_count()):
                n = sec.name()
                if n in names:
                    sec.fail("export name %r appears twice" % n)
                names.add(n)
                kind = sec.byte()
                idx = sec.uleb()
                space = (funcs, tables, mems, globs)
                if kind not in EXTERN_KINDS:
                    sec.fail("export kind %d is not known" % kind)
                if idx >= len(space[kind]):
                    sec.fail("export %r refers to an unknown index" % n)
                exports.append(n)
        elif sid == 8:
            idx = sec.uleb()
            if idx >= len(funcs):
                sec.fail("start function out of range")
        elif sid == 9:
            for _ in range(sec.vec_count()):
                flag = sec.uleb()
                if flag != 0:
                    sec.fail("element segment flag %d is not used by the backend" % flag)
                skip_const_expr(sec, len(globs), len(funcs))
                for _ in range(sec.vec_count()):
                    if sec.uleb() >= len(funcs):
                        sec.fail("element refers to an unknown function")
        elif sid == 10:
            count = sec.vec_count()
            if count != len(funcs) - n_func_imports:
                sec.fail("%d bodies for %d functions" % (count, len(funcs) - n_func_imports))
            for _ in range(count):
                bsize = sec.uleb()
                if sec.p + bsize > sec.end:
                    sec.fail("function body runs past the section")
                body = Reader(data, sec.p, sec.p + bsize, "function body")
                sec.p += bsize
                for _ in range(body.vec_count()):
                    body.uleb()
                    body.valtype()
                read_body(body, len(types), len(funcs), len(globs), len(tables), len(mems),
                          datas)
                if not body.at_end():
                    body.fail("body has %d bytes after its end" % (body.end - body.p))
                bodies.append(bsize)
        elif sid == 11:
            datas = sec.vec_count()
            for _ in range(datas):
                flag = sec.uleb()
                if flag != 0:
                    sec.fail("data segment flag %d is not used by the backend" % flag)
                skip_const_expr(sec, len(globs), len(funcs))
                n = sec.uleb()
                sec.take(n)
            if len(mems) == 0 and datas:
                sec.fail("data without a memory")
        elif sid == 12:                        # datacount
            datas = sec.uleb()
        if not sec.at_end():
            sec.fail("section has %d bytes left over" % (sec.end - sec.p))
    if len(bodies) != len(funcs) - n_func_imports:
        raise WasmFormatError("function section and code section disagree")
    return None
