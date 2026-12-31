# This is a test tool and not Vibe: the old Python compiler. It has known faults that the real compiler, ./vibec,
# doesn't have, and it can build a program that gives wrong answers. The fuzzers and the reference tests use its parts.
"""vibec - the VIBE compiler command line.

  vibec prog.vibe -o prog      compile to a static x86-64 Linux executable
  vibec prog.vibe --run        compile to a temp file and run it
  vibec prog.vibe --ir         print the mid-level IR, the same as --dump=ir
  vibec prog.vibe -O0          no optimisation, no register allocation
  vibec prog.vibe --backend c  build through gcc/clang -O3 (fastest code)
  vibec prog.vibe --target=wasm   compile to WebAssembly: prog.wasm
  vibec prog.vibe --target=web    web page in the directory prog-web/
  vibec prog.vibe --target=web --single-file   one index.html with all of it inside
  vibec prog.vibe --emit-c     print the generated C
  vibec prog.vibe -s           strip the symbol table from the binary
  vibec prog.vibe --check      trap, with file:line, on a bad index or divide by zero
  vibec prog.vibe --json       report errors as JSON on stdout
  vibec prog.vibe --dump=tokens|ast|ir0|ir|ra   print one pass as text (docs/plans/dump-format.md)
  vibec prog.vibe -I dir       look for <<"name.vibe" includes in dir (repeatable)
  vibec --version              print the version

Includes are looked up in the including file's folder, then the -I folders in
order, then the folders in VIBE_PATH (colon-separated), then the standard library.

No assembler, linker or C library is involved: vibec writes the ELF or wasm bytes.
"""

import base64
import errno
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.parse import quote

from .front import build, CheckError, SourceEncodingError
from .parser import ParseError
from .lexer import LexError
from .codegen import compile_program

VERSION = "0.6.1"

USAGE = __doc__

NOT_VIBE = "note: this is the old Python compiler, a test tool and not Vibe; use ./vibec from the Vibe folder\n"

TARGETS = ("native", "wasm", "web")

DUMPS = ("tokens", "ast", "ir0", "ir", "ra")

# The web page. @SCRIPT@ is replaced by the module script.
WEB_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="data:,">
<title>VIBE</title>
<style>
html, body { margin: 0; background: #111; color: #ddd; }
pre { margin: 16px; font: 14px/1.4 monospace; white-space: pre-wrap; }
</style>
@HEAD@</head>
<body>
@CANVAS@<pre id="out"></pre>
<script type="module">
@SCRIPT@
</script>
</body>
</html>
"""

# Shared by both pages: sets the title and body[data-exit] when the program ends.
WEB_FINISH = """const finish = (job) => job.then(
  (r) => {
    document.title = "exit " + r.code;
    document.body.dataset.exit = String(r.code);
  },
  (e) => {
    document.title = "error";
    document.body.dataset.exit = "error";
    document.getElementById("out").append(String(e.message) + "\\n");
    console.error(e);
  });
"""


# The canvas a program draws on, for programs that import module "gpu" or "web".
WEB_CANVAS = '<canvas id="gpu" width="800" height="600"></canvas>\n'

# Module programs with WebGPU: the page starts gpu() and fetching the wasm together.
# @SRC@ is the wasm as a fetch() promise (multi-file) or as bytes (single-file).
WEB_GPU_SCRIPT = """const canvas = document.getElementById("gpu");
const wasm = @SRC@;
finish(Promise.all([gpu(canvas), wasm]).then(async ([g, src]) => {
  const r = await run(src, { imports: g.imports, onInstance: g.bind });
  g.start();
  return r;
}));
"""


# Programs with WebGPU: the adapter and device are requested here, in a classic script,
# before the modules load. gpu.js takes window.vibeDevice (null when there is no WebGPU).
WEB_GPU_HEAD = """<script>
window.vibeDevice = navigator.gpu ? navigator.gpu.requestAdapter().then((a) => a?.requestDevice() ?? null).catch(() => null) : null;
</script>
"""


# Multi-file pages: the modules and the wasm are named in <head>, so the browser fetches them as
# soon as it parses the page. A module found only by the inline script starts its fetch late.
def preload_links(wasm, gpu):
    names = ["vibe.js", "gpu.js"] if gpu else ["vibe.js"]
    links = ['<link rel="modulepreload" href="./%s">\n' % n for n in names]
    links.append('<link rel="preload" href="./%s" as="fetch" crossorigin>\n' % quote(wasm))
    return "".join(links)


def web_page(script, canvas="", head=""):
    return WEB_PAGE.replace("@HEAD@", head).replace("@CANVAS@", canvas).replace("@SCRIPT@", script)


def uses_gpu(prog):
    """True when the program calls the WebGPU bridge or the web frame loop."""
    return any(lib in ("gpu", "web") for lib, _, _, _, _ in prog.externs.values())


def write_bytes(path, data):
    with open(path, "wb") as fh:
        fh.write(data)


def write_web(blob, base, out, single_file, gpu=False):
    """Writes the web page into the directory out.

    Normally that is index.html, prog.wasm and vibe.js. With single_file the
    runtime and the module are inlined, so index.html is the only file. With
    gpu the page has a canvas and gpu.js, which starts WebGPU in parallel
    with the wasm.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    runtime = os.path.join(here, "web", "vibe.js")
    bridge = os.path.join(here, "web", "gpu.js")
    os.makedirs(out, exist_ok=True)
    canvas = WEB_CANVAS if gpu else ""
    head = WEB_GPU_HEAD if gpu else ""
    if single_file:
        with open(runtime, encoding="utf-8") as fh:
            # A literal "</script" in the runtime would end the inline script early.
            js = fh.read().replace("</script", "<\\/script")
        if gpu:
            with open(bridge, encoding="utf-8") as fh:
                js += "\n" + fh.read().replace("</script", "<\\/script")
        b64 = base64.b64encode(blob).decode("ascii")
        if gpu:
            src = 'Uint8Array.from(atob("%s"), (c) => c.charCodeAt(0))' % b64
            tail = WEB_GPU_SCRIPT.replace("@SRC@", src)
        else:
            tail = ('const bytes = Uint8Array.from(atob("%s"), (c) => c.charCodeAt(0));\n'
                    "finish(run(bytes));\n" % b64)
        script = js + "\n" + WEB_FINISH + tail
        write_bytes(os.path.join(out, "index.html"), web_page(script, canvas, head).encode("utf-8"))
        return
    wasm = base + ".wasm"
    write_bytes(os.path.join(out, wasm), blob)
    head = preload_links(wasm, gpu) + head
    shutil.copyfile(runtime, os.path.join(out, "vibe.js"))
    if gpu:
        shutil.copyfile(bridge, os.path.join(out, "gpu.js"))
        imports = 'import { run } from "./vibe.js";\nimport { gpu } from "./gpu.js";\n'
        src = 'fetch("./%s")' % quote(wasm)
        script = imports + WEB_FINISH + WEB_GPU_SCRIPT.replace("@SRC@", src)
    else:
        script = ('import { run } from "./vibe.js";\n' + WEB_FINISH +
                  'finish(run("./%s"));\n' % quote(wasm))
    write_bytes(os.path.join(out, "index.html"), web_page(script, canvas, head).encode("utf-8"))


def stdlib_dir():
    """Where the .vibe standard library lives.

    Checked in order so a checkout, an installed copy and a system package all
    work without configuration.
    """
    env = os.environ.get("VIBE_LIB")
    if env:
        if not os.path.isdir(env):
            sys.stderr.write("vibec: VIBE_LIB is not a folder: %s\n" % env)
            sys.exit(2)
        return env
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in (os.path.join(here, "stdlib"),
                 os.path.join(os.path.dirname(here), "lib"),
                 "/usr/lib/vibe/lib",
                 "/usr/local/lib/vibe/lib"):
        if os.path.isdir(cand):
            return cand
    return here


def report_error(e, as_json):
    """Prints a compile error: the text on stderr, or the list as JSON on stdout."""
    # a file that is not UTF-8 is one plain line on stderr in every mode, as the Vibe port prints it
    if as_json and not isinstance(e, SourceEncodingError):
        import json
        import re
        out = []
        for line in str(e).split("\n"):
            m = re.match(r"(.*?):(\d+):(\d+): (.*)", line)
            if m:
                out.append({"file": m.group(1), "line": int(m.group(2)),
                            "col": int(m.group(3)), "message": m.group(4)})
            elif line:
                out.append({"message": line})
        sys.stdout.write(json.dumps(out) + "\n")
    else:
        sys.stderr.write("%s\n" % e)


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    # the tests that compare its output with the real compiler's switch the line off
    if not os.environ.get("VIBE_OLD_COMPILER_TEST"):
        sys.stderr.write(NOT_VIBE)
    # a long integer constant is valid, and its error text prints it in full
    # (Python 3.11 and later stop int <-> str at 4300 digits by default)
    if hasattr(sys, "set_int_max_str_digits"):
        sys.set_int_max_str_digits(0)
    src = None
    out = None
    mode = "build"
    dump = None
    noopt = False
    backend = "native"
    explicit_backend = False
    target = "native"
    single_file = False
    as_json = False
    check = False
    strip = False
    incdirs = []
    i = 1
    while i < len(argv):
        x = argv[i]
        if x in ("--version", "-V"):
            print("vibec %s" % VERSION)
            return 0
        if x in ("-h", "--help"):
            sys.stdout.write(USAGE)
            return 0
        if x == "-o":
            i += 1
            if i >= len(argv) or argv[i] == "":
                sys.stderr.write("vibec: -o needs a file name\n")
                return 2
            out = argv[i]
        elif x == "-I":
            i += 1
            if i >= len(argv):
                sys.stderr.write("vibec: -I needs a folder\n")
                return 2
            incdirs.append(argv[i])
        elif x == "--ir":
            dump = "ir"
        elif x == "--dump" or x.startswith("--dump="):
            if "=" in x:
                dump = x.split("=", 1)[1]
            else:
                i += 1
                dump = argv[i] if i < len(argv) else ""
            if dump not in DUMPS:
                sys.stderr.write("vibec: --dump is tokens, ast, ir0, ir or ra\n")
                return 2
        elif x == "--run":
            mode = "run"
        elif x == "--backend" or x.startswith("--backend="):
            explicit_backend = True
            if "=" in x:
                backend = x.split("=", 1)[1]
            else:
                i += 1
                backend = argv[i] if i < len(argv) else ""
            if backend not in ("native", "c"):
                sys.stderr.write("vibec: --backend is native or c\n")
                return 2
        elif x == "--target" or x.startswith("--target="):
            if "=" in x:
                target = x.split("=", 1)[1]
            else:
                i += 1
                target = argv[i] if i < len(argv) else ""
            if target not in TARGETS:
                sys.stderr.write("vibec: --target is native, wasm or web\n")
                return 2
        elif x == "--single-file":
            single_file = True
        elif x in ("-s", "--strip"):
            strip = True
        elif x == "--check":
            check = True
        elif x == "--json":
            as_json = True
        elif x == "--emit-c":
            mode = "c"
        elif x == "-O0":
            noopt = True
        elif x.startswith("-"):
            sys.stderr.write("vibec: unknown option %s\n" % x)
            return 2
        else:
            src = x
        i += 1

    if src is None:
        sys.stderr.write(USAGE)
        return 2
    if not os.path.exists(src):
        sys.stderr.write("vibec: no such file: %s\n" % src)
        return 2
    if os.path.isdir(src):
        sys.stderr.write("vibec: %s\n" % IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), src))
        return 1
    try:
        with open(src, "rb") as fh:
            fh.read().decode("utf-8")
    except UnicodeDecodeError:
        sys.stderr.write("vibec: not valid UTF-8: %s\n" % os.path.abspath(src))
        return 1
    except OSError:
        sys.stderr.write("vibec: cannot read: %s\n" % src)
        return 1
    if single_file and target != "web":
        sys.stderr.write("vibec: --single-file needs --target=web\n")
        return 2

    # -I folders first, then VIBE_PATH, then the standard library
    search = incdirs + [d for d in os.environ.get("VIBE_PATH", "").split(":") if d] + [stdlib_dir()]

    if dump:
        from .dump import dump_text
        try:
            text = dump_text(dump, src, search, check=check, opt=not noopt)
        except (LexError, ParseError, CheckError) as e:
            report_error(e, as_json)
            return 1
        sys.stdout.buffer.write(text.encode("utf-8"))
        return 0

    try:
        prog = build(src, include_dirs=search, check=check)
    except (LexError, ParseError, CheckError) as e:
        report_error(e, as_json)
        return 1

    if mode == "c":
        from .cback import emit_c
        sys.stdout.write(emit_c(prog))
        return 0

    if target != "native":
        # The wasm path never switches to the C backend: externs become imports.
        if backend == "c":
            sys.stderr.write("vibec: the C backend does not target wasm (yet)\n")
            return 2
        if mode == "run":
            sys.stderr.write("vibec: --run runs native programs; "
                             "run a .wasm with node tools/wasmrun.mjs\n")
            return 2
        try:
            from .wasm import compile_program_wasm, WasmError
        except ImportError as e:
            sys.stderr.write("vibec: the wasm backend is not available: %s\n" % e)
            return 1
        try:
            blob = compile_program_wasm(prog, opt=not noopt)
        except (NotImplementedError, RuntimeError, WasmError) as e:
            sys.stderr.write("vibec: %s\n" % e)
            return 1
        base = os.path.basename(src)
        if base.endswith(".vibe"):
            base = base[:-5]
        try:
            if target == "wasm":
                write_bytes(out or base + ".wasm", blob)
            else:
                write_web(blob, base, out or base + "-web", single_file, uses_gpu(prog))
        except OSError as e:
            sys.stderr.write("vibec: %s\n" % e)
            return 1
        return 0

    if prog.wide_vectors and backend == "native":
        if explicit_backend:
            sys.stderr.write("vibec: 256-bit vectors (f32x8 f64x4 s32x8) need "
                             "--backend=c\n")
            return 1
        backend = "c"

    if prog.externs and backend == "native":
        if explicit_backend:
            sys.stderr.write("vibec: this program declares C functions (@<); "
                             "build it with --backend=c\n")
            return 1
        backend = "c"

    if backend == "c":
        from .cback import compile_program_c
        try:
            blob = compile_program_c(prog)
        except RuntimeError as e:
            sys.stderr.write("vibec: %s\n" % e)
            return 1
    else:
        blob = compile_program(prog, opt=not noopt, strip=strip)

    if mode == "run":
        fd, path = tempfile.mkstemp(prefix="vibe-")
        os.write(fd, blob)
        os.fchmod(fd, 0o700)
        os.close(fd)
        try:
            r = subprocess.run([path])
        finally:
            os.unlink(path)
        # a program ended by a signal gives 128 + the signal, as the shell reports it
        return r.returncode if r.returncode >= 0 else 128 - r.returncode

    if out is None:
        base = os.path.basename(src)
        out = base[:-5] if base.endswith(".vibe") else base + ".out"
    try:
        # as compiler/cli_io.vibe, cli_put_prog: only a regular file gets the bits to run it, on the open file
        with open(os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o777), "wb") as fh:
            fh.write(blob)
            mode = os.fstat(fh.fileno()).st_mode
            if stat.S_ISREG(mode):
                mask = os.umask(0o77)
                os.umask(mask)
                want = mode & 0o777 | 0o111 & ~mask
                if want != mode & 0o7777:
                    os.fchmod(fh.fileno(), want)
    except OSError as e:
        sys.stderr.write("vibec: %s\n" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
