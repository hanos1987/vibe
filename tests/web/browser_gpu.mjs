// Drives the WebGPU examples (triangle and cube, built with --target=web) in one Chromium.
//
//   node tests/web/browser_gpu.mjs <web-root> <out-dir>
//
// web-root holds triangle/ and cube/ (each one an index.html build). It is served over
// HTTP on 127.0.0.1, which is a secure context, so navigator.gpu exists. Both pages run in
// the same browser. The screenshots go to out-dir; the checks on their pixels are made by
// test_gpu_browser.py. Prints one JSON line on stdout.
//
// Chromium is the full build, not the headless shell, with WebGPU on SwiftShader (CPU).
// Set VIBE_CHROME to use another binary. The python test sets the Vulkan and ANGLE
// environment; this script does not start a GPU or a second browser.

import http from "node:http";
import { existsSync, statSync, createReadStream, mkdirSync } from "node:fs";
import path from "node:path";
import { chromium } from "playwright";

const [webRoot, outDir] = process.argv.slice(2).map((p) => path.resolve(p));
if (!outDir) {
  console.error("usage: node tests/web/browser_gpu.mjs <web-root> <out-dir>");
  process.exit(2);
}
mkdirSync(outDir, { recursive: true });

const CHROME = process.env.VIBE_CHROME || undefined;
const ARGS = [
  "--enable-unsafe-webgpu",
  "--enable-features=Vulkan",
  "--use-vulkan=swiftshader",
  "--use-webgpu-adapter=swiftshader",
  "--use-angle=swiftshader",
];

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".wasm": "application/wasm",
};

// A static file server for one directory. Refuses paths that leave it.
function serve(root) {
  const base = path.resolve(root);
  return http.createServer((req, res) => {
    let rel = decodeURIComponent(new URL(req.url, "http://127.0.0.1").pathname);
    if (rel.endsWith("/")) rel += "index.html";
    const file = path.resolve(base, "." + rel);
    if (!file.startsWith(base + path.sep) || !existsSync(file) || !statSync(file).isFile()) {
      res.writeHead(404, { "Content-Type": "text/plain" });
      res.end("not found");
      return;
    }
    res.writeHead(200, { "Content-Type": TYPES[path.extname(file)] || "application/octet-stream" });
    createReadStream(file).pipe(res);
  });
}

// Waits until the frame loop has run k frames, or the page says it cannot run.
async function waitFrames(page, k) {
  await page.waitForFunction(
    (n) => window.__vibeFrames && window.__vibeFrames.count >= n,
    k,
    { timeout: 60000 },
  ).catch(async (e) => {
    const text = await page.textContent("#out").catch(() => "");
    throw new Error("the frame loop did not start: " + (text || e.message));
  });
}

// Median and 99th percentile of the frame callback times, in ms (the last 600 frames).
async function frameStats(page) {
  return page.evaluate(() => {
    const f = window.__vibeFrames;
    const n = Math.min(f.count, 600);
    const a = Array.from(f.times.slice(0, n)).sort((x, y) => x - y);
    const at = (p) => a[Math.min(a.length - 1, Math.floor(p * a.length))];
    return { frames: f.count, sampled: n, median_ms: at(0.5), p99_ms: at(0.99) };
  });
}

async function openPage(browser, url, errors) {
  const page = await browser.newPage({ viewport: { width: 900, height: 700 } });
  page.on("console", (m) => {
    if (m.type() === "error") errors.push("console: " + m.text());
  });
  page.on("pageerror", (e) => errors.push("pageerror: " + e.message));
  await page.goto(url);
  return page;
}

const server = serve(webRoot);
await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
const port = server.address().port;
const base = `http://127.0.0.1:${port}`;

const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ARGS });
const report = { adapter: null, errors: {}, frames: {}, shots: {}, problems: [] };
try {
  // Triangle: one frame loop, one screenshot.
  const triErrors = [];
  report.errors.triangle = triErrors;
  const tri = await openPage(browser, `${base}/triangle/`, triErrors);
  await waitFrames(tri, 3);
  // Which adapter WebGPU picked. The python test fails if it is not SwiftShader.
  report.adapter = await tri.evaluate(async () => {
    const a = await navigator.gpu.requestAdapter();
    const i = a.info || {};
    return { vendor: i.vendor, architecture: i.architecture, device: i.device, description: i.description };
  });
  const triShot = path.join(outDir, "triangle.png");
  await tri.locator("#gpu").screenshot({ path: triShot });
  report.shots.triangle = triShot;
  report.frames.triangle = await frameStats(tri);
  await tri.close();

  // Cube: spin, pause, keys, drag and wheel, each followed by a screenshot.
  const cubeErrors = [];
  report.errors.cube = cubeErrors;
  const cube = await openPage(browser, `${base}/cube/`, cubeErrors);
  await waitFrames(cube, 3);
  const canvas = cube.locator("#gpu");
  await canvas.click({ position: { x: 20, y: 20 } }); // focus the page; the click does not move the cube
  const shot = async (name) => {
    const file = path.join(outDir, name);
    await canvas.screenshot({ path: file });
    report.shots[name] = file;
  };
  const box = await canvas.boundingBox();
  const cx = box.x + box.width / 2;
  const cy = box.y + box.height / 2;

  await cube.waitForTimeout(300);
  await shot("cube-1.png");
  await cube.waitForTimeout(500);
  await shot("cube-2.png"); // spinning: differs from cube-1.png

  await cube.keyboard.press("Space"); // pause
  await cube.waitForTimeout(300);
  await shot("cube-paused.png");
  await cube.waitForTimeout(500);
  await shot("cube-paused-2.png"); // paused: identical to cube-paused.png

  await cube.keyboard.down("ArrowRight"); // still paused: the arrow turns the cube
  await cube.waitForTimeout(300);
  await cube.keyboard.up("ArrowRight");
  await cube.waitForTimeout(150);
  await shot("cube-after-keys.png");

  await cube.mouse.move(cx, cy);
  await cube.mouse.down();
  await cube.mouse.move(cx + 150, cy, { steps: 15 });
  await cube.mouse.up();
  await cube.waitForTimeout(150);
  await shot("cube-after-drag.png");

  await cube.mouse.move(cx, cy);
  await cube.mouse.wheel(0, 300);
  await cube.waitForTimeout(250);
  await shot("cube-after-wheel.png");

  report.frames.cube = await frameStats(cube);
  await cube.close();

  // The single-file build: the same page with the runtime and the module inlined.
  const singleErrors = [];
  report.errors.single = singleErrors;
  const single = await openPage(browser, `${base}/cube-single/`, singleErrors);
  await waitFrames(single, 3);
  await single.waitForTimeout(300);
  const singleShot = path.join(outDir, "cube-single.png");
  await single.locator("#gpu").screenshot({ path: singleShot });
  report.shots["cube-single.png"] = singleShot;
  report.frames.single = await frameStats(single);
  await single.close();
} catch (e) {
  report.problems.push(String(e.message || e));
} finally {
  await browser.close();
  server.close();
}
console.log(JSON.stringify(report));
