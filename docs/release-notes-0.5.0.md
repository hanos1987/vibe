# VIBE 0.5.0

This version makes programs faster and fixes twelve faults in the last version on GitHub (December 29, 2026). A few of the fixes can change what an existing program does, so read "What can break" before you update.

## How to update

```sh
git pull
rm -r bin
./vibec --version
```

The last line should print `vibec 0.5.0`. If you used `install.sh`, run it again.

## Speed and size

Of 18 test programs, 16 run faster than with the December 29 version, and two take the same time. The biggest changes, in processor time on one PC:

| Program | December 29 | 0.5.0 | C (`gcc` 16.2, `-O2`) |
|---|---:|---:|---:|
| `life` | 2.47 s | 0.58 s | 0.35 s |
| `collatz` | 0.72 s | 0.22 s | 0.10 s |
| `fib` | 0.033 s | 0.017 s | 0.016 s |
| `edit` | 0.47 s | 0.26 s | 0.25 s |
| `words` | 0.66 s | 0.41 s | 0.38 s |

On all 18, VIBE 0.5.0 takes 8% more processor time on average than the same programs in C built with `gcc` 16.2 at `-O2`, and 20% more than at `-O3`. With `gcc` 13.3 it's about 3% and 14%. The averages are geometric means, measured on one x86-64 Linux PC with default x86-64 settings. Results vary a lot: on some programs VIBE is level or ahead, and on the worst one it takes 4 times as long as C at `-O3`. Some of the compiler's optimizations came from looking at these same programs, so yours may do worse.

`collatz`, `life`, `nbody` and `trees` are still more than 10% slower than C with `gcc` 16.2 at `-O2`.

The smallest program that prints a line went from 302 to 174 bytes (with `-s`). Compiling the compiler takes 2.3 seconds, down from 2.6.

## Faults that are fixed

All of these were in the December 29 version too.

- If a variable or parameter held a function and had the same name as another function, a call by that name ran the other function. It now runs the one the variable holds. This also hit the library: a program with its own function called `work` could have it run by `parallel_blocks` in place of the one it passed.
- `alloc` could give two threads the same memory.
- A list, buffer or map that ran out of memory carried on and could write over the program's own data. The program now prints `out of memory` and exits with code 1.
- `%OMap` and `%SMap` could loop forever after keys were deleted.
- `floor`, `ceil` and `fmod` were wrong for very large numbers, and `lg` of infinity never finished.
- `pow` was slightly off with whole numbers: `pow(5.0, 3.0)` gave 124.99999999999994, so `s64(pow(5.0, 3.0))` was 124. A whole number to a whole power now gives the closest `f64` to the exact answer, for negative bases and exponents too. A result that is too large is infinity, where it was 1e308.
- `new` never finished when asked for an impossibly large size.
- `jobs_run` never came back if none of its programs could be started.
- Functions with nine or more float-vector parameters got damaged values.
- `-v` on a float vector lost the sign of zero and of NaN.
- Global variables could sit at uneven addresses, which made shared counters slow and broke some Linux calls.
- A function named `start` could crash the program, because it shared its jump labels with the main program.

## What can break

- **Calls through a variable that shares a function's name** now go to the function in the variable. If a program has a function and a global function pointer with the same name, calling it is a compile error. Rename one of them.
- **Strings and embedded files** no longer start at an address that divides by 8. If you read a string's bytes as an `s64` through a pointer, that still works on x86-64, but don't count on the low bits of the address being zero.
- **`@!` is now the first code that runs**, with no start-up function before it. This matters only if you look at the program with a debugger or `objdump`.
- **`\print`, `\fmt` and `==` on strings** always use the library's own functions, even if your program has one with the same name.
- **`pow` with whole numbers** gives slightly different results, now exactly rounded, and infinity in place of 1e308 when the answer is too large.
- **`VIBE_LIB` must name a folder.** If it doesn't, the compiler stops with exit code 2.

## Known issues

These are in the December 29 version too. They're next on the list.

- **Printing to a full disk looks like success.** If standard output can't be written, `ps`, `pn`, `pnl` and `\print` drop the text and report nothing, and the program can still exit with 0. Where the output matters, use `wr(1, s.p, s.n)` and check that it returns `s.n`, or use `write_file`, which returns an error.
- **`waitpid` hides a crash.** It returns 0, the code for success, when the child was killed or crashed. `run` reports the signal in `sig`, so use it where that matters.
- **`fall` can't read a pipe**, such as `/dev/stdin`. It returns an empty text, as it does for a missing file. `read_all(0)` from `fs.vibe` reads standard input to the end.
- **`new` with a negative size** returns a small block instead of a null pointer. Check any size that comes from input first.
- **Large input from strangers:** `inflate` and HTTP bodies have no size limit, and library code outside `heap.vibe` and `coll.vibe` doesn't check whether it got memory. Limit the size yourself before you pass the data on.
- **HTTP and servers you don't trust:** the time limit you pass counts for each step, not for the whole call, so a server that sends a byte now and then can hold `http_get` open. A broken `Content-Length` in a reply is accepted, and the body is then empty or wrong. The path and headers you pass are sent as they are, so remove line breaks from anything a user typed.
- **Programs that run for a long time:** memory from `alloc` is never given back, and the file, process, job and HTTP functions use it. A million calls of `exists` keep 61 MB.
- **File patterns with many `**`** in one pattern can take very long to match.
- **`fmod` with fractions** can give 0 in place of a remainder close to the divisor: `fmod(1.0, 0.1)` gives 0, and C gives 0.09999999999999995.
- **The last printed digit of a decimal number** can be off by one. `{.0}` prints 4503599627370497.0 as 4503599627370498, and `{.17}` prints 0.1 as 0.10000000000000000.
- **`nat` of a number above 9223372036854775807** comes out negative.
- **`log10` can land just below a whole number.** `log10(1000.0)` is a little under 3, so `s64(log10(1000.0))` is 2, and `s64(log10(100.0))` is 1. To count digits, divide by 10 in a loop.
- **Trigonometry on large numbers:** `sin`, `cos` and `tan` are off by about 0.0000001 near 10,000,000,000 and mean nothing from about 1,000,000,000,000,000 on. Bring angles into range first.
- **Edge cases in `math.vibe`:** `exp` above 709 gives 1e308, `lg` of 0 or less gives -1e308, `fmod(x, 0)` gives 0, `pow(0, y)` gives 0 when `y` is a negative fraction, `pow` with a fraction can miss the last digits (`pow(2.5, 2.0)` gives 6.250000000000001), `pow` of a negative number with a fractional exponent ignores the fraction, and `hypot` overflows for very large sides.
- **Some mistakes aren't reported:** two parameters with the same name compile without an error, and `$ x u8 = -1` stores 255.
- **`--backend=c` with `gcc` 13** can print a different result from the native build in rare programs with `f64` or `f32` math in loops, about 1 in 700 random ones. The cases traced so far are faults in `gcc`'s optimizer. Use the native build where the last digits matter.
- **`--backend=c` needs `gcc`.** With `VIBE_CC=clang`, clang stops at an option it doesn't know.
- **Dividing by zero** when the result isn't used stops a program built with `-O0`, but not one built at the default level.
