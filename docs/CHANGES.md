# Changes

What is different for a program that worked with the version before. Anything not listed gives the same results as before.

## 0.6.0: read this first if you build as root

- `vibec prog.vibe -o /dev/null`, run as root, changed the mode of `/dev/null` to 755. After that no normal user could write to it, and many
  programs failed. All versions up to 0.5.0 do this, to any device or pipe that `-o` names. If it happened to you, this puts it right:
  `sudo chmod 666 /dev/null`. Now the mode is only set on a regular file.
- The compiler checks that its library has its own version, and stops with one line that says what to do when it hasn't. A `vibec` copied out of its folder used to
  take the library of whatever Vibe was in `/opt/vibe`, and a program built that way could crash. That folder is no longer looked at.
  To move the compiler, copy the whole folder, or set `VIBE_LIB` to the `vibelang/stdlib` of the same version.
- A built program gets the permissions your umask allows, as with cc. It was always 755. With umask 077 it is now 700, for you alone.
- `install.sh` replaces a link at `~/.local/bin/vibec`. It used to write into the file that the link points to.

## 0.6.1: maths

These results change. All other answers of `math.vibe` keep every bit, sin, cos and tan too.

- `log10` of a power of ten is exactly that whole number, so `floor(log10(x))` counts digits. `log10(1000.0)` was a hair below 3.
- `lg` from 0.75 to 1 has all its digits; just below 1 it had only a few right ones. `log10` of such numbers and `pow` of a fraction from 0.75 to 1
  to a fraction change with it, in their last digits. A program that works on with such a value, a simulation for example, can drift from its old numbers.
- `fmod` is exact: `fmod(1.0, 0.1)` is 0.09999999999999995 (was 0.0). `fmod(x, 0.0)` is NaN (was 0), and a zero has the sign of x. `fmod_far` is gone, `fmod` does it.
- `exp` above 709.78 is an infinity (was 1e308 from 709 on), and its answers below 2^-1022 are rounded once.
- `lg(0.0)` is minus infinity and `lg` of a negative number NaN (both were -1e308).
- `pow` of 0 to a negative fraction is an infinity (was 0), of a negative number to a fraction NaN, and `pow(1.0, NaN)` is 1.
- `hypot` no longer overflows, or drops to 0, when only the squares don't fit.
- Still open: `floor(-0.0)` and `ceil(-0.5)` give 0.0, where C gives -0.0. You only see it in `1.0 / x` and when it's printed.

## 0.6.1: failed prints

- A program that ends with 0 although some of its output could not be written now ends with 1, and prints
  `error: not all output could be written` on stderr. A full disk is the usual reason: `./prog > file` used to report success with half a file.
  It makes no difference whether the program returns 0 from `@!` or calls `ex(0)`. A failing code of its own stays as it is.
- To decide yourself, call `print_failed()`. It gives the error number (28: the disk is full), or 0, and after that the exit code is yours.
- Nothing changes when the reader goes away, as in `./prog | head`, and printing to stderr doesn't count.
- `\print` and `\eprint` carry on after a write that took only part of the text, like the other print functions.
- A program that prints text or whole numbers is about 550 bytes larger than with 0.5.0: the smallest hello has 1320 bytes, it had 760.
  That includes the two changes below that keep a print whole. One that doesn't print stays as it was. In a browser or in Node nothing is checked,
  because the page takes all the text.

## 0.6.1: printing and reading numbers

- A printed float is the decimal nearest to its stored value, in `\print`, `\fmt`, `bpf`, `pf` and `pfl`, with any number of decimals.
  `{.1}` of 0.95 is now 0.9, because the stored number is a little below 0.95; it was 1.0. A half goes away from 0 everywhere:
  `{.2}` of 0.375 is 0.38, and `bpf` gave 0.37. `{.20}` gives 20 decimals; it stopped at 17 without saying so. From 10^18 on, where `\print`
  uses an exponent, the digits are exact too. A program that prints a float with `\print` is about 1800 bytes larger than with 0.5.0.
- A print goes on when the kernel takes only a part of the text or a signal comes first, and it waits for room where the output is set not to
  wait. The rest of the text used to be lost.
- One print is one piece for the kernel, with its sign and its newline, up to 4096 bytes of text. So programs that print to one file or one
  pipe no longer end up inside each other's lines. `println`, `pnl` and `pfl` used to write the newline apart, and `pf` every decimal by
  itself. `pnl` takes about half the time.
- `nat` of a number that doesn't fit gives the largest or the smallest `s64`. It wrapped around to some other number.

## 0.6.1: when the system says no

- `waitpid` gives 128 + the signal for a child that a signal ended, as a shell does: 137 after a kill, 139 after a crash. It gave 0, as for
  a child that did well. A signal that comes while it waits no longer makes it return -1; it waits on.
- `run` and `pspawn` keep their time limit when signals come. A signal just after the limit gave Err(-4), the output was lost and
  the stopped program stayed behind as a zombie.
- `jobs_run` reaps every job it has to kill when `poll` fails, whatever signals come. Such a job could get the error -4 and stay as a zombie.
- `nap` sleeps the whole time. A signal used to end it early.
- `fall` reads a pipe or a file of `/proc` to its end. A pipe looked like a missing file, and a file of `/proc` came back empty. When reading
  fails in the middle, the text has the null pointer, as for a missing file; it held a part.
- `write_all` and `read_all`, and with them `write_file` and `read_file`, wait where a file is set not to wait. They ended with Err(-11), and
  what had been read was lost. A socket whose own time limit is over still gives Err(-11).

## 0.6.1: the compiler

- Two kinds of source that crashed the compiler no longer do: `pnl(7) = 0` and the like say `not assignable`, very deep nesting or a very long chain says `nested too deep` (there is no fixed number; it goes about as far as it did before it crashed).
- Using the value of a function that returns nothing, as in `s64(pause_it())`, could crash the compiler. It is 0 now, but for WGSL, where the browser refuses it.
- Storing such a value, as in `p.a = pause_it()` with a field of type `v`, wrote over the 8 bytes beside it. It writes nothing now.
- wasm could stop with "memory access out of bounds" at an index whose constant part is very large and makes up for a part below 0.
- A function with a parameter that only made numbers nobody needs could crash at the default level (since 0.5.1); it no longer does.
- `--check` builds a program that uses `\select`, `\min`, `\max`, `\clamp`, `\abs`, `\floor` and the like. It wrote no program, said nothing and
  ended with 0. A program with shader parts (an entry, a binding, a shader type) is still only checked.
- A loop with a counter that goes up by a large number could give a wrong answer in a native build: in `v += 2147483647` beside
  `s += 7 * v`, or `t += 16666667` beside `t * 1000`, the product went up by the low 32 bits of its step only. It needs a step times a factor
  of 2^31 or more; the same went for the address of `a[v]`. `-O0`, `--backend=c` and WebAssembly are right.
- The old Python compiler (`bootstrap/stage0/vibec0`) is a test tool, and says so when you start it. It gives wrong answers for some programs and
  refuses some good ones. `pip` installed it until 0.6.0; if you still have it, remove it with `pip uninstall vibe-lang`.
- A `$$` constant has to fit its type. `$$ N u8 = 300` compiled, and N was 300; now it's an error, as it already was for a global.
  A `b` holds 0 or 1: `$ G b = 255` is an error too.
- `$$ N u8 = -1` is 255, as a global or a local with that value is. It was -1. `$$ N u32 = -5` divided by 2 gave a wrong number for the same reason.
- `$ x u8 = -129` is an error. It gave 127.
- Two parameters with the same name are an error.
- With `VIBE_CFLAGS=-march=native`, `--backend=c` gives the same float results as the native build. gcc used to join a product and a sum
  into one step with one rounding.
- `--backend=c` with gcc 13.3 could print a wrong answer where the native build is right: in a loop that adds the same float again and again, one
  that reads an array element only under a condition and writes to the same array, or one that walks over two global arrays. The faults are gcc's.
  The C text goes around them now, also when you compile the output of `--emit-c` yourself, and our benchmarks need no more instructions for it.
  Native and WebAssembly builds never had this.
- `--backend=c` works with clang. It stopped every program with "unknown argument". All tests pass with gcc 13.3.0 and clang 23.1.8 on x86-64
  Linux; other versions are not tried.
- The smallest `s64` divided by -1 gives that same number, and `%` gives 0, as `s8`, `s16` and `s32` already did. It used to stop the program.
  A 64-bit signed division whose divisor isn't a constant has one more comparison for this.
- WebAssembly files no longer hold the strings of library functions that the program doesn't use.

## 0.6.1: the library

### Memory

- `new` with a negative size gives 0. It gave a small block, and the program then wrote past its end. `renew` of an existing
  block with a negative size gives that block back unchanged, as before.
- `json`, `base64`, `inflate`, `http`, `net`, `ws`, `proc` and `jobs` return an error when there is no memory left. They used to
  write to address 0. Functions that can't return an error print "out of memory" and end the program with exit code 1.
- The files, processes, jobs and HTTP functions no longer keep memory for their own use. What they return is listed here:
  - The output of `run`, `pspawn` and `jobs_run` is on the heap: `del(r.out.p)` and `del(r.err.p)` when you are done.
  - `resp_free`, `http_free`, `req_free` and `sse_free` are new and give back what `http.vibe` and `sse.vibe` made.
  - The results of `ls`, `walk`, `read_file`, `norm`, `pjoin` and `tmpdir` still stay until the program ends.
- `http.vibe`, `proc.vibe`, and with them `sse.vibe` and `jobs.vibe`, include `heap.vibe` now.

### Files and processes

- A path or an argument with a 0 byte in it is Err(-22), and a path of 4,096 bytes or more is Err(-36). Linux used to see only the
  part before the 0 byte, and could open another file.
- `run`, `pspawn`, `jobs_run` and `cdp_open` work in a program that was started with descriptor 0, 1 or 2 closed. What they started got a
  closed stdin.
- `norm` and `pjoin` handle a two-character folder name that begins with a dot (`.a/..`). They took it for `..`.
- After `fork` in a program with threads, the child can use `new` and `del`. It could wait for ever when another thread was in them at that
  moment. A signal handler that comes into `new` or `del` can fork too.
- `read_file`, `write_file` and `fall` wait for the other side of a named pipe when signals arrive meanwhile. They gave Err(-4), and `fall` the
  null pointer, as for a missing file.
- `run_shared` gives the errno when the program could not be started, and `vibec --run` says so and ends with 1. Both gave 127, as a program may
  end by itself.
- `boxrun` gives Err(-12) when there is no memory; it crashed, or lost the program's text and said that all was well. Text that this program's
  stdout doesn't take sets `cut` and counts as a failed print.

### HTTP

- `ms` is the limit for a whole call, not for each piece that arrives, and signals don't start it again. For `http_get`, `http_post` and
  `http_call` it runs from the connect to the last byte of the body. If you load or send a lot with them, give them enough time for all of it,
  or use `http_send`, `http_head` and `body_all`. `body_read` and `conn_read` have it per call, `conn_line` for the line.
- `body_all` may take as long as it needs, but ends with Err(-110) when `ms` pass without another 64 KiB or the end of the body.
- `ms` 0 is no limit, as before.
- `tcp_accept` keeps its limit when several threads or processes accept on one listener. For that the socket of `tcp_listen` doesn't block any
  more: a program that calls accept on it by itself gets -11 when nobody is there, and has to wait with `net_wait` first.
- `body_all` ends with Err(-75) after 1 GiB. Set `r.body.max` before reading for another limit. A head may have 256 KiB.
- Input that breaks the rules is an error: a Content-Length that is not a plain number or comes twice with different
  values, Content-Length together with Transfer-Encoding, a transfer coding other than chunked, a chunk size with rubbish in it, a line
  that ends in LF without CR, a head or a body that is cut short. Some of these used to give a wrong or an empty body.
- A response such as "100 Continue" is skipped, and the real one after it is returned.
- A method, host, path, reason or header text that would add a line to the message is Err(-22), and nothing is sent.
- New: `hdr_add(&b, name, value)` appends one header to a buffer and refuses a value with a line end. Use it for every value that comes from outside.
- An SSE event name or id with a line end in it is refused. In the data, a CR starts a new line, as the standard says.

### inflate

- The output is limited to 1 GiB. `inflate_max` and `zlib_inflate_max` take another limit.
- Code tables that zlib refuses are refused here too.

### glob

- A pattern with many `**/` takes time in proportion to the pattern times the path. The answers are the same.

### WebSocket

- `ws_dial` has `ms` for the connect and the handshake together. It checks the whole answer of the server: the status, `Upgrade`, `Connection`,
  the key, and that no extension or protocol was picked. A port that is not a number from 1 to 65535 and a path with a space or a line end are Err(-22).
- `ws_recv` refuses what RFC 6455 forbids, with Err(-71): text that is not UTF-8, reserved bits, a length in more bytes than it needs,
  a ping longer than 125 bytes or in fragments, a close message with a code that nobody may send. A message that arrives in fragments is limited to 256 MB in total.
- After an error or a close message, every later `ws_recv` is an error. `ws_close` tells the server the reason.
- When `ms` runs out in the middle of a message, the next `ws_recv` goes on with it. This used to break the connection.
- `ws_recv` and `ws_send` after `ws_close` are Err(-104). They were Err(-9).

### Chrome (cdp.vibe)

- `cdp_eval`, `cdp_call` and `cdp_send` return a tree that is yours: `jfree` it when you are done. `cdp_eval_str` returns a heap string.
- An error from Chrome that has no message shows Chrome's whole error, a script that throws a string shows the string, and a Chrome that doesn't start shows the end of its log.
- `cdp_shot` is an error when Chrome sends no picture. It used to write an empty file.
- The profile folder is made for this user only (mode 0700).

## 0.6.1: what is different on Windows

Everything above holds on Windows too, except for this:

- There is no `fork` and there are no signals. Use threads, `run`, `pspawn` or `jobs_run`. `cdp_open` can't start a browser there yet.
- Only a socket can be set not to wait. For a pipe or the console, fcntl gives -22.
- A socket can't get a second number with dup or dup2 (-22), so it can't become standard output. `socketpair` is a connection over 127.0.0.1.
- Writing to a pipe that nobody reads ends the program, as on Linux. Writing to a closed connection is only an error. After a reset it can be -104 where Linux gives -32.
- A program started with an environment of your own gets `SYSTEMROOT` as well, because Windows programs need it. On Windows on ARM, Windows itself adds `PROCESSOR_ARCHITECTURE=AMD64`.
- There is no setrlimit. A program can have 4096 files open.
- Making a symbolic link needs administrator rights or developer mode.
- `/dev/null`, `/dev/stdin`, `/dev/stdout`, `/dev/stderr` and `/proc/self/fd/N` work as names of files, and `/proc/self/exe` is the program itself. The rest of `/proc` isn't there.

Fixed on Windows since 0.6.0:

- `run`, `pspawn` and `jobs_run` give Err(-22) for a `.bat` or `.cmd` file with a `%` in its path. Windows could start another script instead.
- When two programs rename the same file or folder at once, only one is told that it did; the other gets Err(-2). Both could get a success.
- Opening, renaming, removing and linking a file, and making or removing a folder, try again when another program holds it just then. A file that stays held gives its error after about a second and a half; for the next ten seconds, other held files take about a tenth of a second each. Renaming a folder onto an empty folder while a file in it is open fails at once.
- `rename` of a folder onto an empty folder keeps the empty one when the rename fails. Between two disks it is Err(-18), as on Linux. `Foo` to `foo` keeps the folder.
- `rmdir` and `rmtree` remove folders that are marked read-only.
- `run` finds programs from the Microsoft Store.
- `run`, `pspawn`, `jobs_run` and `boxrun` end, with the right exit code, also when another thread calls `wait4(-1)`. `wait4(-1)` itself could give -10 while other children were still running.
- With no memory left, the calls for files and for the network, and `run`, `run_shared` and `boxrun`, give Err(-12). They could give -2, as for a missing file, -24, or a number such as -100008, or crash.
- Starting a file that is no program gives Err(-8) on every version of Windows. On Windows Server 2022 it was -100216. A program that needs administrator rights gives Err(-1), and one that a rule of the computer or its virus scanner blocks gives Err(-13).
- Stopping a child while another thread waits for the same child stops only that child. In rare cases it could stop another one.
- `install.ps1` makes the new version ready beside the old one, tries whether it runs, and only then puts it in place. When a file is in use, the version before stays or comes back. If it can't come back, the script says where it is, and the next run puts it back.
- When a program has 4096 files open, a new connection goes on waiting. It was closed.

## 0.6.1: what is different on a Mac

Everything above holds on a Mac too, except for this:

- A path of 1,024 bytes or more is Err(-36); on Linux the limit is 4,096. Through a link such as `/tmp` it is a few bytes less.
- A print into a pipe that several programs write to is one piece up to 512 bytes; on Linux up to 4,096.
- A limit on memory (RLIMIT_AS) counts what the program asked for itself, not the system's libraries. A limit on processes doesn't count threads.
- `timer_create` works only for the calling thread and CLOCK_MONOTONIC, with up to 64 timers.
- A signal handler gets the signal's number and information, but no context.
- A child that a signal handler makes with `fork` has to end, or start another program, in that handler. If it goes back from the handler, it ends with code 133 and a message.
- When a signal has ended the open of a named pipe for reading (-4), a writer no longer waits: its text is kept for the next open of that pipe.
- In a program with a signal handler, opening a named pipe for writing ends with -2 when the pipe is removed, or something else takes its name, before anybody reads. Linux waits on.
- Reading a named pipe can wait for ever when the other program opens it, writes nothing and closes it at once. The fault is in macOS, so programs in other languages have it too.
  It is rare, about once in three thousand such pipes, and only seen when nothing was written. A signal with a handler lets the program go on: that read gives -4, and the next one the end.
- `socketpair` has no SOCK_SEQPACKET, and a datagram has at most 2,048 bytes until SO_SNDBUF is raised. A pair of stream sockets holds 8,192 bytes until then. The size of a pipe can't be set.
- With no memory left, no program can be started: the system's own libraries end the child, and `run_shared` gives 133 or 134.
- There is no `/proc`, `/dev/full` or `memfd_create`. Only `/proc/self/exe` works, to read where the program is and to start it again.

Fixed on a Mac since 0.6.0:

- A new connection stays in line when the program has no free file number. It was dropped. That can still happen in a program with threads, when another one takes the last number at that moment.
- After `fork` in a program with threads, the child's heap is whole. A Mac copies the memory while the other threads go on, so the lists of free memory could come out damaged.
