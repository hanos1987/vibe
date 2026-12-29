#!/usr/bin/env python3
"""Capture the Python stage-0 reference. The ordinary checker is reference.vibe."""

import argparse
import base64
import concurrent.futures
import errno
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import corpus
sys.path.insert(0, str(HERE.parent / "cli"))
import run_parity


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def substitute(s, aliases):
    for before, after in aliases:
        s = s.replace(before, after)
    return s


def cli_record(case, observed, aliases):
    setup = []
    for kind, *args in case["setup"]:
        if kind == "bytes":
            args[1] = base64.b64encode(args[1]).decode("ascii")
        setup.append([kind, *(substitute(arg, aliases) for arg in args)])
    env = {key: substitute(value, aliases) for key, value in case["env"].items()}
    expected = {key: observed[key] for key in ("code", "files")}
    expected.update({key: base64.b64encode(observed[key]).decode("ascii") for key in ("out", "err")})
    return compact({
        "name": case["name"],
        "args": [substitute(arg, aliases) for arg in case["args"]],
        "env": env, "setup": setup, "expected": expected,
    })


def freeze_cli(out, aliases, workers):
    command = [sys.executable, str(ROOT / "bootstrap/stage0/vibec0")]
    byte_aliases = [(a.encode(), b.encode()) for a, b in aliases]
    with tempfile.TemporaryDirectory(prefix="cli-reference-") as work:
        os.chmod(work, 0o700)
        try:
            os.removexattr(work, "system.posix_acl_default")
        except OSError as error:
            if error.errno not in (errno.ENODATA, errno.ENOTSUP, errno.ENOSYS):
                raise
        def one(case):
            got = run_parity.run_one(command, case, work, "py", aliases=byte_aliases)
            return cli_record(case, got, aliases)

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            rows = list(pool.map(one, run_parity.CASES))
    (out / "cli.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(f"CLI: saved {len(rows)} cases", flush=True)


def freeze_corpus(out, aliases, workers):
    original = [("/opt/vibe", "<VIBE>")]
    actual = [("<VIBE>", str(ROOT))]
    byte_aliases = [(a.encode(), b.encode()) for a, b in aliases]
    programs = []
    for name, flags, env in corpus.read_corpus(str(ROOT / "compiler/corpus.txt"), ""):
        pname = substitute(name, original)
        pargs = [substitute(flag, original) for flag in flags]
        penv = {key: substitute(value, original) for key, value in env.items()}
        programs.append({"path": pname, "args": pargs, "env": penv})
    programs.sort(key=lambda program: program["path"])
    modes = [{"name": k, "args": v[0], "output": v[1] or ""} for k, v in corpus.MODES.items()]
    (out / "corpus.jsonl").write_text(
        "\n".join(map(compact, [{"modes": modes}, *programs])) + "\n", encoding="utf-8"
    )

    command = shlex.join([sys.executable, str(ROOT / "bootstrap/stage0/vibec0")])
    tasks = [(program, mode) for program in programs for mode in corpus.MODE_ORDER]

    def one(task):
        program, mode = task
        path = substitute(program["path"], actual)
        args = [substitute(a, actual) for a in program["args"]]
        env = {key: substitute(value, actual) for key, value in program["env"].items()}
        sha = corpus.run_one(command, path, args, env, mode, 0, 600, aliases=byte_aliases)
        return f"{mode} {sha} {program['path']}\n"

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        with (out / "corpus.sha256").open("w", encoding="utf-8") as hashes:
            for i, line in enumerate(pool.map(one, tasks), 1):
                hashes.write(line)
                if i % 500 == 0 or i == len(tasks):
                    print(f"Corpus: {i}/{len(tasks)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="new directory for the candidate data")
    parser.add_argument("--jobs", default=4, type=int)
    args = parser.parse_args()
    aliases = [(str(ROOT), "<VIBE>"), ("/opt/vibe", "<VIBE>")]
    os.environ["LC_ALL"] = "C"
    os.environ.pop("VIBE_CC", None)
    os.environ["VIBE_LIB"] = str(ROOT / "vibelang/stdlib")
    os.umask(0o022)
    args.out.mkdir()
    freeze_cli(args.out, aliases, args.jobs)
    freeze_corpus(args.out, aliases, args.jobs)


if __name__ == "__main__":
    main()
