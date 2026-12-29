// Opens the hello-world web builds in headless Chromium and reports what the page printed.
//
//   node tests/web/browser_hello.mjs <multi-dir> <single-file-dir> <out-dir>
//
// The multi-file build is served over HTTP on 127.0.0.1 (application/wasm for the module).
// The single-file build is opened as file://, which needs no server at all.
// Both pages run in one browser. Prints one JSON line with the results on stdout.
// Chromium is CPU only (--disable-gpu). Set VIBE_CHROME to use another binary.

import http from "node:http";
import { existsSync, statSync, createReadStream, mkdirSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { chromium } from "playwright";

const [webDir, singleDir, outDir] = process.argv.slice(2).map((p) => path.resolve(p));
if (!outDir) {
  console.error("usage: node tests/web/browser_hello.mjs <multi-dir> <single-dir> <out-dir>");
  process.exit(2);
}

mkdirSync(outDir, { recursive: true });

const CHROME = process.env.VIBE_CHROME || undefined;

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

async function check(browser, url, shot) {
  const page = await browser.newPage();
  const errors = [];
  page.on("console", (m) => {
    if (m.type() === "error") errors.push("console: " + m.text());
  });
  page.on("pageerror", (e) => errors.push("pageerror: " + e.message));
  await page.goto(url);
  await page.waitForFunction(() => document.body.hasAttribute("data-exit"), null, { timeout: 30000 });
  const result = {
    text: await page.textContent("#out"),
    exit: await page.getAttribute("body", "data-exit"),
    title: await page.title(),
    errors,
    screenshot: shot,
  };
  await page.screenshot({ path: shot });
  await page.close();
  return result;
}

const server = serve(webDir);
await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
const port = server.address().port;

const browser = await chromium.launch({
  executablePath: CHROME,
  headless: true,
  args: ["--disable-gpu"],
});
let report;
try {
  const multi = await check(
    browser,
    `http://127.0.0.1:${port}/index.html`,
    path.join(outDir, "hello-browser.png"),
  );
  const single = await check(
    browser,
    pathToFileURL(path.join(singleDir, "index.html")).href,
    path.join(outDir, "hello-browser-single.png"),
  );
  report = { multi, single };
} finally {
  await browser.close();
  server.close();
}
console.log(JSON.stringify(report));
