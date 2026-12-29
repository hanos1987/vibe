# Pass dumps: `vibec --dump=<pass>`

The Vibe port of the compiler is checked against the Python compiler one pass at a time. Both
print the same text dump at each pass boundary, and the two must be byte-identical. This file
is the contract. If a dump and this file disagree, fix one of them in the same commit.

## Command

    vibec prog.vibe --dump=tokens|ast|ir0|ir|ra  [-O0] [--check] [-I dir]...

- The dump goes to stdout, in UTF-8, with `\n` line ends and a final `\n`. Exit 0.
- A compile error prints exactly what a normal compile prints (stderr text, or the `--json`
  list on stdout) and exits 1. Nothing else is printed on stdout.
- `--dump` is ignored by every other mode: with `--dump`, no output file is written.

## Shared value format

Used by every dump. `fmt(x)`:

| value | text |
|---|---|
| `None` | `_` |
| `True` / `False` | `T` / `F` (checked before int) |
| int | decimal, `-` for negative (Python big ints printed in full) |
| float | `f` + 16 lowercase hex digits of the IEEE-754 binary64 bits (`struct.pack('>d')` read as a big-endian u64), e.g. `1.0` is `f3ff0000000000000` |
| str | `"` + the text + `"`; inside, `\` is `\\`, `"` is `\"`, bytes below 0x20 and 0x7f are `\xHH` (lowercase hex); everything else, non-ASCII included, is written as its UTF-8 bytes |
| bytes / bytearray | `b"` + bytes + `"`: 0x20..0x7e as is except `\` and `"` (escaped as above), every other byte `\xHH` |
| list | `[` + items joined by `, ` + `]` |
| tuple | `(` + items joined by `, ` + `)` |
| set / frozenset | `{` + items **sorted** joined by `, ` + `}` |
| dict | `{` + `k: v` pairs in insertion order joined by `, ` + `}` |
| a type (`vibelang.types`) | `str(t)` |
| an IR slot | `s` + its index |
| an IR function (`ir.Func`) | `fmt` of its name, so a quoted str (used by `entry`) |
| anything else | an error: the dump raises, so a missing case is found at once |

## `--dump=tokens`

The root file only (not its includes). One token per line:

    <line>:<col> <KIND>[ <payload>]

- KIND is the lexer's kind: `ID`, `P`, `INT`, `FLT`, `STR`, `NL`, `EOF`.
- payload: `ID` and `P` the raw text; `INT` decimal; `FLT` the float format above; `STR` the
  bytes format above. `NL` and `EOF` have no payload.
- Columns count Unicode code points from 1, as the Python lexer does. The file is read as
  UTF-8 text with universal newlines (`\r\n` and lone `\r` become `\n`).

## `--dump=ast`

The root file only, straight from the parser (before includes are loaded and before
namespace renaming). The parser gets the same generic names a compile would (the
`scan_generics` scan of the root and its includes).

Each top-level declaration is printed as a node tree:

    <Name> <line>:<col>
      <field>: <scalar>
      <field>:
        <nested node or list>

- A node is `NAME line:col` on its own line; then each field of that node class, in the order
  the class declares them, one per line, indented two more spaces.
- A field whose value is a node, a list or a tuple holding nodes is written as `<field>:` and
  its value on the following lines, indented two more spaces.
- A list or tuple holding nodes is written as `[n]` (its length) and then each item on its own
  line as `- ` followed by the item (a node continues on the same line; a nested list or tuple
  starts with its own `[n]`).
- Any other value is written with `fmt`, on the same line as `<field>: `.
- The base Node slots `ty`, `_file` and `_std` are never printed (later passes fill them in). A node class that declares its own field named `ty` (Let, GlobalDecl, Cast, SizeOf) prints it like any other field.
- Declarations are separated by nothing: the dump is the trees one after another.

## `--dump=ir0` and `--dump=ir`

`ir0` is the program exactly as the front end returns it (`build()`), before `prune`.
`ir` is the program after the passes the native backend runs before code generation:
`prune`, then `optimise` unless `-O0`.

Program header, then each function:

    entry <fmt(entry)>
    wide_vectors <T|F>
    global <name> <type> <fmt(data)> <T|F is_bss>        (dict order)
    rodata <label> <fmt(bytes)>                           (list order)
    extern <name> <lib> <fmt(params)> <ret> <T|F variadic> <fmt(csym)>   (dict order; every field of the tuple, in order)

    fn <name>
      param <name> <type> <fmt(vreg or slot)>             (one per param, in order)
      ret <type>[ sret]
      vregs <nvreg>
      float <v> <v> ...                                   (float_vregs, sorted; line omitted if empty)
      vec <v>:<type> ...                                  (vec_vregs, sorted by vreg; omitted if empty)
      slot s<idx> <size> <align> <off> <fmt(name)>        (one per slot, in order)
      calls <T|F>
      <op> <a> <b> <c> <d> <e>                            (two-space indent; label lines have none)

- Every function is preceded by a blank line.
- An instruction prints its op and then its five operands with `fmt`, dropping trailing
  `None`s only (an inner `None` is `_`).

## `--dump=ra`

After the `ir` passes, for each function in order, what the native code generator gets from
register allocation (`allocate`, or `all_memory` at `-O0`):

    fn <name>
      v<n> <kind>[ <reg name>]                             (every vreg in the map, sorted by vreg)
      saved <reg name> ...                                 (callee-saved set, sorted by register number; line omitted if empty)

- kind is `r` (general register), `x` (xmm register) or `m` (memory).
- Register names are the x86-64 names: `rax`..`r15`, `xmm0`..`xmm15`.
- Every function is preceded by a blank line. Any other output of the allocator that the code
  generator reads is printed too, after `saved`, one fact per line, in a fixed order.
