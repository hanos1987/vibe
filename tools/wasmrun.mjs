// Runs a VIBE wasm module in Node and exits with the program's code.
//
//   node tools/wasmrun.mjs prog.wasm
//
// stdout and stderr go to this process. The exit code is the program's code & 0xff,
// as on Linux.

import { run } from "../vibelang/web/vibe.js";

const file = process.argv[2];
if (!file) {
  process.stderr.write("usage: node tools/wasmrun.mjs prog.wasm\n");
  process.exitCode = 2;
} else {
  try {
    const r = await run(file);
    process.exitCode = r.code;
  } catch (e) {
    process.stderr.write("wasmrun: " + e.message + "\n");
    process.exitCode = 1;
  }
}
