#!/usr/bin/env python3
"""S10 parity check: the command line of the Vibe compiler against Python's vibec.

Every case runs twice, once under Python's vibec (bootstrap/stage0/vibec0) and once under the Vibe build (--vibe), each
in a fresh working folder with its own TMPDIR. The two runs must agree on the exit status, on
stdout and stderr (bytes, with the folder path hidden), and on the files left in the folder:
names, permission bits and bytes (so a folder of web output is compared file by file).

The cases follow the branches of vibelang/cli.py main(): flags, the errors and exit codes,
the output files of each target, --run and the include folders.
The Python accidents found in S10 are fixed in vibelang/cli.py and copied to the port, and each
has a case. VIBE_ONLY is the one flag Vibe has beyond cli.py (--dump=decls, for tools/front_ref.py);
it runs and is printed, not counted. VIBE_LIB is pinned to the checkout's stdlib for both compilers
(a case may set its own).

  python3 compiler/tests/cli/run_parity.py --vibe PATH [--work DIR] [--jobs N] [-v] [--only SUBSTR]

Stdlib only. Run it under a memory cap, as every compile in this project:
  systemd-run --scope -q -p MemoryMax=4G -p CPUQuota=400% -- python3 compiler/tests/cli/run_parity.py ...
"""

import argparse
import concurrent.futures
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
PROGS = os.path.join(HERE, "progs")
PY_VIBEC = os.path.join(ROOT, "bootstrap", "stage0", "vibec0")   # stage 0, the Python compiler (vibec itself goes native at the switch)
STDLIB = os.path.join(ROOT, "vibelang", "stdlib")
EXAMPLES = os.path.join(ROOT, "examples", "web")
TESTS = os.path.join(ROOT, "tests")
FFI = os.path.join(TESTS, "t20_ffi.vibe")
WIDE = os.path.join(TESTS, "t38_simd_wide.vibe")
sys.path.insert(0, os.path.join(TESTS, "web"))
from ref_host import reference_host

# A case: name, argv after the compiler, the setup of its folder, and the environment changes.
# setup items: ("prog", NAME) copies progs/NAME.vibe.src to NAME.vibe; ("copy", DEST, PROG) copies
# progs/PROG.vibe.src to DEST; ("file", PATH, TEXT) writes UTF-8 text; ("bytes", PATH, DATA) writes
# bytes; ("dir", PATH) makes a folder.
def case(name, args, setup=(), env=None):
    return {"name": name, "args": list(args), "setup": list(setup), "env": dict(env or {})}


BASIC = [("prog", "hello"), ("prog", "exit3"), ("prog", "check_err"), ("prog", "parse_err"),
         ("prog", "lex_err"), ("prog", "trap"), ("prog", "sigabrt")]
INCMOD = "@ incmod_text () %%Str {\n  ^ \"%s\"\n}\n"
LIBDIR = [("file", "libdir/incmod.vibe", INCMOD % "one"), ("prog", "inc_main")]
INC_ONE = [("file", "libdir/incmod.vibe", INCMOD % "one"),
           ("file", "libdir2/incmod.vibe", INCMOD % "two"),
           ("prog", "inc_main")]

def web_gpu_case(name, example, extra=()):
    # Both compilers get the same host with the reference shader. The browser
    # check runs this alongside the new compiler's generated WGSL.
    src = example + ".vibe"
    return case(name, [src, "--target=web", "-I", EXAMPLES, *extra],
                [("file", src, reference_host(example))])


CASES = [
    # --- usage, version, flags that stop early -------------------------------------------
    case("usage_noargs", []),
    case("usage_h", ["-h"]),
    case("usage_help", ["--help"]),
    case("version_V", ["-V"]),
    case("version_long", ["--version"]),
    case("version_before_bad_flag", ["--version", "--bogus"]),
    case("help_before_bad_flag", ["-h", "--bogus"]),
    case("unknown_flag_first", ["--bogus", "hello.vibe"], BASIC),
    case("unknown_single_dash", ["-", "hello.vibe"], BASIC),
    case("unknown_O", ["-O", "hello.vibe"], BASIC),
    case("unknown_flag_no_source", ["-x"], BASIC),
    case("empty_name", [""], BASIC),
    case("missing_file", ["nosuch.vibe"], BASIC),
    case("missing_file_run", ["--run", "nosuch.vibe"], BASIC),
    case("run_without_file", ["--run"], BASIC),
    # --- flags that take a value -----------------------------------------------------------
    case("o_missing_value", ["hello.vibe", "-o"], BASIC),
    case("o_value_is_flag", ["-o", "--json", "hello.vibe"], BASIC),
    case("I_missing_value", ["hello.vibe", "-I"], BASIC),
    case("backend_missing_value", ["hello.vibe", "--backend"], BASIC),
    case("backend_bad_value", ["hello.vibe", "--backend=gcc"], BASIC),
    case("backend_bad_before_unknown", ["--backend=zz", "--bogus"], BASIC),
    case("backend_c_explicit", ["hello.vibe", "--backend=c", "-o", "hc"], BASIC),
    case("backend_native_explicit", ["hello.vibe", "--backend=native", "-o", "hn"], BASIC),
    case("target_missing_value", ["hello.vibe", "--target"], BASIC),
    case("target_bad_value", ["hello.vibe", "--target=elf"], BASIC),
    case("dump_missing_value", ["hello.vibe", "--dump"], BASIC),
    case("dump_empty_value", ["hello.vibe", "--dump="], BASIC),
    case("dump_bad_value", ["hello.vibe", "--dump=ast2"], BASIC),
    case("dump_bad_before_o", ["--dump=bad", "-o"], BASIC),
    # --- conflicting and repeated flags ------------------------------------------------------
    case("single_file_without_web", ["hello.vibe", "--single-file"], BASIC),
    case("single_file_with_wasm", ["hello.vibe", "--single-file", "--target=wasm"], BASIC),
    case("two_sources_last_wins", ["exit3.vibe", "hello.vibe", "-o", "two"], BASIC),
    case("emit_c_then_run", ["hello.vibe", "--emit-c", "--run"], BASIC),
    case("run_then_emit_c", ["hello.vibe", "--run", "--emit-c"], BASIC),
    case("dump_then_run", ["hello.vibe", "--dump=tokens", "--run"], BASIC),
    case("o_before_source", ["-o", "first", "hello.vibe"], BASIC),
    # --- dumps (--dump=X, the passes) ----------------------------------------------------------
    case("dump_tokens", ["hello.vibe", "--dump=tokens"], BASIC),
    case("dump_tokens_lex_json", ["lex_err.vibe", "--dump=tokens", "--json"], BASIC),
    case("dump_ast", ["hello.vibe", "--dump=ast"], BASIC),
    case("dump_ast_parse_json", ["parse_err.vibe", "--dump=ast", "--json"], BASIC),
    case("dump_ast_parse_plain", ["parse_err.vibe", "--dump=ast"], BASIC),
    case("dump_ir0", ["hello.vibe", "--dump=ir0"], BASIC),
    case("dump_ir0_check_json", ["check_err.vibe", "--dump=ir0", "--check", "--json"], BASIC),
    case("dump_ir", ["hello.vibe", "--dump=ir"], BASIC),
    case("dump_ir_O0", ["hello.vibe", "--dump=ir", "-O0"], BASIC),
    case("dump_ra", ["hello.vibe", "--dump=ra"], BASIC),
    case("dump_ra_O0_check", ["hello.vibe", "--dump=ra", "-O0", "--check"], BASIC),
    case("dump_ignores_o", ["hello.vibe", "--dump=tokens", "-o", "dumpout"], BASIC),
    case("dump_ignores_target", ["hello.vibe", "--dump=ir0", "--target=wasm"], BASIC),
    case("dump_with_include", ["inc_main.vibe", "--dump=ir0", "-I", "libdir"], LIBDIR),
    # --- errors and checks -----------------------------------------------------------------------
    case("parse_error_plain", ["parse_err.vibe"], BASIC),
    case("parse_error_json", ["parse_err.vibe", "--json"], BASIC),
    case("check_error_plain", ["check_err.vibe"], BASIC),
    case("check_error_json_check", ["check_err.vibe", "--json", "--check"], BASIC),
    case("lex_error_json", ["lex_err.vibe", "--json"], BASIC),
    case("trap_build_only", ["trap.vibe", "-o", "trapbin"], BASIC),
    case("trap_run_check", ["trap.vibe", "--run", "--check"], BASIC),
    case("trap_run_no_check", ["trap.vibe", "--run"], BASIC),
    # --- native output files ------------------------------------------------------------------------
    case("native_default_name", ["hello.vibe"], BASIC),
    case("native_o", ["hello.vibe", "-o", "out1"], BASIC),
    case("native_O0", ["hello.vibe", "-O0", "-o", "out2"], BASIC),
    case("native_strip", ["hello.vibe", "-s", "-o", "out3"], BASIC),
    case("native_no_vibe_ending", ["noext"], [("copy", "noext", "hello")]),
    case("native_strip_long", ["hello.vibe", "--strip", "-o", "out3b"], BASIC),
    case("backend_space_form", ["hello.vibe", "--backend", "c", "-o", "hcs"], BASIC),
    case("target_space_form", ["hello.vibe", "--target", "wasm", "-o", "wsp.wasm"], BASIC),
    case("dump_space_form", ["hello.vibe", "--dump", "tokens"], BASIC),
    case("dump_space_bad_then_o", ["hello.vibe", "--dump", "-o", "x"], BASIC),
    case("c_backend_no_cc_on_path", ["hello.vibe", "--backend=c", "-o", "nocc"], BASIC, {"PATH": "/nonexistent"}),
    case("native_c_strip_ignored", ["hello.vibe", "-s", "--backend=c", "-o", "hsc"], BASIC),
    case("native_c_backend", ["hello.vibe", "--backend=c", "-o", "out5"], BASIC),
    case("ffi_auto_c", [FFI], []),
    case("ffi_native_explicit_error", [FFI, "--backend=native", "-o", "ffin"], []),
    case("ffi_c_explicit", [FFI, "--backend=c", "-o", "ffic"], []),
    case("wide_auto_c", [WIDE, "-o", "wide1"], []),
    case("wide_native_explicit_error", [WIDE, "--backend=native", "-o", "wide2"], []),
    case("wide_O0", [WIDE, "-O0", "-o", "wide3"], []),
    case("check_error_native", ["check_err.vibe", "--check", "-o", "x"], BASIC),
    case("emit_c", ["hello.vibe", "--emit-c"], BASIC),
    case("emit_c_O0", ["hello.vibe", "--emit-c", "-O0"], BASIC),
    case("emit_c_target_wasm", ["hello.vibe", "--emit-c", "--target=wasm"], BASIC),
    case("emit_c_check_error", ["check_err.vibe", "--emit-c"], BASIC),
    case("emit_c_check_error_json", ["check_err.vibe", "--emit-c", "--json"], BASIC),
    # --- --run ---------------------------------------------------------------------------------------
    case("run_hello", ["hello.vibe", "--run"], BASIC),
    case("run_exit_status", ["exit3.vibe", "--run"], BASIC),
    case("run_O0", ["hello.vibe", "--run", "-O0"], BASIC),
    case("run_strip", ["hello.vibe", "--run", "-s"], BASIC),
    case("run_c_backend", ["hello.vibe", "--run", "--backend=c"], BASIC),
    case("run_ffi_c", [FFI, "--run"], []),
    case("run_target_wasm_error", ["hello.vibe", "--run", "--target=wasm"], BASIC),
    case("run_target_web_error", ["hello.vibe", "--run", "--target=web"], BASIC),
    case("run_o_ignored", ["hello.vibe", "--run", "-o", "ro"], BASIC),
    # --- wasm -----------------------------------------------------------------------------------------
    case("wasm_default_name", ["hello.vibe", "--target=wasm"], BASIC),
    case("wasm_O0_o", ["hello.vibe", "--target=wasm", "-O0", "-o", "w1.wasm"], BASIC),
    case("wasm_native_backend_ok", ["hello.vibe", "--target=wasm", "--backend=native", "-o", "w2.wasm"], BASIC),
    case("wasm_backend_c_error", ["hello.vibe", "--target=wasm", "--backend=c"], BASIC),
    case("wasm_no_wasm_ending", ["hello.vibe", "--target=wasm", "-o", "w3"], BASIC),
    case("wasm_dir_missing", ["hello.vibe", "--target=wasm", "-o", "sub/w.wasm"], BASIC),
    case("wasm_out_is_folder", ["hello.vibe", "--target=wasm", "-o", "adir"], BASIC + [("dir", "adir")]),
    case("wasm_root_missing", ["hello.vibe", "--target=wasm", "-o", "/proc/vibe-nope/x.wasm"], BASIC),
    case("wasm_check_error", ["check_err.vibe", "--target=wasm"], BASIC),
    case("wasm_check_error_json", ["check_err.vibe", "--target=wasm", "--json"], BASIC),
    case("wasm_ffi_error", [FFI, "--target=wasm", "-o", "ffiw"], []),
    case("wasm_wide_error", [WIDE, "--target=wasm", "-o", "widew"], []),
    case("wasm_single_file_error", ["hello.vibe", "--target=wasm", "--single-file"], BASIC),
    case("wasm_quoted_name", ["my prog's.vibe", "--target=wasm"], [("copy", "my prog's.vibe", "hello")]),
    # --- web (folder, single file, WebGPU) ---------------------------------------------------------
    case("web_default_folder", ["hello.vibe", "--target=web"], BASIC),
    case("web_o_folder", ["hello.vibe", "--target=web", "-o", "wout"], BASIC),
    case("web_O0_folder", ["hello.vibe", "--target=web", "-O0", "-o", "wO0"], BASIC),
    case("web_single_o", ["hello.vibe", "--target=web", "--single-file", "-o", "wsingle"], BASIC),
    case("web_single_default", ["hello.vibe", "--target=web", "--single-file"], BASIC),
    case("web_nested_folder", ["hello.vibe", "--target=web", "-o", "a/b/c"], BASIC),
    case("web_nested_trailing_slash", ["hello.vibe", "--target=web", "-o", "a2/b2/"], BASIC),
    case("web_folder_is_file", ["hello.vibe", "--target=web", "-o", "afile"], BASIC + [("file", "afile", "x")]),
    case("web_under_a_file", ["hello.vibe", "--target=web", "-o", "afile/x"], BASIC + [("file", "afile", "x")]),
    case("web_root_missing", ["hello.vibe", "--target=web", "-o", "/proc/vibe-nope/wdir"], BASIC),
    case("web_backend_c_error", ["hello.vibe", "--target=web", "--backend=c"], BASIC),
    case("web_check_error_json", ["check_err.vibe", "--target=web", "--json"], BASIC),
    case("web_quoted_name", ["my prog's.vibe", "--target=web", "-o", "wq"], [("copy", "my prog's.vibe", "hello")]),
    web_gpu_case("web_gpu_triangle", "triangle", ["-o", "tri"]),
    web_gpu_case("web_gpu_triangle_default", "triangle"),
    web_gpu_case("web_gpu_triangle_single", "triangle", ["--single-file", "-o", "tri1"]),
    web_gpu_case("web_gpu_cube", "cube", ["-o", "cube"]),
    web_gpu_case("web_gpu_cube_single", "cube", ["--single-file", "-o", "cube1"]),
    web_gpu_case("web_gpu_swarm", "swarm", ["-o", "swarm"]),
    web_gpu_case("web_gpu_swarm_single", "swarm", ["--single-file", "-o", "swarm1"]),
    web_gpu_case("web_gpu_triangle_O0", "triangle", ["-O0", "-o", "tri0"]),
    case("web_wide_error", [WIDE, "--target=web", "-o", "widew"], []),
    # --- includes: -I, VIBE_PATH, the including file's folder -------------------------------------
    case("include_I", ["inc_main.vibe", "-I", "libdir", "-o", "inc1"], LIBDIR),
    case("include_I_run", ["inc_main.vibe", "-I", "libdir", "--run"], LIBDIR),
    case("include_missing", ["inc_main.vibe", "-o", "inc0"], [("prog", "inc_main")]),
    case("include_VIBE_PATH", ["inc_main.vibe", "--run"], LIBDIR, {"VIBE_PATH": "libdir"}),
    case("include_VIBE_PATH_empty_entries", ["inc_main.vibe", "--run"], LIBDIR, {"VIBE_PATH": ":libdir::"}),
    case("include_I_before_VIBE_PATH", ["inc_main.vibe", "-I", "libdir", "--run"], INC_ONE, {"VIBE_PATH": "libdir2"}),
    case("include_VIBE_PATH_after_I_missing", ["inc_main.vibe", "-I", "nosuchdir", "--run"], INC_ONE, {"VIBE_PATH": "libdir2"}),
    case("include_same_folder_first", ["inc_main.vibe", "--run"],
         [("file", "incmod.vibe", "@ incmod_text () %Str {\n  ^ \"here\"\n}\n"), ("prog", "inc_main")],
         {"VIBE_PATH": "libdir2"}),
    case("include_I_order", ["inc_main.vibe", "-I", "libdir", "-I", "libdir2", "--run"], INC_ONE),
    # --- the cases that were Python accidents (fixed in cli.py and copied to Vibe) ----------
    case("ir_is_dump_ir", ["hello.vibe", "--ir"], BASIC),
    case("ir_then_dump_tokens_wins", ["hello.vibe", "--ir", "--dump=tokens"], BASIC),
    case("ir_with_run", ["hello.vibe", "--ir", "--run"], BASIC),
    case("native_unwritable_o", ["hello.vibe", "-o", "/proc/vibe-nope/x"], BASIC),
    case("native_empty_o", ["hello.vibe", "-o", ""], BASIC),
    case("wasm_empty_o", ["hello.vibe", "--target=wasm", "-o", ""], BASIC),
    case("web_empty_o", ["hello.vibe", "--target=web", "-o", ""], BASIC),
    case("empty_o_before_help", ["-o", "", "-h"], BASIC),
    case("source_is_folder", ["srcdir"], [("dir", "srcdir")]),
    case("source_not_utf8", ["bad8.vibe"], [("bytes", "bad8.vibe", b'<<"std.vibe"\n@! () s64 { ^ 0 }\n\xff\n')]),
    case("source_not_utf8_dump", ["bad8.vibe", "--dump=tokens"], [("bytes", "bad8.vibe", b'\xc3\x28\n')]),
    case("run_signal_status", ["sigabrt.vibe", "--run"], BASIC),
    case("vibe_lib_not_a_folder", ["hello.vibe", "--run"], BASIC, {"VIBE_LIB": "hello.vibe"}),
    case("vibe_lib_missing", ["hello.vibe", "-o", "vl3"], BASIC, {"VIBE_LIB": "no-such-folder"}),
    case("vibe_lib_empty", ["hello.vibe", "-o", "vl4"], BASIC, {"VIBE_LIB": ""}),
    case("vibe_lib_folder_without_std", ["hello.vibe", "-o", "vl2"], BASIC + [("dir", "emptylib")], {"VIBE_LIB": "emptylib"}),
    case("c_compiler_fails", ["hello.vibe", "--backend=c", "-o", "ccf"], BASIC, {"VIBE_CC": "/bin/false"}),
    case("c_compiler_fails_run", ["hello.vibe", "--run", "--backend=c"], BASIC, {"VIBE_CC": "/bin/false"}),
]

VIBE_ONLY = [
    case("vibe_only_dump_decls", ["hello.vibe", "--dump=decls"], BASIC),
]


def setup_folder(folder, items):
    for it in items:
        kind = it[0]
        if kind == "prog":
            shutil.copyfile(os.path.join(PROGS, it[1] + ".vibe.src"), os.path.join(folder, it[1] + ".vibe"))
        elif kind == "copy":
            shutil.copyfile(os.path.join(PROGS, it[2] + ".vibe.src"), os.path.join(folder, it[1]))
        elif kind == "file":
            path = os.path.join(folder, it[1])
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(it[2])
        elif kind == "bytes":
            with open(os.path.join(folder, it[1]), "wb") as fh:
                fh.write(it[2])
        elif kind == "dir":
            os.makedirs(os.path.join(folder, it[1]), exist_ok=True)
        else:
            raise SystemExit("bad setup item %r" % (it,))


def tree(folder, aliases=()):
    out = {}
    for dirpath, dirnames, filenames in os.walk(folder):
        for d in dirnames:
            p = os.path.join(dirpath, d)
            out[os.path.relpath(p, folder) + "/"] = ("dir", stat.S_IMODE(os.stat(p).st_mode))
        for f in filenames:
            p = os.path.join(dirpath, f)
            with open(p, "rb") as fh:
                data = fh.read()
            for path, token in aliases:
                data = data.replace(path, token)
            out[os.path.relpath(p, folder)] = ("file", stat.S_IMODE(os.stat(p).st_mode),
                                               hashlib.sha256(data).hexdigest(), len(data))
    return out


def run_one(compiler, c, work, tag, aliases=()):
    """One compiler on one case in a fresh folder. Returns the observed result as a dict."""
    folder = tempfile.mkdtemp(prefix="%s-%s-" % (c["name"][:40], tag), dir=work)
    try:
        setup_folder(folder, c["setup"])
        tmpd = os.path.join(folder, "tmpd")
        os.makedirs(tmpd)
        env = dict(os.environ)
        env.pop("VIBE_PATH", None)
        env["VIBE_LIB"] = STDLIB
        env["VIBE_OLD_COMPILER_TEST"] = "1"
        env.update(c["env"])
        env["TMPDIR"] = tmpd
        env["PYTHONHASHSEED"] = "0"
        cmd = compiler + c["args"]
        try:
            p = subprocess.run(cmd, cwd=folder, env=env, capture_output=True, timeout=300)
            code, out, err = p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired as e:
            code, out, err = "timeout", e.stdout or b"", e.stderr or b""
        real = os.path.realpath(folder).encode()
        raw = folder.encode()
        out = out.replace(real, b"<DIR>").replace(raw, b"<DIR>")
        err = err.replace(real, b"<DIR>").replace(raw, b"<DIR>")
        for path, token in aliases:
            out = out.replace(path, token)
            err = err.replace(path, token)
        files = tree(folder, aliases)
        return {"code": code, "out": out, "err": err, "files": files}
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def first_lines(b, n=4):
    lines = b.decode("utf-8", "replace").splitlines()
    return " | ".join(lines[:n])[:300]


def compare(py, vb):
    """Returns the list of differences (empty when the two runs agree)."""
    diffs = []
    if py["code"] != vb["code"]:
        diffs.append("exit py=%s vibe=%s" % (py["code"], vb["code"]))
    if py["out"] != vb["out"]:
        diffs.append("stdout py=[%s] vibe=[%s]" % (first_lines(py["out"]), first_lines(vb["out"])))
    if py["err"] != vb["err"]:
        diffs.append("stderr py=[%s] vibe=[%s]" % (first_lines(py["err"]), first_lines(vb["err"])))
    if py["files"] != vb["files"]:
        only_py = sorted(set(py["files"]) - set(vb["files"]))
        only_vb = sorted(set(vb["files"]) - set(py["files"]))
        changed = sorted(k for k in set(py["files"]) & set(vb["files"]) if py["files"][k] != vb["files"][k])
        diffs.append("files only py=%s only vibe=%s changed=%s" % (only_py[:6], only_vb[:6], changed[:6]))
    return diffs


def main(argv):
    ap = argparse.ArgumentParser(description="S10 CLI parity: Python vibec against the Vibe build")
    ap.add_argument("--vibe", required=True, help="the Vibe compiler binary (stage 2 or a build of it)")
    ap.add_argument("--work", default=None, help="folder for the per-case folders (default: a new temp folder)")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--only", default="", help="run only the cases whose name contains this")
    ap.add_argument("-v", "--verbose", action="store_true", help="print every case")
    args = ap.parse_args(argv)
    work = args.work or tempfile.mkdtemp(prefix="cli-parity-")
    os.makedirs(work, exist_ok=True)
    py_cmd = [sys.executable, PY_VIBEC]
    vb_cmd = [os.path.abspath(args.vibe)]
    names = [c["name"] for c in CASES]
    if len(set(names)) != len(names):
        raise SystemExit("duplicate case names")
    todo = [c for c in CASES if args.only in c["name"]]
    extra = [c for c in VIBE_ONLY if args.only in c["name"]]

    def job(c):
        py = run_one(py_cmd, c, work, "py")
        vb = run_one(vb_cmd, c, work, "vibe")
        return c, py, vb

    differ = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for c, py, vb in pool.map(job, todo):
            diffs = compare(py, vb)
            if diffs:
                differ.append(c["name"])
                print("DIFF %s %s: %s" % (c["name"], c["args"], "; ".join(diffs)))
            elif args.verbose:
                print("same %s (exit %s)" % (c["name"], py["code"]))
        for c in extra:
            py = run_one(py_cmd, c, work, "py")
            vb = run_one(vb_cmd, c, work, "vibe")
            state = "same" if not compare(py, vb) else "differs"
            print("vibe-only (%s, not counted) %s: %s" % (state, c["name"], c["args"]))
    print("cli: %d cases, %d differ" % (len(todo), len(differ)))
    if not args.work:
        shutil.rmtree(work, ignore_errors=True)
    return 1 if differ else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
