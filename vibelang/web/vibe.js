// vibe.js: runs a VIBE WebAssembly module in Node 22 or in a browser.
//
//   import { run } from "./vibe.js";
//   const r = await run("./prog.wasm", { stdout: (t) => {} });
//   r.code   // what _start returned, or what exit() was given, & 0xff
//
// Host imports, module "vibe": write, exit, now, sys.
// Other modules come from opts.imports, e.g. { lib: { draw: fn } }.
// opts.onInstance(instance) runs after instantiation and before _start.

export class ExitError extends Error {
  constructor(code) {
    super("exit " + code);
    this.name = "ExitError";
    this.code = code;
  }
}

const isNode = typeof process !== "undefined" && process.versions?.node !== undefined;

function defaultOut() {
  if (isNode) return (t) => process.stdout.write(t);
  const pre = globalThis.document?.getElementById("out");
  return pre ? (t) => pre.append(t) : (t) => console.log(t);
}

const defaultErr = () => (isNode ? (t) => process.stderr.write(t) : (t) => console.error(t));

// Accepts a path or URL, a Response, bytes or a compiled module.
async function load(source) {
  if (source instanceof WebAssembly.Module) return source;
  if (typeof source === "string" || source instanceof URL) {
    if (!isNode) return compileResponse(await fetch(source));
    source = await (await import("node:fs/promises")).readFile(source);
  } else if (typeof Response !== "undefined" && source instanceof Response) {
    return compileResponse(source);
  }
  return WebAssembly.compile(source);
}

function compileResponse(res) {
  return WebAssembly.compileStreaming
    ? WebAssembly.compileStreaming(res)
    : res.arrayBuffer().then((b) => WebAssembly.compile(b));
}

// opts.args is accepted but not passed on yet: the module contract has no argv.
export async function run(source, opts = {}) {
  const out = opts.stdout ?? defaultOut();
  const err = opts.stderr ?? defaultErr();
  // With opts.stderr, a warning goes there too, as it does in Node (wasmrun.vibe reads it that way)
  const warn = isNode || opts.stderr ? (m) => err(m + "\n") : (m) => console.warn(m);
  const mem = { memory: null };
  // One decoder per output fd, so a split UTF-8 character keeps its own bytes.
  const dec = [new TextDecoder(), new TextDecoder()];
  const seen = new Set();

  const sys = (n, a, b, c) => {
    switch (n) {
      case 0: // read(fd, buf, count): stdin in Node, EOF in the browser
        if (a !== 0n) return -9n; // EBADF
        if (!isNode) return 0n;
        try {
          const fs = process.getBuiltinModule("node:fs");
          return BigInt(fs.readSync(0, new Uint8Array(mem.memory.buffer, Number(b), Number(c))));
        } catch (e) {
          return e.code === "EAGAIN" ? -11n : e.code === "EOF" ? 0n : -5n; // EAGAIN, EIO
        }
      case 35: { // nanosleep(req, rem): blocks the thread, so Node only
        if (!isNode) break;
        const dv = new DataView(mem.memory.buffer);
        const p = Number(a);
        const ms = Number(dv.getBigInt64(p, true)) * 1000 + Number(dv.getBigInt64(p + 8, true)) / 1e6;
        Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
        return 0n;
      }
      case 39: // getpid
        return 1n;
    }
    if (!seen.has(n)) {
      seen.add(n);
      warn("vibe: syscall " + n + " is not supported here (ENOSYS)");
    }
    return -38n; // ENOSYS
  };

  const host = {
    write(fd, ptr, len) {
      if (fd !== 1 && fd !== 2) return -9; // EBADF
      const i = fd - 1;
      const text = dec[i].decode(new Uint8Array(mem.memory.buffer, ptr, len), { stream: true });
      if (text) (i ? err : out)(text);
      return len;
    },
    exit(code) {
      throw new ExitError(code);
    },
    now: () => performance.now(),
    sys,
  };

  const imports = { vibe: host };
  for (const [name, fields] of Object.entries(opts.imports ?? {})) {
    imports[name] = { ...imports[name], ...fields };
  }

  const mod = await load(source);
  const missing = WebAssembly.Module.imports(mod)
    .filter(({ module, name }) => !(imports[module] && name in imports[module]))
    .map(({ module, name }) => module + "." + name);
  if (missing.length) throw new Error("vibe: the module needs imports the host lacks: " + missing.join(", "));

  const instance = await WebAssembly.instantiate(mod, imports);
  mem.memory = instance.exports.memory;
  // A host that needs the memory or table during _start (gpu.js) hooks in here.
  opts.onInstance?.(instance);

  let code;
  try {
    code = instance.exports._start() & 0xff;
  } catch (e) {
    if (!(e instanceof ExitError)) throw e;
    code = e.code & 0xff;
  } finally {
    for (let i = 0; i < 2; i++) {
      const rest = dec[i].decode();
      if (rest) (i ? err : out)(rest);
    }
  }
  return { code, instance, memory: mem.memory };
}
