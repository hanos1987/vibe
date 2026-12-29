#!/usr/bin/env python3
"""Writes compiler/cli_text.vibe from vibelang/cli.py: the usage text (the module docstring) and
the web page templates (the WEB_* constants), as Vibe string literals. The file is read with ast,
not imported, so nothing in cli.py runs.

  python3 compiler/tests/cli/gen_text.py vibelang/cli.py compiler/cli_text.vibe
"""

import ast
import sys


def lit(s):
    for ch in s:
        if ch != "\n" and not (0x20 <= ord(ch) < 0x7f):
            raise SystemExit("gen_text: a character outside plain ASCII: %r" % ch)
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def main(src_path, out_path):
    tree = ast.parse(open(src_path, encoding="utf-8").read())
    consts = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                consts[node.targets[0].id] = node.value.value
    doc = ast.get_docstring(tree, clean=False)
    items = [
        ("cli_usage", "the usage text: cli.py's module docstring, for -h, --help and no file name", doc),
        ("cli_tpl_page", "the page template (WEB_PAGE): @HEAD@, @CANVAS@ and @SCRIPT@ are filled in", consts["WEB_PAGE"]),
        ("cli_tpl_finish", "the shared finish code (WEB_FINISH)", consts["WEB_FINISH"]),
        ("cli_tpl_canvas", "the canvas of a WebGPU page (WEB_CANVAS)", consts["WEB_CANVAS"]),
        ("cli_tpl_gpu_script", "the WebGPU page script (WEB_GPU_SCRIPT): @SRC@ is filled in", consts["WEB_GPU_SCRIPT"]),
        ("cli_tpl_gpu_head", "the WebGPU adapter request in <head> (WEB_GPU_HEAD)", consts["WEB_GPU_HEAD"]),
    ]
    out = ["; cli_text.vibe: the text cli.py prints or puts in a web page, as Vibe string literals.",
           "; Generated from vibelang/cli.py by compiler/tests/cli/gen_text.py (the same bytes).",
           "; Change the text in cli.py first, then regenerate; the parity check (compiler/tests/cli/",
           "; run_parity.py) compares the output of both compilers.",
           ""]
    for name, what, text in items:
        out.append("; %s" % what)
        out.append("@ %s () %%Str {" % name)
        out.append("  ^ %s" % lit(text))
        out.append("}")
        out.append("")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
