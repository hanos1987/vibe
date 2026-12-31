# vibec in Vibe

The Vibe compiler, written in Vibe. `vibec.vibe` is the entry point. It pulls in the
other files with `<<"name.vibe"`.

- `lexer.vibe` the tokens (`--dump=tokens`)
- `ast.vibe` the syntax tree types
- `parser.vibe` the parser (`--dump=ast`)
- `dump_ast.vibe` the text dump of the tree, as `dump.py` prints it
- `scan.vibe` include lookup and the generic-name scan
- `lower_os.vibe` the system calls of a program for a system other than Linux: each `\N(...)`
  becomes a call of `__sysN`, a function of `os_layer.vibe` in `vibelang/stdlib/windows` or
  `vibelang/stdlib/macos`
- `codegen_os.vibe` the entry stub, the calls of the system's own functions (`@<`) and the link of a
  Windows or macOS program
- `codegen_arm64.vibe` and `codegen_arm64_ops.vibe` the code of a program for Macs with an Apple chip,
  from the same IR and registers as the x86-64 code; `arm64.vibe` writes the instructions
- `pe.vibe` the .exe file writer
- `macho.vibe` the macOS program writer, with its signature
- `--dump=decls` is Vibe only: an internal dump of the front end's declarations that
  `tools/front_ref.py` checks. cli.py does not have it, and the usage text leaves it out.
- `--ir` is the same as `--dump=ir` (cli.py used to print object addresses there).
- `tests/parse/` edge-case programs for the parser; `corpus.txt` lists the programs the
  Python check runs on (`python3 tools/corpus.py list` regenerates it)

Build one with the current vibec (the entry at the repo root; see Which compiler is vibec):

    ./vibec compiler/vibec.vibe -o out/vibec1

To build it with stage 0, the Python compiler:

    python3 bootstrap/stage0/vibec0 compiler/vibec.vibe -o out/vibec1

## Which compiler is vibec

The vibec entry at the repo root runs the Python compiler (stage 0, copied to
`bootstrap/stage0/vibec0`) or, after the switch, the native compiler in `bin/vibec`, built
from this folder by stage 0 and then by itself. The switch and the switch back:

    tools/vibec-switch.sh native   build and install the native compiler, and the launcher
    tools/vibec-switch.sh python   the Python entry as vibec again
    tools/vibec-switch.sh status   which compiler vibec runs; bin/vibec's sha256 and size

The launcher is `bootstrap/launcher.py`. It is the vibec file after the switch: it runs
`bin/vibec` with the same arguments, and it stops with exit 2 when `bin/vibec` is not built.
The switch script works from any folder, runs each compile under a 4 GB memory cap, and
installs by rename, so a compiler that is running is never written to. `bin/` is git-ignored.

## Standard library folder

If `VIBE_LIB` is set and not empty, it is the stdlib. It must be a folder: otherwise the
compiler stops with `vibec: VIBE_LIB is not a folder: <value>` and exit 2.

Without it, the first folder that exists wins:

1. `vibelang/stdlib` next to the binary (`<dir of /proc/self/exe>/../vibelang/stdlib`)
2. `/usr/lib/vibe/lib`
3. `/usr/local/lib/vibe/lib`

If none exists, the first include says which folder it looked in, and what to do.

The folder has a file `VERSION`. When that isn't the version of the compiler, or there is none, the compiler stops with
one line that says what to do and exit 2, also when `VIBE_LIB` names the folder. `VIBE_LIB_ANY=1` switches the check off: a new
compiler is built by an older one with the new library. A new version changes three places: `vibec_version` in
`compiler/scan.vibe`, `vibelang/stdlib/VERSION` and `VERSION` in `vibelang/cli.py`.

Include files are searched in this order: `-I` folders, then the `VIBE_PATH` entries,
then the stdlib folder above. A Windows build looks in `windows/` in that folder first, a
macOS build in `macos/` (for Apple chips in `macos-arm64/` before that), and a wasm build in
`wasm/`. `VIBE_PATH` is split at `:`, or at `;` when vibec runs on Windows.

## Python compiler issue found by the port (fixed)

The generic-name scan cache in `vibelang/front.py` depended on call order, so a file
reached after its includes could lose their generic names ("mixed operators" errors).
Fixed in c9d9437 (test t53). Some `<<"heap.vibe"` lines in these sources were added as a
workaround before the fix; they are harmless.
