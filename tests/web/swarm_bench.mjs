// swarm_bench.mjs: runs examples/web/swarm.vibe in Node, with stub "gpu" and "web" imports.
// No browser and no WebGPU. The harness times the VIBE frame callback (step_all, the stub
// write of the 640 KB matrix buffer and the view and projection setup), and it hashes the
// instance buffer so a change to the maths can be checked bit for bit.
//
//   node tests/web/swarm_bench.mjs [--frames=2000] [--warm=120] [--wasm=path]
//                                  [--dump=path] [--ref=path]
//
// Without --wasm the program is built first with python3 vibec --target=wasm.
// --dump writes the instance buffer after the last frame to a file. --ref reads such a file
// and reports how many bytes differ and the largest difference as f32 values.

import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const opts = Object.fromEntries(
  process.argv.slice(2).map((a) => {
    const m = a.match(/^--([^=]+)(?:=(.*))?$/);
    return [m[1], m[2] ?? true];
  }),
);
const FRAMES = Number(opts.frames ?? 2000);
const WARM = Number(opts.warm ?? 120);
const DT = 16.667; // ms, the step is fixed inside swarm.vibe, so this only feeds the callback
const BUF_BYTES = 640000; // 10,000 matrices of 16 f32

let wasmPath = opts.wasm;
if (!wasmPath) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "swarm-bench-"));
  wasmPath = path.join(dir, "swarm.wasm");
  execFileSync("python3", ["vibec", "examples/web/swarm.vibe", "--target=wasm", "-o", wasmPath], {
    cwd: root,
    stdio: "inherit",
  });
}
const bytes = fs.readFileSync(wasmPath);

// What the host (vibelang/web/gpu.js) does, without the GPU: handles are numbers, and the
// instance buffer is found by its size. gpu_write only records where the bytes are.
let memory = null;
let frameFn = 0;
let instPtr = -1;
let instWrites = 0;
let nextHandle = 1;
const gpu = {
  gpu_src() {},
  gpu_shader: () => nextHandle++,
  gpu_attr() {},
  gpu_vlayout() {},
  gpu_pipeline: () => nextHandle++,
  gpu_buffer: () => nextHandle++,
  gpu_write(buf, off, p, n) {
    if (n === BUF_BYTES) {
      instPtr = p;
      instWrites += 1;
    }
  },
  gpu_bind: () => nextHandle++,
  gpu_bind2: () => nextHandle++,
  gpu_frame_begin() {},
  gpu_pipe() {},
  gpu_bindg() {},
  gpu_vbuf() {},
  gpu_ibuf() {},
  gpu_draw() {},
  gpu_draw_idx() {},
  gpu_frame_end() {},
};
const web = {
  web_run(f) {
    frameFn = f;
  },
  web_input() {},
};
const vibe = {
  write: (fd, ptr, len) => len,
  exit(code) {
    throw new Error("exit " + code);
  },
  now: () => performance.now(),
  sys: () => -38n,
};

const { instance } = await WebAssembly.instantiate(bytes, { gpu, web, vibe });
memory = instance.exports.memory;
const table = instance.exports.__indirect_function_table;
instance.exports._start();
if (!frameFn) throw new Error("the program did not call web_run");
const frame = table.get(frameFn);

// one frame per call, timed around the callback only
const times = new Float64Array(FRAMES);
for (let k = 0; k < FRAMES; k++) {
  const t0 = performance.now();
  frame(k * DT, DT);
  times[k] = performance.now() - t0;
}

const timed = Array.from(times.subarray(WARM)).sort((a, b) => a - b);
const pick = (q) => timed[Math.min(timed.length - 1, Math.ceil(q * timed.length) - 1)];
const median = pick(0.5);
const p99 = pick(0.99);
const mean = timed.reduce((s, x) => s + x, 0) / timed.length;

const inst = new Uint8Array(memory.buffer, instPtr, BUF_BYTES);
const sha = crypto.createHash("sha256").update(inst).digest("hex");

if (opts.dump) fs.writeFileSync(opts.dump, inst);
let refReport = null;
if (opts.ref) {
  const ref = new Uint8Array(fs.readFileSync(opts.ref));
  let diffBytes = 0;
  let maxDiff = 0;
  const a = new Float32Array(inst.slice().buffer);
  const b = new Float32Array(ref.slice().buffer);
  for (let i = 0; i < BUF_BYTES; i++) if (inst[i] !== ref[i]) diffBytes += 1;
  for (let i = 0; i < a.length; i++) maxDiff = Math.max(maxDiff, Math.abs(a[i] - b[i]));
  refReport = { diffBytes, maxAbsDiff: maxDiff };
}

const report = {
  wasmBytes: bytes.length,
  frames: FRAMES,
  warmup: WARM,
  instWritesPerFrame: instWrites / FRAMES,
  medianMs: median,
  p99Ms: p99,
  meanMs: mean,
  minMs: timed[0],
  maxMs: timed[timed.length - 1],
  sha256: sha,
  ...(refReport ? { ref: refReport } : {}),
};
console.log(`wasm ${report.wasmBytes} B, ${FRAMES} frames (first ${WARM} warm-up)`);
console.log(`frame median ${median.toFixed(4)} ms, p99 ${p99.toFixed(4)} ms, mean ${mean.toFixed(4)} ms`);
console.log(`instance buffer sha256 ${sha}`);
if (refReport) console.log(`vs ref: ${refReport.diffBytes} bytes differ, max abs diff ${refReport.maxAbsDiff}`);
console.log("json " + JSON.stringify(report));
