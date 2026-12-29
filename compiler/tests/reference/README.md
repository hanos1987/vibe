# Frozen compiler reference

The reference was first captured from the Python stage 0 compiler on Linux x86-64. It has been
re-recorded since, when a change in compiler output was accepted. There are 153 CLI cases and
8,879 hashes for 683 corpus programs in 13 modes. The corpus uses seed 0, and the CLI cases
that invoke a C compiler were captured with GCC 13.3.0.

Build the checker and run it from the checkout:

```sh
mkdir -p build
./vibec compiler/tests/reference/reference.vibe -o build/reference-check
build/reference-check --jobs 2
```

The checker uses the native launcher and needs neither Python nor Node. The CLI cases that
test the C backend need GCC and its assembler and linker. Use `--vibec PATH` to check another
compiler. `--cli` or `--corpus` runs one suite. `--only TEXT` selects case names or corpus
paths.

`cli.jsonl` saves each command, setup, environment and expected exit code, stdout, stderr,
and output tree. The two streams are Base64 for byte fidelity. Each file in the tree has
its mode, size and SHA-256. `corpus.jsonl` lists the input paths and arguments for each mode.
`corpus.sha256` hashes the framed exit code, stdout, stderr, and any output file, in the same
order as the rows of `corpus.jsonl`. Temporary and checkout roots are replaced by markers
before comparing. The WebGPU example programs in `examples/web` that use `\wgsl` are not in
the corpus.

## Updating the reference on purpose

First run the checker against the current fixtures and review the differences. Once a
language change is accepted, run the same checker with the intended compiler and
`--record build/reference-candidate`. The path must be new. This writes candidate results
without touching the checked-in files.

```sh
build/reference-check --vibec /path/to/approved/vibec --jobs 2 \
  --record build/reference-candidate
diff -u compiler/tests/reference/cli.jsonl build/reference-candidate/cli.jsonl
diff -u compiler/tests/reference/corpus.sha256 build/reference-candidate/corpus.sha256
```

Review any changed stdout or stderr by decoding its Base64. Copy the reviewed result files
into the reference directory, then rerun the checker and record the language change and
compiler revision in the commit. To add a case, edit the corresponding input list first, then
record and review the new result. A new CLI row may use an empty `expected` object until
recording fills it in.

While stage 0 is available, `python3 compiler/tests/reference/freeze.py --out NEW-DIR --jobs 2`
can capture its outputs again. A later change approved against the native compiler can use
`--record` even after stage 0 is retired.
