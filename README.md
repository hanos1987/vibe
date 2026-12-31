# VIBE

VIBE is a small programming language that uses symbols where other languages use words like `if`, `for` and `return`. It turns your code into tiny, fast programs for Linux, Windows and Mac, and it doesn't need another compiler (the tool that turns code into a program) to do it. The VIBE compiler, `vibec`, is written in VIBE.

VIBE was designed for AI models to write, which is why it uses short symbols and strict rules. People can read and write it too.

You might like it if you enjoy working close to the machine, or want a single small file you can copy to another computer of the same kind and run.

It's a poor choice if you want the language to manage memory for you. See [what doesn't work yet](#what-doesnt-work-yet).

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
- `^ 0` returns 0, which tells the system that all went well.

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

### Windows and Mac

Get the compiler from the [newest release](https://github.com/hanos1987/vibe/releases/latest). That page has the steps, and says what to do when your computer warns about an unknown program.

On a Mac, the commands on this page work as they are. On Windows, type them in Command Prompt like this, in the `vibe` folder:

```bat
bin\vibec.exe hello.vibe
hello.exe
```

On Windows a script can set it up for you. Open PowerShell and type:

```powershell
irm https://raw.githubusercontent.com/hanos1987/vibe/master/install.ps1 | iex
```

It gets the compiler from the release, checks it, and puts VIBE in `%LOCALAPPDATA%\Programs\vibe`. It doesn't need administrator rights. You can read [install.ps1](install.ps1) first.

To get a new version, type the same line again. The new `vibelang` folder takes the place of the old one, so keep files of your own somewhere else. If you set VIBE up by hand, on Windows or on a Mac, rename the old `vibe` folder first, for example to `vibe-old`, and set up the new one beside it. Don't unpack it over the old one. To go back, use the old folder again.

If Windows says that Smart App Control blocked it, use VIBE inside Ubuntu on Windows (WSL):

1. Open the Start menu, type `PowerShell`, right-click it and choose **Run as administrator**. Type `wsl --install -d Ubuntu`, and restart the computer when it asks.
2. Open **Ubuntu** from the Start menu. The first time, it asks you to make up a user name and a password.
3. In the Ubuntu window, follow the Linux steps below.

### Linux

You need Linux on a 64-bit Intel or AMD processor (x86-64), and `git`.

```sh
git clone https://github.com/hanos1987/vibe
cd vibe
./vibec --version
```

The first run builds the compiler, which then builds itself again to check that the result matches. It starts from a ready-built copy that's included in the download.

To use it from anywhere, run `./install.sh`. It copies VIBE into `~/.local`.

If you already have VIBE, get the new version like this. The `bin` folder holds the compiler that was built the first time, so it has to go before a new one is built:

```sh
git pull
rm -r bin
./vibec --version
```

If you used `install.sh`, run it again afterwards.

The [release notes for 0.5.0](docs/release-notes-0.5.0.md) say what is new, what can break an existing program and which faults are known.

## What else it can do

VIBE can build for web browsers and write shaders (small programs that run on a graphics card). Its library covers files, networking, JSON, threads and more. The [examples](examples) folder has a word counter, a tiny web server and a snake game. [SPEC.md](SPEC.md) describes the whole language and the build options.

## Speed and size

Here's how long four test programs take in VIBE and in C. Lower is better. Each time is the best of seven runs on one Linux PC. `gcc` is a common C compiler (version 13.3.0 here), and `--backend=c` makes VIBE turn your program into C first and then use it.

| Test | VIBE | VIBE `--backend=c` | C (`gcc -O2`) |
|---|---:|---:|---:|
| `fib(35)` | 0.015 s | 0.012 s | 0.017 s |
| `sieve 10M` | 0.016 s | 0.016 s | 0.017 s |
| `matmul 400` | 0.033 s | 0.035 s | 0.034 s |
| `mandel 900²` | 0.038 s | 0.039 s | 0.038 s |

Plain VIBE takes about as long as C in these four, but over more programs C is ahead. On 18 small test programs (these four and the 14 in [bench/fresh](bench/fresh)), VIBE 0.5.0 takes 8% more processor time on average than the same programs in C built with `gcc` 16.2 at `-O2`, and 20% more than at `-O3`. With `gcc` 13.3 it's about 3% and 14%. The averages are geometric means, measured on one x86-64 Linux PC with default x86-64 settings. Results vary a lot: on some programs VIBE is level or ahead, and on the worst one it takes 4 times as long as C at `-O3`. Some of the compiler's optimizations came from looking at these same programs, so yours may do worse.

The next table shows how big a program is when all it does is print one line. This VIBE version skips the library and asks Linux to print the text. The C version has its library packed inside, so both run on their own.

| Build | Size in bytes |
|---|---:|
| VIBE | 760 |
| VIBE, debugging names removed (`-s`) | 174 |
| C (`gcc -O2 -static`) | 785,328 |

## What doesn't work yet

These are weak spots. They're being worked on and are planned to get better.

- Native programs are for x86-64 processors (from about 2013 or newer), and for Macs with an Apple chip. There's nothing for Linux or Windows on ARM yet.
- Windows can't split a running program in two (`fork`), so programs that do that don't work there.
- Some programs are a lot slower than in C. The two worst ones measured, both in [bench/fresh](bench/fresh), are `collatz`, which takes 2.2 times as long as C with `gcc` 16.2 at `-O2`, and `life`, which takes 1.6 times as long, or 4 times as long as C at `-O3`.
- There's no package manager or editor plugin, and debuggers can't show you the source line.
- Browser builds can't use threads, files, other programs or network sockets.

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
