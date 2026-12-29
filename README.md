# VIBE

VIBE is a small programming language that uses symbols where other languages use words like `if`, `for` and `return`. It turns your code into tiny, fast Linux programs, and it doesn't need another compiler (the tool that turns code into a program) to do it. The VIBE compiler, `vibec`, is written in VIBE.

VIBE was designed for AI models to write, which is why it uses short symbols and strict rules. People can read and write it too.

You might like it if you enjoy working close to the machine, or want a single small file you can copy to another Linux PC and run.

It's a poor choice if you need Windows or Mac programs, or want the language to manage memory for you. See [what doesn't work yet](#what-doesnt-work-yet).

## Hello, world

Save this as `hello.vibe`:

```text
<<"std.vibe"
<<"heap.vibe"

@! () s64 {
  \print("hello, world\n")
  ^ 0
}
```

Line by line:

- `<<"std.vibe"` and `<<"heap.vibe"` bring in two parts of the standard library, the ready-made code that comes with VIBE. `\print` needs both.
- `@! () s64 {` is where the program starts. `s64` says it hands back a whole number when it finishes.
- `\print(...)` prints the text. `\n` ends the line.
- `^ 0` returns 0, which tells Linux that all went well.

Once you've [installed VIBE](#install), build and run it from the `vibe` folder:

```sh
./vibec hello.vibe -o hello
./hello
# hello, world
```

## Adding up numbers

This one adds the numbers you type after its name. Save it as `total.vibe`:

```text
<<"std.vibe"
<<"heap.vibe"

@! () s64 {
  $~ sum = 0.0
  * i 1 argc() {
    ?? sfloat_chk(arg(i)) {
      |Ok(x) {
        sum += x
      }
      |Err(code) {
        \eprint("not a number: {}\n", arg(i))
        ^ 1
      }
    }
  }
  \print("{} numbers, total {.3}\n", argc() - 1, sum)
  ^ 0
}
```

```sh
./vibec total.vibe -o total
./total 19.99 5 1e-3
# 3 numbers, total 24.991

./total 19.99 oops
# not a number: oops
```

The new parts:

- `$~ sum = 0.0` makes a value called `sum` that can change. A plain `$` makes one that can't.
- `* i 1 argc()` is a loop. `i` starts at 1 and stops before `argc()`, the count of words on the command line. The program's own name is word 0.
- `?? sfloat_chk(arg(i))` reads word `i` as a number and then asks how it went. You have to handle both answers, or it won't build.
- `|Ok(x)` runs when it worked. `x` is the number.
- `|Err(code)` runs when it didn't. `\eprint` prints to the error output, and `^ 1` stops the program and reports a failure.
- `{}` in the text is a slot for a value. `{.3}` shows three digits after the point.

VIBE is strict on purpose. `1 + 2 * 3` won't build until you write `1 + (2 * 3)`, and it won't mix different kinds of numbers unless you convert one yourself.

## Install

You need Linux on a 64-bit Intel or AMD processor (x86-64), and `git`.

```sh
git clone https://github.com/hanos1987/vibe
cd vibe
./vibec --version
```

The first run builds the compiler, which then builds itself again to check that the result matches. It starts from a ready-built copy that's included in the download.

To use it from anywhere, run `./install.sh`. It copies VIBE into `~/.local`.

## What else it can do

VIBE can build for web browsers and write shaders (small programs that run on a graphics card). Its library covers files, networking, JSON, threads and more. The [examples](examples) folder has a word counter, a tiny web server and a snake game. [SPEC.md](SPEC.md) describes the whole language and the build options.

## Speed and size

Here's how long four test programs take in VIBE and in C. Lower is better. Each time is the best of seven runs on one Linux PC. `gcc` is a common C compiler (version 13.3.0 here), and `--backend=c` makes VIBE turn your program into C first and then use it.

| Test | VIBE | VIBE `--backend=c` | C (`gcc -O2`) |
|---|---:|---:|---:|
| `fib(35)` | 0.031 s | 0.012 s | 0.016 s |
| `sieve 10M` | 0.020 s | 0.016 s | 0.016 s |
| `matmul 400` | 0.036 s | 0.037 s | 0.035 s |
| `mandel 900²` | 0.042 s | 0.039 s | 0.040 s |

C is faster than plain VIBE in all four. On `fib` it takes about half the time. The other three are closer.

The next table shows how big a program is when all it does is print one line. This VIBE version skips the library and asks Linux to print the text. The C version has its library packed inside, so both run on their own.

| Build | Size in bytes |
|---|---:|
| VIBE | 912 |
| VIBE, debugging names removed (`-s`) | 321 |
| C (`gcc -O2 -static`) | 785,336 |

## What doesn't work yet

These are weak spots. They're being worked on and are planned to get better.

- Native programs only run on Linux on x86-64. There's nothing for ARM, macOS or Windows yet.
- Plain VIBE is slower than C in the tests above.
- There's no package manager or editor plugin, and debuggers can't show you the source line.
- Browser builds can't use threads, files, other programs or network sockets.
- There's an older Python version of the compiler (without shaders) for Windows, but its installer hasn't been tested. You can also use a Linux virtual machine, or WSL on Windows.

Some things work differently from many languages:

- You manage memory yourself, as in C. There's no automatic cleanup, and mistakes such as reading past the end of a list are only caught if you build with `--check`.
- There are no closures (functions that remember nearby values), traits or interfaces, or exceptions.

## Tests

With Python 3 installed, this runs the main tests:

```sh
python3 tests/run.py
```

## License

MIT. See [LICENSE](LICENSE).
