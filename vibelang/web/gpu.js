// gpu.js: WebGPU for VIBE programs. Each import is one WebGPU call.
//
//   const g = await gpu(canvas);
//   const r = await run(src, { imports: g.imports, onInstance: g.bind });
//   g.start();
//
// Modules "gpu" and "web" (see stdlib/web.vibe). Objects sit in one array and
// VIBE holds their index. Per frame the pass descriptor is reused; only the
// objects WebGPU returns are made.

// The adapter and device are the slow part of a cold start (two round trips to the GPU process).
// A page can start them in a classic script in <head>, before the modules load, and leave the
// promise in window.vibeDevice (see cli.py); this uses that promise when there is one.
export async function gpu(canvas) {
  if (!navigator.gpu) throw new Error("WebGPU is not available in this browser");
  const device = await (globalThis.vibeDevice ?? requestDevice());
  if (!device) throw new Error("WebGPU found no adapter");
  const ctx = canvas.getContext("webgpu");
  const format = navigator.gpu.getPreferredCanvasFormat();
  ctx.configure({ device, format, alphaMode: "opaque" });

  async function requestDevice() {
    const adapter = await navigator.gpu.requestAdapter();
    return adapter ? adapter.requestDevice() : null;
  }

  const FORMATS = [null, "float32", "float32x2", "float32x3", "float32x4", "unorm8x4"];
  const TOPO = ["triangle-list", "triangle-strip", "line-list", "point-list"];
  const CULL = ["none", "back", "front"];
  // usage: vertex, index, uniform, storage, each with COPY_DST (0x8)
  const USAGE = [0, 0x2c, 0x1c, 0x4c, 0x8c, 0x18c];
  const TEX_KIND = ["2d", "2d-array", "3d", "cube"];
  const TEX_FORMAT = [null, "rgba8unorm", "rgba16float", "rgba32float", "r32float",
    "r32uint", "rg32float", "r32sint", "depth32float"];
  const TEX_BYTES = [0, 4, 8, 16, 4, 4, 8, 4, 4];
  const td = new TextDecoder();

  const objs = [null];
  const put = (o) => objs.push(o) - 1;
  let memory = null;
  let table = null;
  let dv = null;
  let u8 = null;
  let input = 0;
  let frameFn = 0;
  let fn = null;
  let last = null;
  let pending = "";
  let attrs = [];
  let layouts = [];
  let depthUsed = false;
  let depthView = null;
  let depthW = 0;
  let depthH = 0;
  let enc = null;
  let pass = null;
  let rec = null; // where the draw calls go: the pass, or a bundle while it is recorded
  let bundleEnc = null;
  const bundleList = [null];
  const subs = [null];
  const depthAtt = { view: null, depthClearValue: 1, depthLoadOp: "clear", depthStoreOp: "store" };
  const color = { view: null, clearValue: { r: 0, g: 0, b: 0, a: 1 }, loadOp: "clear", storeOp: "store" };
  const cv = color.clearValue;
  const passDesc = { colorAttachments: [color] };
  const times = new Float64Array(600);
  const probe = { times, count: 0 };
  globalThis.__vibeFrames = probe;
  const shaderReports = [];
  globalThis.__vibeWgsl = shaderReports;
  const frameLimit = Number(new URLSearchParams(location.search).get("frames"));
  const fixedClock = Number.isSafeInteger(frameLimit) && frameLimit > 0;

  // memory.grow detaches the old buffer, so the views are remade when it changes
  function views() {
    if (memory && (!dv || dv.buffer !== memory.buffer)) {
      dv = new DataView(memory.buffer);
      u8 = new Uint8Array(memory.buffer);
    }
    return dv;
  }

  function ensureDepth() {
    if (depthView && depthW === canvas.width && depthH === canvas.height) return;
    const tex = device.createTexture({
      size: [canvas.width, canvas.height],
      format: "depth24plus",
      usage: 0x10,
    });
    depthView = tex.createView();
    depthW = canvas.width;
    depthH = canvas.height;
  }

  function bind(instance) {
    memory = instance.exports.memory;
    table = instance.exports.__indirect_function_table;
    views();
  }

  // Input block: key flags at 0..255, then f32 x, y, dx, dy, wheel and s32 buttons.
  // A key released before the frame ran is cleared after that frame, so a quick tap is seen.
  const up = new Uint8Array(256);
  window.addEventListener("keydown", (e) => {
    if (!views() || !input) return;
    if ([32, 37, 38, 39, 40].includes(e.keyCode)) e.preventDefault();
    u8[input + (e.keyCode & 255)] = 1;
    up[e.keyCode & 255] = 0;
  });
  window.addEventListener("keyup", (e) => {
    up[e.keyCode & 255] = 1;
  });
  window.addEventListener("blur", () => up.fill(1));
  const addF32 = (off, v) => dv.setFloat32(off, dv.getFloat32(off, true) + v, true);
  function pointer(e) {
    if (!views() || !input) return false;
    const r = canvas.getBoundingClientRect();
    dv.setFloat32(input + 256, (e.clientX - r.left) * (canvas.width / r.width), true);
    dv.setFloat32(input + 260, (e.clientY - r.top) * (canvas.height / r.height), true);
    dv.setInt32(input + 276, e.buttons, true);
    return true;
  }
  canvas.addEventListener("pointerdown", (e) => {
    pointer(e);
    canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener("pointerup", pointer);
  canvas.addEventListener("pointermove", (e) => {
    if (!pointer(e)) return;
    addF32(input + 264, (e.movementX * canvas.width) / canvas.clientWidth);
    addF32(input + 268, (e.movementY * canvas.height) / canvas.clientHeight);
  });
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    if (pointer(e)) addF32(input + 272, e.deltaY);
  }, { passive: false });

  function tick(now) {
    if (!fixedClock || probe.count + 1 < frameLimit) requestAnimationFrame(tick);
    const t0 = performance.now();
    const dt = fixedClock ? 1000 / 60 : (last === null ? 16.7 : now - last);
    fn(fixedClock ? probe.count * dt : now, dt);
    last = now;
    const d = views();
    if (input && d) {
      d.setFloat32(input + 264, 0, true);
      d.setFloat32(input + 268, 0, true);
      d.setFloat32(input + 272, 0, true);
      for (let k = 0; k < 256; k++) {
        if (up[k]) u8[input + k] = up[k] = 0;
      }
    }
    times[probe.count % 600] = performance.now() - t0;
    probe.count += 1;
  }

  function endPass() {
    pass.end();
    subs[0] = enc.finish();
    device.queue.submit(subs);
    pass = null;
    enc = null;
    rec = null;
  }

  function readback(size, copy, unpack) {
    if (!Number.isSafeInteger(size) || size <= 0) return 0;
    const result = { state: 0, bytes: null };
    const staging = device.createBuffer({ size, usage: GPUBufferUsage.COPY_DST | GPUBufferUsage.MAP_READ });
    const commands = device.createCommandEncoder();
    copy(commands, staging);
    device.queue.submit([commands.finish()]);
    staging.mapAsync(GPUMapMode.READ).then(() => {
      result.bytes = unpack(new Uint8Array(staging.getMappedRange()));
      result.state = 1;
    }).catch((error) => {
      result.state = -1;
      console.error(String(error));
    }).finally(() => staging.destroy());
    return put(result);
  }

  function renderPipeline(sh, topo, cull, depth, vs, fs) {
    const desc = {
      layout: "auto",
      vertex: { module: objs[sh], entryPoint: vs, buffers: layouts },
      primitive: { topology: TOPO[topo], cullMode: CULL[cull] },
      fragment: { module: objs[sh], entryPoint: fs, targets: [{ format }] },
    };
    if (depth) {
      desc.depthStencil = { format: "depth24plus", depthWriteEnabled: true, depthCompare: "less" };
      depthUsed = true;
    }
    layouts = [];
    return put(device.createRenderPipeline(desc));
  }

  const textAt = (p, n) => td.decode(new Uint8Array(memory.buffer, p, n));

  const imports = {
    gpu: {
      gpu_src(p, n) {
        pending += textAt(p, n) + "\n";
      },
      gpu_shader() {
        const mod = device.createShaderModule({ code: pending });
        pending = "";
        const report = shaderReports.push(null) - 1;
        mod.getCompilationInfo().then((info) => {
          shaderReports[report] = Array.from(info.messages, ({type, lineNum, linePos, message}) =>
            ({type, lineNum, linePos, message}));
          for (const m of info.messages) {
            if (m.type === "error") console.error("WGSL line " + m.lineNum + ": " + m.message);
          }
        }).catch((error) => {
          shaderReports[report] = [{type: "error", message: String(error)}];
        });
        return put(mod);
      },
      gpu_attr(loc, fmt, off) {
        attrs.push({ shaderLocation: loc, format: FORMATS[fmt], offset: off });
      },
      gpu_vlayout(stride, inst) {
        layouts.push({ arrayStride: stride, stepMode: inst ? "instance" : "vertex", attributes: attrs });
        attrs = [];
      },
      gpu_pipeline(sh, topo, cull, depth) {
        return renderPipeline(sh, topo, cull, depth, "vs", "fs");
      },
      gpu_render_pipeline(sh, topo, cull, depth, vs, vn, fs, fn) {
        return renderPipeline(sh, topo, cull, depth, textAt(vs, vn), textAt(fs, fn));
      },
      gpu_buffer(size, usage) {
        return put(device.createBuffer({ size, usage: USAGE[usage] }));
      },
      gpu_write(buf, off, p, n) {
        device.queue.writeBuffer(objs[buf], off, memory.buffer, p, n);
      },
      gpu_bind(pipe, group, binding, buf) {
        const entries = [{ binding, resource: { buffer: objs[buf] } }];
        return put(device.createBindGroup({ layout: objs[pipe].getBindGroupLayout(group), entries }));
      },
      gpu_bind2(pipe, group, buf0, buf1) {
        const entries = [buf0, buf1].map((buf, binding) => ({ binding, resource: { buffer: objs[buf] } }));
        return put(device.createBindGroup({ layout: objs[pipe].getBindGroupLayout(group), entries }));
      },
      gpu_compute_pipeline(sh, p, n) {
        const entryPoint = textAt(p, n);
        return put(device.createComputePipeline({ layout: "auto", compute: { module: objs[sh], entryPoint } }));
      },
      gpu_compute_begin() {
        enc = device.createCommandEncoder();
        rec = pass = enc.beginComputePass();
      },
      gpu_dispatch(x, y, z) {
        rec.dispatchWorkgroups(x, y, z);
      },
      gpu_dispatch_indirect(buf, off) {
        rec.dispatchWorkgroupsIndirect(objs[buf], off);
      },
      gpu_compute_end: endPass,
      gpu_texture(kind, format, width, height, depthOrArrayLayers, mipLevelCount, usage) {
        const dimension = kind === 2 ? "3d" : "2d";
        return put(device.createTexture({ dimension, format: TEX_FORMAT[format],
          size: { width, height, depthOrArrayLayers }, mipLevelCount, usage }));
      },
      gpu_view(tex, kind, baseMipLevel, mipLevelCount, baseArrayLayer, arrayLayerCount) {
        const desc = { dimension: TEX_KIND[kind], baseMipLevel, mipLevelCount };
        if (kind !== 2) Object.assign(desc, { baseArrayLayer, arrayLayerCount });
        return put(objs[tex].createView(desc));
      },
      gpu_sampler(linear, repeat) {
        const filter = linear ? "linear" : "nearest";
        const addressMode = repeat ? "repeat" : "clamp-to-edge";
        return put(device.createSampler({ magFilter: filter, minFilter: filter,
          addressModeU: addressMode, addressModeV: addressMode, addressModeW: addressMode }));
      },
      gpu_bind_resources(pipe, group, p, count) {
        const mem = views();
        const entries = [];
        for (let i = 0; i < count; i++, p += 12) {
          const binding = mem.getUint32(p, true);
          const kind = mem.getInt32(p + 4, true);
          const obj = objs[mem.getInt32(p + 8, true)];
          entries.push({ binding, resource: kind === 0 ? { buffer: obj } : obj });
        }
        return put(device.createBindGroup({ layout: objs[pipe].getBindGroupLayout(group), entries }));
      },
      gpu_write_texture(tex, mipLevel, p, n, bytesPerRow, rowsPerImage, width, height, depthOrArrayLayers) {
        const texture = objs[tex];
        device.queue.writeTexture({ texture, mipLevel }, new Uint8Array(memory.buffer, p, n),
          { bytesPerRow, rowsPerImage }, { width, height, depthOrArrayLayers });
      },
      gpu_read_texture(tex, mipLevel, width, height, depthOrArrayLayers) {
        const texture = objs[tex];
        const row = TEX_BYTES[TEX_FORMAT.indexOf(texture.format)] * width;
        const stride = Math.ceil(row / 256) * 256;
        const rows = height * depthOrArrayLayers;
        return readback(stride * rows, (commands, buffer) => {
          commands.copyTextureToBuffer({ texture, mipLevel },
            { buffer, bytesPerRow: stride, rowsPerImage: height }, { width, height, depthOrArrayLayers });
        }, (mapped) => {
          const packed = new Uint8Array(row * rows);
          for (let y = 0; y < rows; y++) packed.set(mapped.subarray(y * stride, y * stride + row), y * row);
          return packed;
        });
      },
      gpu_read_buffer(buf, offset, size) {
        return readback(size, (commands, staging) => {
          commands.copyBufferToBuffer(objs[buf], offset, staging, 0, size);
        }, (mapped) => mapped.slice());
      },
      gpu_read_result(handle, p, cap) {
        const result = objs[handle];
        if (!result) return -1;
        if (result.state <= 0) return result.state;
        if (cap < result.bytes.length) return -2;
        new Uint8Array(memory.buffer, p, result.bytes.length).set(result.bytes);
        objs[handle] = null;
        return result.bytes.length;
      },
      gpu_destroy(handle) {
        objs[handle]?.destroy?.();
        objs[handle] = null;
      },
      gpu_frame_begin(r, g, b) {
        enc = device.createCommandEncoder();
        color.view = ctx.getCurrentTexture().createView();
        cv.r = r;
        cv.g = g;
        cv.b = b;
        if (depthUsed) {
          ensureDepth();
          depthAtt.view = depthView;
        }
        passDesc.depthStencilAttachment = depthUsed ? depthAtt : undefined;
        pass = enc.beginRenderPass(passDesc);
        rec = pass;
      },
      gpu_pipe(h) {
        rec.setPipeline(objs[h]);
      },
      gpu_bindg(group, h) {
        rec.setBindGroup(group, objs[h]);
      },
      gpu_vbuf(slot, h) {
        rec.setVertexBuffer(slot, objs[h]);
      },
      gpu_ibuf(h) {
        rec.setIndexBuffer(objs[h], "uint16");
      },
      gpu_draw(count, inst) {
        rec.draw(count, inst);
      },
      gpu_draw_idx(count, inst) {
        rec.drawIndexed(count, inst);
      },
      gpu_frame_end: endPass,
      // A bundle records draw calls once (the same pipe, bind, buffer and draw calls
      // as the frame would make). Between begin and end the draw calls above go into it.
      // Its pass format must match the frame's: depth when a pipeline uses depth.
      gpu_bundle_begin() {
        bundleEnc = device.createRenderBundleEncoder({
          colorFormats: [format],
          depthStencilFormat: depthUsed ? "depth24plus" : undefined,
        });
        rec = bundleEnc;
      },
      gpu_bundle_end() {
        const b = bundleEnc.finish();
        bundleEnc = null;
        rec = null;
        return put(b);
      },
      gpu_bundle_run(h) {
        bundleList[0] = objs[h];
        pass.executeBundles(bundleList);
      },
    },
    web: {
      web_run(f) {
        frameFn = f;
      },
      web_input(p) {
        input = p;
      },
    },
  };

  return {
    imports,
    bind,
    // after run(): starts the frame loop if the program called web_run
    start(instance) {
      if (instance) bind(instance);
      if (!frameFn) return;
      fn = table.get(frameFn);
      requestAnimationFrame(tick);
    },
  };
}
