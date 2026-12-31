# VIBE — Language Specification v0.4

VIBE is a systems language with **no natural-language keywords**. Every
construct is a sigil. It compiles straight to x86-64 machine code: `vibec`
writes the ELF bytes itself, with no assembler, no linker, no C library and
no runtime. A second backend, `--backend=c`, hands the same program to
gcc or clang at `-O3` for release builds that run as fast as C.

It is designed to be written by a model. The three rules below exist because
they remove the ambiguities that generated code gets wrong most often.

**Rule 1 — There is no operator precedence.**
`1 + 2 * 3` is a compile error. Write `1 + (2 * 3)`. Two *different*
operators never share a level, so an expression means exactly what its shape
says. A level with one operator needs no parentheses of its own: `^ a + b`,
`? i < n {`, `f(i * 2, 1)` are all fine.

**Rule 2 — There are no implicit conversions.**
`s64 + s32` is a compile error. Widths are converted only when you write
`s64(x)`. Nothing changes representation behind your back. The one exception is
the vector and matrix operator table in section 8 (Shaders): it is the only place
operands of different types meet.

**Rule 3 — One statement per line.**
A newline ends a statement. There are no semicolons and no line joining.

---

## 1. Sigil reference

The whole language, in one table.

| Sigil | Meaning | Example |
|---|---|---|
| `;` | comment to end of line | `; a note` |
| `<<"f"` | include a file once | `<<"std.vibe"` |
| `@` | function | `@ add (a s64, b s64) s64 { ^ (a + b) }` |
| `@!` | entry point; returns the exit status | `@! () s64 { ^ 0 }` |
| `%` | struct declaration | `%Pt { x s64, y s64 }` |
| `%\|` | sum (tagged union) declaration | `%\| R { \|Ok(s64), \|Err }` |
| `$` | immutable binding | `$ x s64 = 1` |
| `$~` | mutable binding | `$~ x s64 = 1` |
| `$$` | compile-time constant | `$$ N s64 = 64` |
| `=` | assignment | `x = 2` |
| `+=` `-=` `*=` `/=` `%=` `&=` `\|=` `^=` `<<=` `>>=` | compound assignment | `t += 1` |
| `^` | return (bare `^` returns from a `v` function) | `^ x` |
| `?` `:` | if / else | `? c { } : { }` |
| `??` `\|` | match / arm | `?? r { \|Ok(v) { } \|Err { } }` |
| `_` | wildcard arm (must be last) | `\|_ { }` |
| `*` | loop while | `* i < n { }` |
| `* i a b` | counted loop, `i` from `a` up to but not including `b` | `* i 0 n { }` |
| `~` | defer a statement to scope exit | `~ fc(fd)` |
| `*<` | break | `*<` |
| `*>` | continue | `*>` |
| `\N` | syscall number N | `\1(1, p, n)` |
| `\name` | compiler intrinsic | `\sqrt(x)`, `\cas(&v, 0, 1)` |
| `\\[..]` | inline machine code bytes | `\\[0x90]` |
| `@<` | declare a C function | `@< "m" pow (f64, f64) f64` |
| `<T>` | type parameters and arguments | `%Vec<T> { }`, `@ push<T> (...)`, `%Vec<s64>` |
| `<<"f" ns` | include under a namespace | `<<"geom.vibe" g` then `g.area(p)` |
| `x.f(a)` | method call: `f(x, a)`, or `f(&x, a)` | `v.push(3)` |
| `e!` | unwrap a `%Res`/`%Opt`, or return its failure | `$ n = parse(s)!` |
| `\fmt` `\print` `\eprint` | formatting | `\print("x={} y={.2}\n", x, y)` |
| `\embed` | the bytes of a file, as a read-only `%Str`, read at compile time | `\embed("shader.wgsl")` |
| `&` | address of | `&x` |
| `'` | dereference (postfix) | `p'` |
| `.` | field | `p.x` |
| `[ ]` | index | `a[i]` |
| `#` | size of a type, in bytes | `#s64` |
| `T( )` | cast | `s64(c)`, `*u8(p)` |
| `%N{ }` | struct literal | `%Pt{ x: 1, y: 2 }` |
| `%N\|V( )` | sum value | `%R\|Ok(5)` |
| `[a, b]` | array literal | `[1, 2, 3]` |
| `` ` `` | byte literal | `` `A ``, `` `\n `` |
| `@(T)R` | function-pointer **type** | `@(s64, s64) s64` |
| `@name` | address of a function | `$ f @(s64) s64 = @double` |

Identifiers are yours: letters, digits and `_`, plus any non-ASCII
character, so names may be written in any script.

---

## 2. Types

| Notation | Meaning |
|---|---|
| `s8 s16 s32 s64` | signed integers |
| `u8 u16 u32 u64` | unsigned integers |
| `f32 f64` | IEEE floats |
| `b` | boolean, one byte, `0` or `1` |
| `v` | void; only a return type |
| `*T` | pointer to T |
| `[N]T` | array of N T, N a literal |
| `f32x4 f64x2 s32x4` | SIMD vectors: 4 x f32, 2 x f64, 4 x s32 in one register |
| `f32x8 f64x4 s32x8` | 256-bit vectors (AVX2; built through the C backend) |
| `%Name` | a declared struct or sum type |
| `@(T, ...) R` | pointer to a function taking T... returning R |

`b` is also a fine name for a variable or parameter. The one clash is a call:
`b(x)` is always the bool cast (`x != 0`), so a function, or a function pointer,
named `b` cannot be called, and the compiler says so.

One type is built in:

```
%Str { p *u8, n s64 }
```

A string literal `"hi"` has type `%Str`. `.p` points at the bytes (which are
NUL-terminated, though `.n` excludes the NUL), and `.n` is the byte length.
`\embed("f")` has the same type: the bytes of a file (see "Embedded files", section 7).

Structs use natural alignment. A sum type is an `s64` tag at offset 0
followed by the payload. Types are laid out in dependency order, so a struct
may embed a struct declared later in the file. Types may only contain each
other **through a pointer**; embedding by value in a cycle is an error.

The shader types (`vec2` to `mat4`, the texture types and `sampler`) are reserved
type names too, with their own layouts. See section 8, Shaders.

---

## 3. Declarations

All declarations are top level. Order does not matter — functions and types
may be used before they appear.

```
<<"std.vibe"                        ; include; each file is loaded once

%Pt { x s64, y s64 }                ; struct

%| Res {                            ; sum type
  |Ok(s64)
  |Err(%Str)
  |None
}

$$ LIMIT s64 = 4096                 ; compile-time constant, no storage
$  origin s64 = 0                   ; immutable global
$~ hits   s64 = 0                   ; mutable global
$~ table  [16]s64                   ; no value given: zero-initialised

@ add (a s64, b s64) s64 {          ; function
  ^ (a + b)
}

@! () s64 {                         ; entry point: exactly one per program
  ^ 0                               ; the returned s64 is the exit status
}
```

A global initialiser must be a compile-time constant: a scalar, or an array
or struct literal built from constants, string literals, `\embed` file names
and `@function` addresses. That is enough for lookup tables, message tables and
dispatch tables:

```
$ days [12]u8 = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
$ names [2]%Str = ["off", "on"]
$ cmds [2]%Cmd = [%Cmd{ name: "dbl", run: @dbl }, %Cmd{ name: "neg", run: @neg }]
```

A short array literal leaves the rest zeroed. A global set to a plain
integer or float literal needs no type: `$~ total = 0` is an `s64`,
`$ rate = 0.5` an `f64`. `$$` constants are inlined at every use, have no
address, and may be built from other `$$` constants, `#T`, and (for floats)
literals, casts and arithmetic: `$$ TAU f64 = 2.0 * 3.14159`.

The value of a constant has to fit its type, in a `$$` constant, a global and a local alike: `$$ N u8 = 300`
is an error. For an unsigned type a negative number down to half its range stands for its bits, so
`$ x u8 = -1` is 255, and `-129` is an error.

Functions take any number of parameters. A function with a return type
must return on every path; falling off the end is a compile error.

---

## 4. Statements

One per line.

```
$ x s64 = 5              ; immutable binding
$~ y s64 = 5             ; mutable binding
$~ buf [64]u8            ; type only: zero-initialised
$ z = (x + 1)            ; type inferred from the value

y = 7                    ; assignment (only to $~ bindings and memory)
p' = 7                   ; through a pointer
a[i] = 7                 ; into an array
s.field = 7              ; into a struct

^ e                      ; return a value
^                        ; return from a `v` function

? c { }                  ; if
? c { } : { }            ; if / else
? c { } : ? d { } : { }  ; else-if chains

* c { }                  ; loop while c
* i 0 n { }              ; counted: i = 0, 1, ... n-1   (n is read once)
*<                       ; break
*>                       ; continue (in a counted loop: on to the next i)

x += 1                   ; compound assignment: + - * / % & | ^ << >>
~ fc(fd)                 ; defer: runs when the enclosing block exits

?? subject { |A(x) { } |B { } }     ; match

f(1, 2)                  ; call as a statement
\1(1, s.p, s.n)          ; syscall as a statement
\\[0x0f, 0x05]           ; raw machine code bytes
```

A binding is visible from its line to the end of the enclosing block. A
name may not be bound twice in one block.

The counted loop `* i a b { }` binds `i` for the body only. `a` is a bare
name or number (a number may be negative: `* z -3 4 { }`); `b` is a single operand, so parenthesise an
expression: `* i 2 (n + 1) { }`. Both must have the same integer
type (a literal takes the type of the other), and `i` has that type.

The target of a compound assignment is evaluated twice, so it may not
contain a call: `a[f()] += 1` is rejected.

`~ stmt` defers a call or an assignment. Deferred statements run in reverse
order when their block exits by any route: falling off the end, `^`, `*<` or
`*>`. A returned value is computed *before* the deferred statements run.

```
@ load (path *u8) s64 {
  $ fd s64 = fo(path, O_RDONLY, 0)
  ? fd < 0 {
    ^ -1
  }
  ~ fc(fd)                 ; closed on every return below
  ...
}
```

The `:` of an else may follow the closing brace on the same line or start
the next line.

Conditions must have type `b`. There is no truthiness: write `(x != 0)`.

---

## 5. Expressions

### Operators

```
arithmetic   +  -  *  /  %
bitwise      &  |  ^  <<  >>
compare      ==  !=  <  <=  >  >=
logical      &&  ||          (short-circuit, operands are b)
unary        -e   ~e (bitwise not)   !e (logical not, b)
```

**No precedence.** Operands of a binary operator may not themselves be
unparenthesised binary expressions:

```
1 + (2 * 3)          ; fine
1 + 2 + 3            ; fine: a chain of one associative operator
1 + 2 * 3            ; error: mixed operators need parentheses
a < b < c            ; error: comparisons never chain
10 - 3 - 2           ; error: - / % << >> do not chain either
```

Only `+ * & | ^ && ||` chain, because only for them does grouping not
matter.

### Conversions

None are implicit. Both sides of a binary operator must already have the
same type. Use a cast:

```
$ a s64 = 1
$ b s32 = 2
$ c s64 = (a + s64(b))
```

Two exceptions, both safe and unambiguous:

* A **literal** takes the type it is used at: `$ x u8 = 200`, `5 == x`,
  `$ h f64 = 5`, `h * 2`. It must fit: `$ x u8 = 300` is an error.
* An **array decays to a pointer** where a pointer is expected:
  passing `[16]u8` to a `*u8` parameter is fine.

Shader code adds three rules, all set out in section 8. The vector and matrix operator
table is the one place where operands of different types meet. A bvec `&&` or `||`
evaluates both sides, since it works component-wise, not short-circuit. A float to
integer cast inside a shader function truncates, then clamps to the target's range;
CPU code outside shaders keeps the rule under "Semantics worth stating".

### Semantics worth stating

* `/` and `%` truncate toward zero: `(-7 / 2)` is `-3`, `(-7 % 2)` is `-1`.
* The smallest number of a signed type divided by -1 doesn't fit the type. `/` gives that same number and `%`
  gives 0, for `s8`, `s16`, `s32` and `s64` alike, on every target.
* `>>` is arithmetic on signed types and logical on unsigned.
* Sized integers wrap at their own width: `u8` 250 + 10 is 4.
* Pointer arithmetic scales by the pointee size. `(p + 1)` advances one
  element. `(p - q)` on two pointers yields the element count as `s64`.
* `&&` and `||` do not evaluate their right operand unless they must.
* Comparing two pointers is allowed; mixing pointer and integer is not.
* `==` and `!=` on two `%Str` compare the bytes (it calls `seq`, so
  `std.vibe` must be included). On any other struct they are an error.
* Float comparisons follow IEEE 754: every comparison with a NaN is false
  except `!=`. `-x` flips the sign bit, so `-(0.0)` is `-0.0`.
* `b(x)` is `x != 0`.
* A float converted to an integer truncates toward zero; a value that does
  not fit (or a NaN) gives the most negative `s64`.
* Assigning one aggregate to another reads the whole value before writing
  any of it, so overlapping source and destination are safe.

### Postfix and prefix forms

```
p'          dereference               (postfix apostrophe)
&x          address of
s.f         field of a struct         (auto-dereferences *%S)
a[i]        index an array or pointer
#s64        size in bytes of a type
s64(x)      cast to a primitive
*u8(x)      cast to a pointer
```

### Function pointers

`@(T, ...) R` is the type of a pointer to a function. `@name` is the address
of a declared function. Calling one uses the same syntax, and the same ABI,
as a direct call.

```
@ add (a s64, b s64) s64 { ^ (a + b) }
@ mul (a s64, b s64) s64 { ^ (a * b) }

; a function taken as a parameter
@ fold (p *s64, n s64, seed s64, op @(s64, s64) s64) s64 {
  $~ acc s64 = seed
  $~ i s64 = 0
  * (i < n) {
    acc = op(acc, p[i])
    i = (i + 1)
  }
  ^ acc
}

; a function returned from a function
@ pick (k s64) @(s64, s64) s64 {
  ? (k == 0) {
    ^ @add
  }
  ^ @mul
}

@! () s64 {
  $ f @(s64, s64) s64 = @add
  ^ f(3, 4)                      ; 7
  ; pick(1)(3, 4) also works: the result of a call is callable
}
```

A variable that holds a function pointer hides a function of the same name:
`f(x)` then calls through the variable. Any other variable leaves the function
callable, so `$ n = n(x)` works. `@name` is always the function. A global
function pointer may take the name of a library function, but not of one of the
program's own: calling that name is an error.

Function pointers are scalars, so they live in struct fields and arrays,
which is all a dispatch table needs. They compare by identity with `==` and
`!=`. There is no capture: VIBE has function pointers, not closures.

---

## 6. Pattern matching

```
%| Shape {
  |Dot
  |Line(s64, s64)
  |Box(%Pt)
}

@ area (s %Shape) s64 {
  ?? s {
    |Dot        { ^ 0 }
    |Line(a, b) { ^ (b - a) }
    |Box(p)     { ^ (p.x * p.y) }
  }
  ^ -1
}
```

A match **must be exhaustive**. Cover every variant, or end with `|_`, or
the compiler rejects the program and names the missing variants. Binder
count must equal the variant's payload count. Binders are immutable copies,
scoped to their arm.

---

## 7. Talking to the machine

There is no runtime and no libc. The kernel is reached directly.

```
\N(a1, ..., a6)
```

is Linux syscall number `N`, up to six scalar arguments, result as `s64`.
Common ones: `\0` read, `\1` write, `\9` mmap, `\11` munmap, `\60` exit.

In a WebAssembly build, mmap and munmap work inside the module, in pages of
64 KiB (sizes round up to that). Memory given back with munmap is used again by
later mmap calls and reads zero; the module's memory itself never shrinks.

```
@! () s64 {
  $ s %Str = "hello\n"
  \1(1, s.p, s.n)
  ^ 0
}
```

Raw bytes can be emitted where nothing else will do:

```
\\[0x0f, 0x31]        ; rdtsc
```

The bytes are inserted verbatim into the instruction stream. Nothing is
checked; the register allocator does not know what they touch.

---

### Methods

`x.f(a)` calls `f(x, a)` whenever `x` has no field named `f` and a function
`f` exists. When `f`'s first parameter is a pointer, `x` is passed by
address, so mutating "methods" work on plain values:

```
@ push<T> (w *%Vec<T>, x T) v { ... }
@ len<T> (w %Vec<T>) s64 { ^ w.n }

v.push(3)          ; push(&v, 3)
v.len()            ; len(v)
```

Any function is a method of its first argument. There is no receiver
type, no dispatch table and no hidden `this`.

### Results and `!`

`std.vibe` defines two generic sum types:

```
%| Res<T, E> { |Ok(T) |Err(E) }
%| Opt<T>    { |Some(T) |None }
```

A postfix `!` on a `%Res<T, E>` value yields the `T`, or returns the `Err`
from the enclosing function, which must itself return a `%Res<_, E>` with
the same `E`. On a `%Opt<T>` it yields the `T` or returns `%Opt|None`.
Deferred statements run on that early return like on any other.

```
@ calc (a s64, b s64) %Res<s64, %Str> {
  $ q = div(a, b)!
  $ h = half(q)!
  ^ %Res|Ok(h + 1)
}
```

### Formatting

```
\print("x={} y={.2} hex={x} c={c} {{literal}}\n", x, y, n, ch)
\eprint("bad input: {}\n", line)
$ s = \fmt("{}-{}", a, b)        ; a heap %Str; del(s.p) when done
```

`{}` prints by type: integers in decimal, floats with six decimals (values
of 10^18 and above in exponent form, `inf`/`nan` as such), `%Str` and `*u8`
as text (a null `*u8` as `(null)`), `b` as 0/1, other pointers in hex. `{.N}` sets a float's
decimals, any number of them, `{x}` prints an integer in hex, `{c}` a `u8` as a character.
A float prints as the decimal nearest to its exact value, a half away from 0: `{.1}` of 0.95 is
`0.9`, because the `f64` nearest to 0.95 is a little below it. `pf` and `pfl` do the same.
Formatting needs `<<"heap.vibe"`.

### Embedded files

```
$ wgsl %Str = \embed("triangle.wgsl")
```

`\embed("f")` is the bytes of the file `f`, as a read-only `%Str`. The file is
read when the program is compiled, and its bytes go into the program's read-only
data, so nothing is loaded at run time. Like a string literal, the bytes end
with a NUL that `.n` does not count.

* The name is relative to the source file that holds the `\embed`, as `<<"f"`
  is. It is not looked up in the library directories.
* It is an expression, so it works wherever a `%Str` does: a local
  (`$ s %Str = \embed("f")`), an argument, and a global initialiser. It is not a
  `$$` constant, which must be a scalar.
* A missing file is a compile error that names the path.
* It works on every target: native, `--backend=c`, and `--target=wasm` and `web`.

Why this sigil: `\` already means "the compiler does this" (`\print`, `\fmt`,
`\sqrt`), and its argument is a string literal, as `\print`'s format is. The
other candidate was `<<"f"` in expression position, which reuses the include
sigil. It was rejected: `<<` is the shift operator, so `$ s %Str = <<"f"` would
read as a shift to anyone who had not learnt the new rule.

### SIMD vectors

A vector holds several numbers in one CPU register and operates on all of
them with one instruction.

```
@ dot (a *f32, b *f32, n s64) f32 {
  $~ acc f32x4                        ; four lanes, all zero
  $~ i = 0
  * (i + 4) <= n {
    acc += *f32x4(a + i)' * *f32x4(b + i)'
    i += 4
  }
  $~ s = \vsum(acc)
  * i < n {                           ; the tail, one at a time
    s += a[i] * b[i]
    i += 1
  }
  ^ s
}
```

* `f32x4(x)` broadcasts a scalar to every lane; a literal next to a vector
  broadcasts by itself (`v * 0.5`).
* A splat of a literal or of a `$$` constant (`f32x4(0.25)`, `f32x4(SCALE)`) is
  one constant vector: `v128.const` on wasm, and a load from read-only data on
  native and C. The values are the same as a splat of a variable.
* `+ - * /` work lane by lane on float vectors; `+ - * & | ^` on `s32`
  vectors. Both operands must be the same vector type.
* Memory is reached through a vector pointer: `*f32x4(p)'` loads four
  `f32` starting at `p`, and assigning to it stores them. No alignment is
  required.
* `\vsum(v)` adds the lanes (pairwise: `(l0+l1)+(l2+l3)`), `\vget(v, 2)`
  reads one lane (the lane is a literal), `\vsqrt(v)`, `\vmin(a, b)` and
  `\vmax(a, b)` work lane by lane.
  `\vsqrt`, `\vmin` and `\vmax` also accept scalar floats so generic
  functions can use the same formula for a scalar and a vector. Float
  `\vmin` and `\vmax` select the second argument on a tie or unordered comparison.
* Vectors are values: they can be locals, parameters, results, struct
  fields and array elements. They cannot be compared, formatted or passed
  through a function pointer.

The 128-bit types compile natively to SSE; `s32` multiply, min and max need
SSE4.1. The 256-bit types need AVX2 and are built through the C backend
automatically.

### Intrinsics

`\name(...)` is an operation the compiler emits directly, usually as one
instruction.

| Intrinsic | Type | Meaning |
|---|---|---|
| `\sqrt(x)` | `f64 -> f64`, `f32 -> f32` | hardware square root |
| `\bits(x)` `\fbits(u)` | `f64 -> u64`, `u64 -> f64` | reinterpret the bits |
| `\popcnt(x)` `\clz(x)` `\ctz(x)` | 64-bit int | bit counts (`clz`/`ctz` of 0 is 64) |
| `\bswap(x)` | 64-bit int | reverse the bytes |
| `\rdtsc()` | `u64` | CPU timestamp counter |
| `\cas(p, old, new)` | `b` | atomic compare-and-swap of the 64-bit cell at `p` |
| `\xadd(p, d)` | old value | atomic fetch-and-add |
| `\load(p)` `\store(p, x)` | 64-bit cell | access memory another thread may change |
| `\pause()` | `v` | spin-wait hint |
| `\clone(f, arg, top, tid)` | `s64` | start a kernel thread; use `spawn` from `thread.vibe` |

`\popcnt`, `\clz` and `\ctz` need a CPU from about 2013 on (Haswell / Zen).

### Calling C

```
@< "c" printf (fmt *u8, ...) s32
@< "m" pow (f64, f64) f64

@! () s64 {
  printf("%lld %.2f\n".p, 42, pow(2.0, 0.5))
  ^ 0
}
```

`@< "lib" name (types) ret` declares a function from a C library; `"c"` is
libc, anything else is linked with `-l<lib>`. Parameter names are optional.
When the C name collides with a VIBE name, give it another:
`@< "c" cabs = abs (s32) s32` calls C's `abs` as `cabs`.
Arguments and results are scalars and pointers. After `...`, integers and
pointers are passed as 64-bit and floats as `f64`. Pass `s.p`, never a
`%Str`; string literals are NUL-terminated for exactly this purpose. A
program that declares C functions is built through the C backend and linked
against the C runtime automatically. The address of a C function cannot be
taken (`@strlen`); wrap it in a VIBE function.

On `--target=wasm` and `--target=web` there is no C library. Each `@<` declaration
becomes a WebAssembly import from a module named by its library string: `@< "gpu"
gpu_src (...)` is an import from module `gpu`, and the host must supply it or the
module will not instantiate. The types map as follows: `s8` to `s32`, `u8` to
`u32`, `b` and pointers to i32; `s64` and `u64` to i64, which JavaScript sees as a
BigInt; `f32` and `f64` as they are; a function pointer as its table index.
Variadic declarations and aggregate arguments are compile errors. The browser
bridge is `vibelang/web/gpu.js` (module `gpu`) and `vibe.js` (module `web`).

---

## 8. Shaders

A shader is a Vibe function in a subset of the language. Shader code is ordinary Vibe that also passes the subset check (section 8, "The subset"). Bindings and struct layouts are declared once in the source, so the CPU side and the GPU side can't disagree about them.

**Status.** Native x86-64 and C builds run shader code on the CPU, including texture operations.
`--emit-wgsl` writes the WGSL module to stdout or to the file given with `-o`.
Web hosts embed the module with `\wgsl`. `--check` parses shaders and checks their types and
subset rules.

### Types and layouts

New built-in value types, usable anywhere in Vibe (CPU code too):

| type | meaning | WGSL |
|---|---|---|
| `vec2` `vec3` `vec4` | 2, 3, 4 x f32 | `vec2<f32>` ... |
| `ivec2` `ivec3` `ivec4` | 2, 3, 4 x s32 | `vec2<i32>` ... |
| `uvec2` `uvec3` `uvec4` | 2, 3, 4 x u32 | `vec2<u32>` ... |
| `bvec2` `bvec3` `bvec4` | 2, 3, 4 x b | `vec2<bool>` ... |
| `mat2` `mat3` `mat4` | 2x2, 3x3, 4x4 f32, column-major | `mat2x2<f32>` ... |

These names, and the resource type names under "Resource bindings" (`tex*`, `itex*`, `utex*`, `image*`, `sampler`), become reserved type names like `s32` and `f32x4`. A user identifier with one of these names gets `'vec3' is a built-in type name now; rename it`.

`f32x4` stays the SIMD type: no vec3 rules and no swizzles. `vec4` is the shader type.

**Layout** (so a host struct can be copied straight into a GPU buffer): WGSL's host-shareable layout.

| type | size | align |
|---|---|---|
| f32, s32, u32 | 4 | 4 |
| vec2, ivec2, uvec2 | 8 | 8 |
| vec3, ivec3, uvec3 | 12 | 16 |
| vec4, ivec4, uvec4 | 16 | 16 |
| mat2 (2 columns of vec2) | 16 | 8 |
| mat3 (3 columns of vec3, each padded to 16) | 48 | 16 |
| mat4 | 64 | 16 |
| `[N]T` | N x stride, stride = size of T rounded up to its align | align of T |

- A struct is a **GPU struct** if it holds any of the types above, directly or through a nested struct or array (transitive). A GPU struct uses WGSL's struct layout: each member's offset rounded up to its align, the struct's align the largest member align, its size rounded up to that align. Other structs keep today's layout.
- `b`, `bvec*`, 8/16/64-bit types, pointers, `%Str` and sums can't be in a struct used as a uniform or storage binding (error at the binding, naming the field). `b` is fine in locals and IO-free structs inside shader code, and in an IO struct only as the `\front_facing` field.
- **Uniform rule:** in any type bound with `\uniform` (a struct, or an array bound directly, such as `\uniform(0, 1) clips [10]%ClipLevel`), every array's stride and every nested struct's size must be a multiple of 16 (WGSL's uniform address space). `[4]f32` or `[6]vec2` in a uniform struct is an error that says to use vec4 elements. Storage bindings don't have this rule.

### Constructors and bitcast

**Constructors** use the cast form `T(...)`, with one or more arguments:

- `vec4(x, y, z, w)`, `vec4(v3, w)`, `vec4(v2, z, w)`, `vec4(a2, b2)`, and so on for vec2/vec3 and the integer and bool forms. The argument components must add up to the vector's length.
- `vec3(s)`: splat one scalar.
- `mat4(c0, c1, c2, c3)` from four vec4 columns; `mat3(c0, c1, c2)` from vec3 columns; `mat2(c0, c1)` from vec2 columns, or `mat2(a, b, c, d)` from four f32 (column-major: a, b is column 0).
- **Literal arguments take the element type**: in `vec3(1, 0.5, 2)` each literal is typed f32, in `uvec2(1664525, 7)` u32. This is the existing literal rule ("a literal takes the type it is used at"), applied with the element type as the use site. Non-literal arguments must already have the element type (or be a vector of it).
- Conversion between vector kinds is explicit and element-wise, one argument: `vec3(iv)` from ivec3, `ivec2(v)` from vec2, `uvec3(iv)`. Float to integer follows the cast rule under "The subset".

**`\bitcast<T>(x)`** reinterprets bits (WGSL `bitcast<T>`). T and x must have the same size: u32, s32, f32 and their vectors of the same length. (`\bits` and `\fbits` keep their f64/u64 meaning.)

**Components and swizzles:** `v.x v.y v.z v.w` (also `r g b a`), and swizzles of 2 to 4 letters from one set: `v.xy`, `v.zyx`, `c.rgb`. A swizzle is a value. Assignment to one component (`v.x = 1.0` on a `$~` binding) is allowed; assignment to a multi-letter swizzle is an error. Matrix columns: `m[i]` is the column vector (i any s32/u32 expression).

**Zero values:** `$~ s %Surf` and `$~ p vec3` with no value are zero-initialised, as every Vibe binding with a type and no value already is (section 3). WGSL zero-initialises `var` too, so the meaning is the same on both sides.

### Operators

Section 5 ("Conversions") says both sides of a binary operator must already have the same type. The shader types add **these pairs and no others**. This table is the one place where operands of different types meet:

| left | op | right | result |
|---|---|---|---|
| vecN / ivecN / uvecN | `+ - * /` | same type | same type, component-wise |
| ivecN / uvecN | `% & \| ^` | same type | same type, component-wise |
| ivecN / uvecN | `<< >>` | uvecN of the same length (or u32 for both) | left type |
| vector | `* /` | its element type (f32, s32, u32) | the vector type |
| element type | `*` | vector | the vector type |
| matN | `*` | vecN | vecN (matrix times column) |
| vecN | `*` | matN | vecN (row times matrix) |
| matN | `*` | matN | matN |
| matN | `*` | f32, and f32 `*` matN | matN |
| matN | `+ -` | matN | matN |
| bvecN | `&& \|\|` | bvecN | bvecN; component-wise, both sides always evaluated (unlike the short-circuit scalar forms, section 5) |

- `vector + scalar` and `vector - scalar` are errors: write `v + vec3(s)`. The message says so.
- `== != < <= > >=` on vectors are errors (two ways to read them: one bool, or a bvec). Use `\eq \ne \lt \le \gt \ge`, which give a bvec, with `\all` and `\any`.
- Unary `-` on vecN, ivecN, matN; `!` on bvecN.
- Literals still take the type they're used at: in `v * 2` (v a vec3) the literal is f32, in `h * 1664525` (h a uvec2) it is u32, in `m * 0.5` it is f32. WGSL suffixes (`1u`, `2.0f`) don't exist in Vibe: drop them when porting.
- Rule 1 (no precedence) applies to vectors too: `a + (b * c)`.

### Intrinsics

Each name below is the WGSL function of the same name, written with the Vibe `\` form. "gen" means f32 or an f32 vector, component-wise; "igen" means s32, u32 or their vectors. `\sqrt` already takes f32 and f64, and also takes vectors.

- Maths (gen): `\abs \floor \ceil \round \trunc \fract \sqrt \inversesqrt \exp \exp2 \log \log2 \sin \cos \tan \asin \acos \atan \atan2 \pow \sign \saturate \min \max \clamp \mix \step \smoothstep \fma`. `\min \max \clamp \abs` also take igen. `\mix(a, b, t)`: t is gen of the same type or f32; `\step(edge, x)` and `\smoothstep(e0, e1, x)` likewise. `\refract(e1, e2, eta)`: eta is always an f32 scalar (a vector eta is refused).
- Geometry: `\dot \cross \length \distance \normalize \reflect \refract \faceforward`.
- Matrix: `\transpose \determinant`.
- Logic: `\select(f, t, cond)` in WGSL's argument order: cond is `b` with scalar or vector f and t, or a bvecN with vecN/ivecN/uvecN f and t (component-wise). `\all \any` on bvec. `\eq \ne \lt \le \gt \ge` component-wise, giving bvec.
- Bits: `\bitcast<T>(x)`, `\countOneBits \reverseBits \firstLeadingBit \firstTrailingBit` on igen.
- Derivatives (fragment code only, uniform control flow only, see "Uniformity"): `\dpdx \dpdy \fwidth` and `\dpdxFine \dpdyFine \dpdxCoarse \dpdyCoarse \fwidthFine \fwidthCoarse`.
- Textures. Coordinates for loads and stores are ivecN or uvecN (WGSL takes either); layer and load/store/dimension level are s32 or u32, but the `\textureSampleLevel` level is f32 (WGSL); sample coordinates are vecN.

  | call | texture types | result |
  |---|---|---|
  | `\textureSampleLevel(t, s, uv, level)` | tex2d (uv vec2), tex3d/texcube (vec3) | vec4 |
  | `\textureSampleLevel(t, s, uv, layer, level)` | tex2d_array | vec4 |
  | `\textureSample(t, s, uv)` / `(t, s, uv, layer)` | tex2d, tex3d, texcube / tex2d_array (fragment only, derivative rule) | vec4 |
  | `\textureLoad(t, c, level)` | tex2d, tex3d / itex2d / utex2d / texdepth2d | vec4 / ivec4 / uvec4 / f32 |
  | `\textureLoad(t, c, layer, level)` | tex2d_array | vec4 |
  | `\textureStore(t, c, value)` | image2d, image3d | value vec4 (uvec4 for r32uint) |
  | `\textureStore(t, c, layer, value)` | image2d_array | as above |
  | `\textureDimensions(t)`, `(t, level)` | all | uvec2 (uvec3 for 3d) |
  | `\textureNumLayers(t)` | arrays | u32 |

- `\discard()` (fragment code only, a statement; parentheses as every intrinsic).
- On the CPU (native builds) a derivative gives 0 of its operand's type.
- On the CPU `\discard()` demotes as in WGSL: it sets the global `shf_discarded`, execution goes on, and every write to a `\storage` binding in shader code is skipped while the flag is set.

The maths intrinsics may give results that differ in the last bits between the CPU and the GPU, as WGSL allows, so tests must not depend on the last bits.

### Entry points

A shader entry is a function with an entry mark after `@`:

```
@\vertex vs (i %VIn) %VOut { ... }
@\fragment fs (o %VOut) vec4 { ... }
@\compute(8, 8, 1) bake (gid uvec3 \global_id) v { ... }
@\vertex full (vid u32 \vertex_index) vec4 \position { ... }
```

- Parameters are either one IO struct (below), or plain parameters each with a mark after its type (`gid uvec3 \global_id`, `uv vec2 \loc(0)`). Both forms may be mixed.
- `@\vertex`: returns an IO struct with exactly one `\position` vec4 field, or a bare `vec4 \position`.
- `@\fragment`: returns `vec4` (location 0), a bare value with a mark (`vec4 \loc(1)`), an IO struct of `\loc(n)` fields (several targets) plus at most one `\frag_depth` f32, or `v`.
- `@\compute(x, y, z)`: workgroup size as three integer constants (literals or `$$` names, each ≥ 1, product ≤ 256); returns `v`.
- A program may have any number of entries, and may also have `@!` main (host code). Entries can't be called from Vibe code; the ordinary functions they call can be called from both.

**IO structs** carry one mark after each field's type:

```
%VIn  { pos vec3 \loc(0), col vec3 \loc(1), vid u32 \vertex_index }
%VOut { pos vec4 \position, col vec3 \loc(0) }
```

Marks, with stage, direction and type (WGSL's built-in table):

| mark | WGSL | stage and direction | type |
|---|---|---|---|
| `\loc(n)` | `@location(n)` | vertex in/out, fragment in/out | scalars and vectors of f32/s32/u32 |
| `\position` | `position` | vertex out, fragment in | vec4 |
| `\vertex_index` | `vertex_index` | vertex in | u32 |
| `\instance_index` | `instance_index` | vertex in | u32 |
| `\front_facing` | `front_facing` | fragment in | b |
| `\frag_depth` | `frag_depth` | fragment out | f32 |
| `\sample_index` | `sample_index` | fragment in | u32 |
| `\global_id` | `global_invocation_id` | compute in | uvec3 |
| `\local_id` | `local_invocation_id` | compute in | uvec3 |
| `\local_index` | `local_invocation_index` | compute in | u32 |
| `\workgroup_id` | `workgroup_id` | compute in | uvec3 |
| `\num_workgroups` | `num_workgroups` | compute in | uvec3 |

Interpolation: `\loc(n, flat)` (WGSL `@interpolate(flat)`) or `\loc(n, noperspective)` (WGSL `@interpolate(linear)`); perspective is the default. An integer `\loc` crossing from vertex to fragment must be `flat`. Location numbers are unique per direction.

An IO struct may be used as a value in CPU code too (the marks are ignored there), so CPU code can call a shader's helpers with the same structs.

### Resource bindings

Top-level declarations, one per line, with the group and binding numbers:

```
\uniform(0, 0) cam %Cam                              ; var<uniform> cam: Cam
\storage(0, 1) parts %Parts                          ; var<storage, read>
\storage(0, 2, rw) grid %Grid                        ; var<storage, read_write>
\texture(1, 0) hist tex2d                            ; texture_2d<f32>
\texture(1, 1) clips tex2d_array                     ; texture_2d_array<f32>
\texture(1, 2) depth texdepth2d                      ; texture_depth_2d
\sampler(1, 3) lin sampler                           ; sampler
\image(2, 0, rgba16float) cache image2d_array        ; texture_storage_2d_array<rgba16float, write>
```

- Texture types: `tex2d tex2d_array tex3d texcube texdepth2d` (sampled f32), `itex2d utex2d` (integer, load only), and storage `image2d image2d_array image3d`, write-only, with the format as `\image`'s third argument: `rgba8unorm rgba16float rgba32float r32float r32uint rg32float`.
- Resources are used through their binding names. A shader function may also take a resource as a parameter (WGSL allows texture and sampler parameters); the argument must then be a binding name or a resource parameter, never a computed value.
- Group and binding pairs are unique across the program; a duplicate is an error.
- Shader code can't write a `\uniform` binding or a `\storage` binding without `rw`; a binding can't share its name with a global, a constant or another binding.
- On the CPU, uniform and storage buffers are globals of their declared types. Texture and
  image bindings are `%ShTexture` globals, with width, height, layer count, mip count, format and
  backing bytes. The bytes are tightly packed, layer by layer within each mip. A sampler binding
  is a `%ShSampler` global with nearest or linear filtering and clamp or repeat addressing.
  CPU sampling picks the nearest mip and filters cubemap faces separately. GPU sampling uses WebGPU
  conventions. `web.vibe` exposes texture upload, compute dispatch and asynchronous readback.

### The subset

The subset is what WGSL can express, minus what is left out for now. Anything left out can be added later without breaking programs.

A **shader function** is an entry, or any function called (directly or through other calls) from an entry. CPU code may call an entry and gets its IO struct back; shader code can't call one. The check runs after type checking, on every shader function, and reports the first violation per function with the call path: `shader 'fs' -> 'soil_eval' -> 'f': ...`.

Allowed:
- types: `f32 s32 u32 b`, the vector and matrix types, fixed arrays `[N]T` of allowed types, structs of allowed types, resource types (bindings and parameters only);
- `$`, `$~` (become `let`/`var`), `$$` constants: scalars, vectors, matrices and arrays of them, folded at compile time (the constant evaluator knows the constructors) and emitted as WGSL `const`;
- assignment and compound assignment, `?`/`:`, `*` while and counted loops, `*<`, `*>`, `^`, calls to other shader functions and to shader intrinsics, struct and array literals, indexing, fields, swizzles, casts between f32/s32/u32/b and the vector forms.

Rejected, each with its own message:
- recursion (any cycle among shader functions): `shader functions can't recurse ('a' -> 'b' -> 'a')`;
- heap and pointers: any pointer type, `&`, `'`, and any call to a function that isn't a shader function in its own right (heap.vibe and every other allocating or syscalling function fail this way): `shader code can't use pointers or the heap ('vpush' allocates)`;
- 64-bit and small integer types (`s64 u64 f64 s8 s16 u8 u16`), `%Str`, sum types and `??`, `!`, `%Res`/`%Opt`, function pointers, `~` defer, `\N` syscalls, `\\[..]` machine bytes, `@<` C calls, `\fmt \print \eprint`, `\embed`, SIMD types (`f32x4` ...), atomics and the other CPU intrinsics.

**Untyped literals in shader code.** Nothing changes: a literal with no use site still defaults to s64 (integers) or f64 (floats). In a shader function that default is then a rejected 64-bit type, so the check says how to fix it: `$ s = 0.5` gives `shader code has no f64: write '$ s f32 = 0.5'`, and `* i 0 4` gives `shader code has no s64: write '* i 0 s32(4)' or use an s32 bound`. Style rule (and what the examples do): every numeric `$`/`$~` in shader code has an explicit type.

**Arithmetic in shader functions** follows WGSL, on the CPU too, and differs from CPU code outside shaders (which keeps the rules in section 5, "Semantics worth stating"): **float to integer casts** truncate toward zero, then clamp to the target's range (s32: -2147483648 to 2147483647, u32: 0 to 4294967295); a NaN gives 0 on the CPU (WGSL leaves it undefined, so tests must not depend on it). Integer `e / 0` is `e` and `e % 0` is 0; s32 `MIN / -1` is MIN and `MIN % -1` is 0; shift counts are taken modulo 32 (`e2 & 31`); a runtime vector or matrix index is clamped to the last lane or column.

### Uniformity (derivatives)

WGSL requires derivatives and implicit-derivative sampling to be reached in uniform control flow. The check is conservative: it rejects what it can't prove.

- **Non-uniform values:** fragment inputs (`\loc`, `\position` and the other input marks), results of `\textureLoad`/`\textureSample*`, storage buffer reads, and anything computed from them through assignments and calls (a call's result is non-uniform if any argument is, or if the callee reads a non-uniform source). Uniform buffer reads, constants and literals are uniform.
- **Non-uniform control:** inside `?` or `*` whose condition is non-uniform; after any `^`, `*<`, `*>` or `\discard()` that sits under non-uniform control, until the end of the enclosing function (for `^` and `\discard()`) or loop (for `*<` and `*>`). Treating `\discard()` this way is stricter than WGSL (which demotes the invocation to a helper and keeps derivatives defined).
- A derivative or `\textureSample` under non-uniform control is an error, naming the condition: `\dpdx needs uniform control flow: the '?' at line 12 depends on 'o.uv' (fragment input)`.
- The check is interprocedural: a function that (directly or through calls) uses a derivative is marked, and calling it under non-uniform control is the same error, with the call path.
- `\textureSampleLevel` and `\textureLoad` have no derivative and are fine anywhere.

This may reject a few programs WGSL accepts. The message says what to change.

### Writing shaders

`\wgsl("path.vibe")` compiles a shader source file to a read-only `%Str` containing WGSL.
Like `\embed`, it resolves the path relative to the source file that uses it and works as a
local expression or a global initializer. The shader's includes use the host's `-I` folders.

- Parenthesise every mix of operators, conditions included: `? (x < 0.0) || (y > 1.0) {`. The error for a missing pair names the fix.
- No `?:` expression: use `\select(else_value, then_value, cond)`.
- Counted loops exclude the end: WGSL `for (var j = -1; j <= 1; j++)` is `* j -1 2`. The start is an integer literal (negative allowed) or a name; the end a single operand (a literal, a name, or a parenthesised expression, as section 4 says) of the same type.
- One statement per line: a WGSL expression continued on the next line with a leading `+` or `*` must be joined, or split through a named temporary.
- Drop WGSL suffixes (`1u`, `0.5f`): literals take the type of their use site.
- Out parameters are return values (there are no pointers in shader code); return a struct for several results.
- Give every numeric binding a type: `$ k f32 = 0.5`.

---

## 9. Generics

Types and functions may take type parameters. Each distinct set of type
arguments gets its own compiled copy, so generic code costs nothing at run
time.

```
%Vec<T> { p *T, n s64, cap s64 }

%| Opt<T> {
  |Some(T)
  |None
}

@ push<T> (w *%Vec<T>, x T) v {
  ...
  w.p[w.n] = x
  w.n += 1
}

@ last<T> (w *%Vec<T>) %Opt<T> {
  ? w.n == 0 {
    ^ %Opt|None                   ; type arguments come from the return type
  }
  ^ %Opt|Some(w.p[w.n - 1])
}

@! () s64 {
  $~ a %Vec<s64> = vnew()         ; T from the expected type
  push(&a, 10)                    ; T from the argument
  $~ f = vnew<f64>()              ; or stated outright
  ^ 0
}
```

Type arguments are inferred from the non-literal arguments and from the type
the context expects; a literal left to decide a parameter makes it `s64` or
`f64`. If that is not enough, write them: `f<s64>(...)`.
Inside a generic, `T(x)` is a cast to `T` and `#T` is its size. A generic
struct or sum literal may omit its arguments where the expected type
supplies them (`%Vec{ ... }`, `%Opt|None`).

---

## 10. Namespaces

```
<<"geom.vibe" g

$ p %g.Pt = %g.Pt{ x: 1, y: 2 }
pnl(g.area(p))
$ f @(%g.Pt) s64 = @g.norm
```

`<<"file" name` includes a file, and everything it includes, under a
namespace: its functions, types, globals and constants are reachable only as
`name.thing`. Inside the file nothing changes. Use it for your own modules,
and whenever a library's names collide with yours. A plain `<<"file"` shares
one flat namespace, which is how the standard library is normally used.

A program may declare a name the library already uses. The program's
definition is the one the program sees; the library keeps calling its own
version, so redefining `max` or `beq` changes nothing inside `std.vibe`.

---

## 11. Standard library

The library is written in VIBE. `<<"std.vibe"` pulls in the core and the
system layer; `<<"math.vibe"` is separate because floating point maths is
not wanted by every program. Functions you do not call are not emitted, so
including the library costs nothing.

**Where an include is found.** `<<"file.vibe"` is looked up in this order, and
the first file found wins: the folder of the file that holds the include; each
`-I <dir>` given to `vibec`, in the order given; each folder in the `VIBE_PATH`
environment variable (colon-separated), in order; then the standard library. A
file found in an include folder is library code, so a program's own declaration
of the same name replaces it, as for `std.vibe`. A missing include is an error
that lists the folders searched. Libraries outside the standard library are
used this way, for example `vibec -I ~/mylibs/lib`.

One name comes from the compiler rather than the library: `__sp` is the
stack pointer the kernel handed the process, and `argc`/`argv`/`envp` are
read from it. Everything else below is ordinary VIBE.

### Core (`std.vibe`)

| Name | Signature | Purpose |
|---|---|---|
| `ex` | `(c s64) v` | exit; a 0 becomes 1 when a print failed (see Printing) |
| `wr` | `(fd s64, p *u8, n s64) s64` | write |
| `rd` | `(fd s64, p *u8, n s64) s64` | read |
| `ps` | `(s %Str) v` | print a string |
| `pe` | `(s %Str) v` | print to stderr |
| `pc` | `(c u8) v` | print one byte |
| `nl` | `() v` | newline |
| `pn` | `(x s64) v` | print a signed decimal |
| `pnl` | `(x s64) v` | print a decimal and a newline |
| `px` | `(x u64) v` | print lowercase hex |
| `print_failed` | `() s64` | the first error of a print to standard output since the last call, 0 if there was none |
| `mm` | `(n s64) *u8` | map n bytes; 0 on failure |
| `mu` | `(p *u8, n s64) v` | unmap |
| `cp` | `(d *u8, s *u8, n s64) v` | copy bytes |
| `set` | `(d *u8, c u8, n s64) v` | fill bytes |
| `ln` | `(p *u8) s64` | length to NUL |
| `beq` | `(a *u8, b *u8, n s64) b` | compare bytes |
| `seq` | `(a %Str, b %Str) b` | compare strings |
| `abs` `min` `max` | `(s64 ...) s64` | integer helpers |
| `lock` `unlock` | `(l *s64) v` | spin lock; the s64 starts at 0 |
| `ssub` `sidx` `sfind` `sstarts` `sends` `strim` | string views | slice, search, trim; nothing is copied |
| `stok` | `(rest *%Str, sep u8, done *b) %Str` | next field up to `sep` |
| `sint` `sfloat` | `(s %Str)` | parse the integer / float at the start of s: optional sign, and for floats a point, `e` exponent, `inf`, `nan`; correctly rounded. No number reads as 0 |
| `sint_chk` `sfloat_chk` | `(s %Str)` `%Res<s64,s64>` `%Res<f64,s64>` | the whole of s, or `Err(NUM_EINVAL)` (not a number) / `Err(NUM_ERANGE)` (does not fit) |
| `uchars` `ulen` | UTF-8 | character count, bytes in a character |
| `%Res<T,E>` `%Opt<T>` | | see section 7 |
| `print` `println` `printi` `printiln` `eprint` `exit` `copy` `fill` `cstrlen` | | long names for `ps`, `ps`+`nl`, `pn`, `pnl`, `pe`, `ex`, `cp`, `set`, `ln` |

**Whole lines.** The text of one call goes to the kernel in one piece, its newline included, so programs that
print to one file at the same time do not mix inside a line. That holds for up to 4096 bytes of text and a
newline: a longer `println` sends its newline by itself, and a longer `pf` or `pfl` goes in pieces of 4096
bytes. A pipe keeps a line whole only up to 4096 bytes with its newline. `ps`, `pn` and `nl` one after the
other are three pieces.

**Printing.** A print function hands its text to the kernel before it returns; nothing is collected.
When the kernel takes only a part, or a signal comes in between, the rest follows; where the output is set
not to wait and is full, the call waits for room. `\print` and `\eprint` do the same. A socket whose own time
limit for sending is over counts as an error (11). `wr` is the bare system call and returns what the kernel
says.

The first error of a print function that writes to standard output is kept in the global `print_err`, as a
positive number (28: the disk is full, 9: the output is closed). `print_failed()` returns it and sets it
back to 0. Printing to stderr does not count, and neither does a reader that went away (`EPIPE`, which a
program sees only when it ignores the signal). `fork` clears it in the child; a bare `\57` does not, so such
a child starts with the error of its parent.

A program that ends with success, by a return from `@!` or by `ex`, while an error is kept ends with 1 in
place of 0, and with the line `error: not all output could be written` on stderr. Its own failing code stays
as it is. A program that calls `print_failed()` has taken the error back, and its code is its own. Only an
error that is already kept counts when a program ends: what another thread has not written by then is lost.
A bare `\231` or `\60` ends the program without the check.

### System (`sys.vibe`, included by `std.vibe`)

| Name | Signature | Purpose |
|---|---|---|
| `argc` | `() s64` | argument count |
| `arg` | `(i s64) %Str` | argument i |
| `argp` | `(i s64) *u8` | argument i as a C string |
| `env` | `(name %Str) %Str` | environment variable, empty if unset |
| `alloc` | `(n s64) *u8` | arena allocation; no free; thread-safe |
| `nat` | `(s %Str) s64` | decimal to integer; a number outside `s64` gives the nearest end, as with `sint` |
| `pf` `pfl` | `(x f64, dp s64) v` | print a float with dp decimals, the nearest to its exact value; `pfl` adds a newline |
| `fo` `fc` `fsz` | file descriptor calls | open, close, size |
| `fall` | `(path *u8) %Str` | read a file, a pipe or a file of `/proc` to its end; the null pointer when that fails |
| `now_ns` | `() s64` | monotonic nanoseconds |
| `nap` | `(ms s64) v` | sleep; a signal doesn't end it |
| `fork` `pid` `waitpid` | process control | concurrency is by process; `waitpid` gives the exit status, 128 + the signal for a child that a signal ended, or -1 |
| `exec` `pip` `dup2` | process plumbing | run programs, pipes, redirection |
| `srv` | `(port s64) s64` | bind and listen on a TCP port |
| `acc` | `(fd s64) s64` | accept a connection |
| `ip4` | `(a s64, b s64, c s64, d s64) u32` | IPv4 address a.b.c.d in network byte order |
| `sa4` | `(addr u32, port s64) %SockAddr` | socket address for an IPv4 address and port |
| `srv_at` | `(addr u32, port s64, backlog s64) s64` | listen on one IPv4 address; port 0 picks a free one |
| `sock_connect` | `(fd s64, addr u32, port s64) s64` | start a connect on a non-blocking socket: 0 when done, -115 while it runs |
| `sock_error` `sock_port` | `(fd s64) s64` | the pending error (SO_ERROR); the local port the socket is bound to |
| `SOCK_NONBLOCK` `SOCK_CLOEXEC` `SO_ERROR` `MSG_NOSIGNAL` | constants | socket flags and options, used by `net.vibe` |

### Heap and containers (`heap.vibe`, include it yourself)

| Name | Signature | Purpose |
|---|---|---|
| `new` | `(n s64) *u8` | allocate; thread-safe; 0 when there is no memory or n is negative |
| `del` | `(p *u8) v` | free; `del(0)` is a no-op |
| `renew` | `(p *u8, n s64) *u8` | resize, keeping contents |
| `%Buf` `bnew` `bpc` `bpb` `bps` `bpn` `bpu` `bpf` `bpx` `bstr` `bfree` | | growable byte buffer / string builder |
| `%Vec<T>` `vnew` `vpush` `vpop` `vlast` `vdel` `vreserve` `vfree` | | growable array (`w.p[i]` to index, `w.n` elements) |
| `%Map<V>` `mnew` `mset` `mget` `mref` `mhas` `mdel` `mfree` | | hash map from `%Str` to V (keys are not copied) |
| `%IMap<V>` `inew` `iset` `iget` `ihas` `idel` `ifree` | | hash map from `s64` to V |

All take the container by pointer, so `v.vpush(x)` and `m.mget("k", 0)`
read naturally.

### Threads (`thread.vibe`, include it yourself)

| Name | Signature | Purpose |
|---|---|---|
| `spawn` | `(f @(s64) v, arg s64) *%Thread` | run `f(arg)` on a new kernel thread with its own 1 MB stack |
| `join` | `(t *%Thread) v` | wait for it and release its stack |
| `%Lock` `acquire` `release` | `(l *%Lock) v` | a lock whose waiters sleep (futex); for anything but tiny sections |

Each thread stack has an inaccessible guard page below it, so an overflow
traps instead of corrupting memory.

Threads share all memory. Protect shared data with `lock`/`unlock`, or with
`\cas` / `\xadd`. Memory that another thread may change outside a lock must
be read and written with `\load` / `\store`; an optimiser may cache or reorder
plain accesses. A program that declares C functions should use the C
library's threads instead.

`<<"parallel.vibe"` provides `parallel_blocks(count, limit, context, @work)`.
The callback `@(s64, s64, s64) b` takes the context, block index and worker index.
A zero limit uses four workers on Linux and a limit of one uses the caller alone.
The caller counts toward the limit. The Wasm and web standard library selects the
serial implementation for the same include and call.

The call joins its workers before returning. Each block owns its result slot.
Keep all inputs read-only and keep context, results and worker scratch alive
through the call. Read or merge results in block order after a successful return.
A failed start leaves the queue to the caller and any workers that started.
A callback returning false lets the other blocks finish. The return value is zero
on success, the smallest failed block plus one on callback failure, or a negative
error for an invalid range or a worker that exited early. Discard partial results
after a failure.

### Maths (`math.vibe`, include it yourself)

| Name | Purpose |
|---|---|
| `M_PI` `M_TAU` `M_E` `M_LN2` | constants |
| `fabs` `floor` `ceil` `fmod` `fmin` `fmax` | rounding and comparison |
| `sqrt` `hypot` `pow` | roots and powers |
| `exp` `lg` `log10` | exponential and logarithms (`lg` is natural log) |
| `sin` `cos` `tan` | trigonometry |

`ln` in the core library is byte-string length; the natural logarithm is
`lg`. They are different functions with deliberately different names.

### Files and processes (`fs.vibe`, `proc.vibe`, include them yourself)

`fs.vibe` covers directories, stat, files, paths and temporary folders. `proc.vibe`
runs a program with its output captured and an optional timeout (`pspawn`, `run`). Exit code 126
means that the child could not be set up, for example because its folder is missing or no file
numbers are left, and 127 that the program could not be started.
`write_all`, `write_file`, `read_all` and `read_file` go on after a signal or a short count, and wait
where a file is set not to wait. A socket whose own time limit is over still gives Err(-11).

| Name | Signature | Purpose |
|---|---|---|
| `mtime_ns` | `(path %Str) %Res<s64, s64>` | modification time in nanoseconds since the epoch (fs.vibe) |
| `wait4` | `(pid s64, flags s64) %Res<%Waited, s64>` | reap a child, with its status and resource use; flags 1 (WNOHANG) returns at once with `done` 0 (proc.vibe) |

### Data and encodings (include them yourself)

| Module | Gives |
|---|---|
| `sha256.vibe` | SHA-256 digest, as bytes or 64 hex digits (`sha256`, `sha256_hex`, `hexenc`) |
| `base64.vibe` | RFC 4648 Base64 with `=` padding; decoding is strict and returns an Err on any bad input (`b64_enc`, `b64_dec`) |
| `json.vibe` | JSON (RFC 8259) parse, canonical output and JSON Lines; numbers keep their exact text (`jparse`, `jlines`, `jstr`, `jnum`, `jget`) |
| `inflate.vibe` | DEFLATE and zlib decoding with the Adler-32 check, at most 1 GiB of output or the limit you give (`inflate`, `zlib_inflate`, `inflate_max`, `zlib_inflate_max`, `adler32`) |
| `glob.vibe` | glob patterns: `gmatch` for strings, `glob_match` for paths, where `**` spans folders |
| `date.vibe` | UTC dates from Unix time, with a strftime subset for the layout (`date_iso`, `date_fmt`, `days_from_civil`) |
| `flags.vibe` | command-line options: bool and value options, `--name=V`, usage text (`fl_new`, `fl_bool`, `fl_val`, `fl_parse`, `fl_argv`) |

### Network and jobs (include them yourself)

| Module | Gives |
|---|---|
| `net.vibe` | TCP with timeouts, and a buffered connection (`tcp_dial`, `tcp_listen`, `conn_dial`, `conn_line`); needs Linux |
| `http.vibe` | HTTP/1.1 client, whole or streamed, and a one-request server with chunked replies (`http_get`, `http_post`, `http_req`, `http_reply`), with limits for time and size; `hdr_add` appends a header whose value comes from somewhere else and refuses one that would start a new line; includes net.vibe |
| `sse.vibe` | Server-Sent Events: an incremental parser and the writer (`sse_feed`, `sse_stream`, `sse_event`); includes http.vibe |
| `jobs.vibe` | run many programs, at most N at a time, and collect each result in job order (`jobs_run`); needs Linux 5.3 or later |
| `ws.vibe` | WebSocket client with its own SHA-1 (`ws_dial`, `ws_send`, `ws_recv`); needs Linux, includes http.vibe |
| `cdp.vibe` | Chrome DevTools driver: a headless Chrome, its pages, eval, input and screenshots (`cdp_open`, `cdp_new_page`, `cdp_eval`, `cdp_shot`, `cdp_close`); needs Linux, includes ws.vibe, json.vibe, fs.vibe and proc.vibe |

---

## 12. Using the compiler

```
vibec prog.vibe -o prog     compile to a static executable
vibec prog.vibe --run       compile and run
vibec prog.vibe --ir        print the mid-level IR
vibec prog.vibe -O0 ...     no optimisation, no register allocation
vibec prog.vibe --backend=c build through gcc or clang -O3
vibec prog.vibe --target=wasm    WebAssembly module (the -o path, or prog.wasm)
vibec prog.vibe --target=web     browser page in a folder: index.html, the module, the host
vibec prog.vibe --target=web --single-file   one index.html with all of it inside
vibec prog.vibe --emit-c    print the generated C
vibec shaders.vibe --emit-wgsl  write WGSL to stdout (or to the -o path)
vibec prog.vibe --check     trap, with file:line, on a bad array index or
                            a division by zero
vibec prog.vibe --json      report errors as JSON on stdout
vibec prog.vibe -s          strip the symbol table
python3 tools/restyle.py f.vibe   rewrite a file in the economical style
```

Native binaries carry an ELF symbol table, so `gdb`, `perf` and `objdump`
name VIBE functions; `-s` drops it (a stripped hello world is about 700
bytes). Small functions are inlined by the optimiser, so at `-O` their
symbols may be absent; build with `-O0` to break on any function.

**Two backends, one language.** The native backend is built into the
self-hosted `vibec` binary and is the default: builds are fast and the
binaries are tiny, with no external toolchain. `--backend=c` prints the same
program as freestanding C and compiles it with `-O3`; the result is still a
static executable with no libc, and it runs as fast as the equivalent C. Set
`VIBE_CC` to choose the C compiler and `VIBE_CFLAGS` to add flags (for example
`-march=native`). Develop with the native backend, ship with the C backend.

Errors are reported one per function, all in one run, as
`file:line:col: message`.

The output is a static ELF64 executable that runs on Linux x86-64 with no
shared libraries. `-O0` compiles through a separate path where every value
lives in memory; it exists so any program can be run two ways and compared.

**Limits.** There is no fixed number of levels for nesting (brackets, blocks,
types) or for the length of a chain such as `a + b + ...`. The compiler goes as
deep as the stack the system gives it, and then stops with `nested too deep`.
On Linux that is the stack limit (`ulimit -s`, usually 8 MB), so raising it takes
you further; on Windows and macOS it is at most 8 MB.

---

## 13. Grammar

```
unit     := decl*
decl     := include | fn | extern | struct | sum | global
include  := '<<' STRING IDENT? NL
fn       := ('@' IDENT tparams? | '@!') '(' params? ')' type block NL
extern   := '@<' STRING IDENT '(' (IDENT? type (',' IDENT? type)*)? (',' '...')? ')' type NL
params   := IDENT type (',' IDENT type)*
tparams  := '<' IDENT (',' IDENT)* '>'
targs    := '<' type (',' type)* '>'
struct   := '%' IDENT tparams? '{' (IDENT type ','?)* '}' NL
sum      := '%|' IDENT tparams? '{' ('|' IDENT ('(' type (',' type)* ')')? ','?)* '}' NL
global   := ('$' | '$~' | '$$') IDENT type ('=' expr)? NL

name     := IDENT ('.' IDENT)?                    -- ns.name
type     := 's8'|'s16'|'s32'|'s64'|'u8'|'u16'|'u32'|'u64'
          | 'f32'|'f64'|'b'|'v' | IDENT           -- IDENT: a type parameter
          | '*' type | '[' (INT|IDENT) ']' type | '%' name targs?
          | '@' '(' (type (',' type)*)? ')' type

block    := '{' NL stmt* '}'
stmt     := ('$'|'$~') IDENT (type)? ('=' expr)? NL
          | expr ('=' | '+=' | '-=' | '*=' | '/=' | '%=' | '&=' | '|='
                  | '^=' | '<<=' | '>>=') expr NL
          | '^' expr? NL
          | '?' expr block (NL* ':' (block | stmt))? NL
          | '*' expr block NL
          | '*' IDENT (INT|IDENT) unary block NL  -- counted loop
          | '*<' NL | '*>' NL
          | '~' stmt                              -- defer
          | '??' expr '{' NL arm* '}' NL
          | '\\\\' '[' INT (',' INT)* ']' NL
          | expr NL
arm      := '|' (IDENT ('(' IDENT (',' IDENT)* ')')? | '_') block

expr     := unary (binop unary)*        -- one distinct operator per level
unary    := ('-'|'!'|'~') unary | '&' unary | '#' type | postfix
postfix  := primary ("'" | '.' IDENT | '[' expr ']' | targs? '(' args? ')')*
primary  := INT | FLOAT | STRING | BYTE | IDENT
          | '(' expr ')'
          | '[' expr (',' expr)* ']'
          | '\\' INT '(' args? ')'                 -- syscall
          | '\\' IDENT '(' args? ')'               -- intrinsic
          | '%' name targs? '{' (IDENT ':' expr ','?)* '}'
          | '%' name targs? '|' IDENT ('(' args? ')')?
          | '@' name
          | prim_type '(' expr ')' | '*' type '(' expr ')'
```

`*<` and `*>` are tokens only at the start of a statement, so `(a*<b)` is a
multiply and a compare. A statement that begins `*T(` with `T` a type is a
store through a cast pointer (`*s64(p)' = 5`), not a loop.

### Shader additions

The productions below are added for shaders (section 8). They are Vibe-only: the Python stage 0 compiler does not parse them.

```
decl        += entry_fn | binding
entry_fn     = "@\" stage IDENT "(" [ eparam { "," eparam } ] ")" ret_type [ mark ] block
stage        = "vertex" | "fragment" | "compute" "(" const "," const "," const ")"
eparam       = IDENT type [ mark ]
binding      = "\" bkind "(" INT "," INT [ "," IDENT ] ")" IDENT type
bkind        = "uniform" | "storage" | "texture" | "sampler" | "image"
field        = IDENT type [ mark ]                    ; inside % struct declarations
mark         = "\" IDENT [ "(" mark_arg { "," mark_arg } ")" ]   ; \loc(0, flat), \position
type        += "vec2" | ... | "mat4" | "tex2d" | ... | "image3d" | "sampler"
cast         = PRIM "(" expr { "," expr } ")"          ; several args only for vector/matrix types
field_access = expr "." IDENT                          ; a swizzle when expr is a vector
intrinsic   += "\" IDENT [ "<" type ">" ] "(" [ args ] ")"   ; type argument: \bitcast<u32>(x)
expr        += "\wgsl" "(" string_literal ")"
```

- Undefined names above: `PRIM` is SPEC's `prim_type` plus the new vector, matrix and resource names; `INT` an integer literal; `const` an integer literal or a `$$` name; `mark_arg` an integer literal or one of the names `flat`, `noperspective`.
- `\discard()`, like every intrinsic call, takes parentheses. Marks are the one place a `\name` appears without parentheses (`\position`), and only after a type in a field, entry parameter or entry return.
- `v` and `b` stay usable as variable names (they are only reserved before `(`, as today).

---

## 14. Calling convention and layout

* Scalar arguments go in `rdi, rsi, rdx, rcx, r8, r9`; floats in `xmm0`
  upward; the result is in `rax` or `xmm0`.
* Aggregates are passed by value: the caller makes a copy and passes its
  address. An aggregate return is written through a hidden first argument.
* The binary has two segments: read+execute for code and constants,
  read+write for globals. There is no interpreter and no dynamic section.

---

## 15. What v0.4 does not have

Stated plainly so nothing is inferred that is not there:

- **Language:** no slice type (a pointer plus a length is passed by hand;
  `%Str` is the only built-in view, and `%Vec<T>` is a library type), no
  closures (function pointers do not capture; pass a context pointer), no
  traits or interfaces, no overloading, no compile-time execution
  (`$$` constants only), no exceptions (return a sum type and match on it),
  no garbage collector. `x.f(a)` is call sugar for `f(x, a)`, not a method
  attached to a type.
- **Tooling:** no debug info beyond the ELF symbol table (no DWARF, so no
  source lines in `gdb`), no code formatter (`tools/restyle.py` only applies
  provably equivalent simplifications), no package manager, no language
  server.
- **Targets:** the native backend makes x86-64 programs for Linux, Windows
  and macOS, and arm64 programs for Macs with an Apple chip. Without
  `--target` they are for the system `vibec` runs on. On Windows and macOS
  `\N(...)` calls the standard library's own version of the
  Linux call; one it does not have returns -38 (ENOSYS). Windows has no
  `fork`. 256-bit vectors need `--backend=c`, which makes Linux programs and
  needs gcc or clang. Raw machine bytes (`\\[...]`) are x86-64 code, so they are
  a compile error for Apple chips. The old Python compiler
  (`bootstrap/stage0/vibec0`) is a test tool and not Vibe.
- **WebAssembly (`--target=wasm`, `--target=web`):** threads are not there:
  `\clone`, and so `spawn` and `join`, are compile errors. Raw machine bytes
  (`\\[...]`) and variadic C calls are compile errors. The atomics `\cas`,
  `\xadd`, `\load`, `\store` and `\pause` are plain single-threaded operations.
  System calls: `write`, `exit`, `read` (stdin in Node, end of file in the
  browser), `getpid` (1), `nanosleep` (Node only) and `mm` (memory) work. `fork`,
  `exec`, file open and sockets, and any other call, return -38 (ENOSYS) and
  print one warning to the console.
- **Numbers:** `u64`-to-float conversion is exact only below 2^63. Bounds
  and division by zero are checked only under `--check`.

Memory safety is the programmer's job, exactly as in C. What the compiler
does check: every type, every literal's range, every match's exhaustiveness,
every mutation against an immutable binding, every path's return, and every
ambiguous expression.

### Writing VIBE economically

The shortest correct form is the intended one: leave out parentheses a level
does not need, let bindings infer their type (`$~ i = 0`), count with
`* i 0 n { }`, update with `+=`, and clean up with `~`.

---

## 16. A complete program

```
; count primes below a limit and print the total
<<"std.vibe"

$$ LIMIT s64 = 1000000

@ count (n s64) s64 {
  $ p *u8 = mm(n + 1)
  ? p == *u8(0) {
    ^ -1
  }
  ~ mu(p, n + 1)
  $~ c = 0
  * i 2 (n + 1) {
    ? p[i] == 0 {
      c += 1
      $~ j = i * i
      * j <= n {
        p[j] = 1
        j += i
      }
    }
  }
  ^ c
}

@! () s64 {
  ps("primes below ")
  pn(LIMIT)
  ps(": ")
  pnl(count(LIMIT))
  ^ 0
}
```
