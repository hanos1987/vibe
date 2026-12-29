#!/usr/bin/env python3
"""Browser check for the WebGPU examples (--target=web).

  python3 tests/web/test_gpu_browser.py

Builds triangle, cube and swarm and checks their 30th frames against builds
using the hand-written shaders in ref/. The native CDP driver opens all the
pages in one CPU-only SwiftShader browser, including the existing cube input
and single-file checks. Set VIBE_BROWSER_DRIVER=node for the old input checks.
"""

import json
import os
from pathlib import Path
import struct
import subprocess
import zlib

from ref_host import reference_host

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
VIBEC = os.path.abspath(os.environ.get("VIBE_TEST_VIBEC", os.path.join(ROOT, "vibec")))
EXAMPLES = os.path.join(ROOT, "examples", "web")
OUT = os.path.abspath(os.environ.get("VIBE_WEB_TEST_OUT", os.path.join(HERE, "out")))
WEBROOT = os.path.join(OUT, "gpu")
MJS = os.path.join(HERE, "browser_gpu.mjs")
VIBE_SRC = os.path.join(HERE, "browser_gpu.vibe")
VIBE_BIN = os.path.join(OUT, "browser_gpu")
DRIVER = os.environ.get("VIBE_BROWSER_DRIVER", "vibe")
SLOT = os.environ.get("VIBE_BROWSER_SLOT", "")
ICD = os.environ.get("VIBE_VK_ICD", "")

BG = (10, 20, 56)  # the clear colour, dark blue
REFERENCES = ("triangle", "cube", "swarm")
CUBE_COLOURS = {  # the six face colours in cube.vibe
    "red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255),
    "yellow": (255, 255, 0), "magenta": (255, 0, 255), "cyan": (0, 255, 255),
}
W, H = 800, 600
CHECKS = []


def check(name, ok, detail=""):
    CHECKS.append(ok)
    print("%s %s%s" % ("PASS" if ok else "FAIL", name, ("  (" + detail + ")") if detail and not ok else ""))


# ---- PNG ---------------------------------------------------------------------

def read_png(path):
    """Returns (width, height, bytes per pixel, pixel bytes) for an 8-bit RGB or RGBA PNG."""
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("%s is not a PNG" % path)
    pos = 8
    idat = b""
    w = h = bpp = None
    while pos < len(data):
        n, = struct.unpack(">I", data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if kind == b"IHDR":
            w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or interlace != 0 or ctype not in (2, 6):
                raise ValueError("unsupported PNG: depth %d type %d" % (depth, ctype))
            bpp = 3 if ctype == 2 else 4
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
    raw = zlib.decompress(idat)
    stride = w * bpp
    out = bytearray(h * stride)
    prev = bytearray(stride)
    p = 0
    for y in range(h):
        f = raw[p]
        line = bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + ((a + b) >> 1)) & 255
            elif f == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                line[i] = (line[i] + pred) & 255
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return w, h, bpp, out


class Image:
    def __init__(self, path):
        self.w, self.h, self.bpp, self.px = read_png(path)
        if (self.w, self.h) != (W, H):
            raise ValueError("%s is %dx%d, want %dx%d" % (path, self.w, self.h, W, H))

    def at(self, x, y):
        i = (y * self.w + x) * self.bpp
        return self.px[i], self.px[i + 1], self.px[i + 2]

    def patch_avg(self, x, y, r=3):
        n = 0
        s = [0, 0, 0]
        for yy in range(y - r, y + r + 1):
            for xx in range(x - r, x + r + 1):
                c = self.at(xx, yy)
                for k in range(3):
                    s[k] += c[k]
                n += 1
        return tuple(v / n for v in s)


def near(c, ref, tol):
    return max(abs(c[k] - ref[k]) for k in range(3)) <= tol


def is_bg(c):
    return near(c, BG, 40)


def diff_count(a, b, tol=8):
    n = 0
    for i in range(0, len(a.px), a.bpp):
        if max(abs(a.px[i + k] - b.px[i + k]) for k in range(3)) > tol:
            n += 1
    return n


def solid_count(img, x0=0, y0=0, x1=W, y1=H):
    n = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            if not is_bg(img.at(x, y)):
                n += 1
    return n


def dominant(c):
    names = ["red", "green", "blue"]
    k = max(range(3), key=lambda i: c[i])
    others = [c[i] for i in range(3) if i != k]
    ok = c[k] >= 120 and max(others) <= 0.5 * c[k]
    return names[k] if ok else None


# ---- build and run -----------------------------------------------------------

def build(src, out, extra=()):
    r = subprocess.run([VIBEC, src, "--target=web"] + list(extra) + ["-o", out],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("build failed (%s): %s" % (os.path.basename(src), r.stderr.strip()))


def browser_run():
    env = dict(os.environ)
    env.update({"CUDA_VISIBLE_DEVICES": "", "__NV_PRIME_RENDER_OFFLOAD": "0"})
    if ICD:
        env.update({"VK_ICD_FILENAMES": ICD, "VK_DRIVER_FILES": ICD})
    if DRIVER == "vibe":
        r = subprocess.run([VIBEC, VIBE_SRC, "-o", VIBE_BIN],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit("driver build failed:\n%s" % r.stderr.strip())
        prog = [VIBE_BIN]
    else:
        prog = ["node", MJS]
    cmd = ([SLOT, "--name", "vibe-gpu", "--"] if SLOT else []) + prog + [WEBROOT, OUT]
    if DRIVER == "vibe":
        cmd.append("--compare-wgsl")
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900, env=env)
    if r.returncode != 0:
        raise SystemExit("browser run failed (exit %d):\n%s" % (r.returncode, r.stderr.strip()))
    return json.loads(r.stdout.strip().splitlines()[-1])


def shot(report, name):
    path = os.path.join(OUT, name)
    if not os.path.exists(path):
        check("screenshot " + name, False, "missing")
        return None
    return Image(path)


def build_references():
    sources = Path(OUT) / "ref-hosts"
    sources.mkdir(parents=True, exist_ok=True)
    for name in REFERENCES:
        ref = sources / f"{name}.vibe"
        ref.write_text(reference_host(name), encoding="utf-8")
        build(os.path.join(EXAMPLES, f"{name}.vibe"), os.path.join(WEBROOT, f"{name}-generated"))
        build(str(ref), os.path.join(WEBROOT, f"{name}-reference"), ["-I", EXAMPLES])


def build_compute():
    build(os.path.join(EXAMPLES, "compute_array.vibe"), os.path.join(WEBROOT, "compute-array"))
    cpu = os.path.join(OUT, "compute-array-cpu")
    source = os.path.join(ROOT, "compiler", "tests", "shader", "cpu", "g11_compute_array.vibe")
    subprocess.run([VIBEC, source, "-o", cpu], check=True)
    return subprocess.check_output([cpu, "--dump"], text=True)


def compare_compute(report, expected):
    modules = report["wgsl"].get("compute-array", [])
    errors = [msg for module in modules for msg in module if msg["type"] == "error"]
    check(f"compute-array: {len(errors)} WGSL errors", bool(modules) and not errors, repr(errors))
    console = report["errors"].get("compute-array", [])
    check("compute-array: no console errors", not console, repr(console))
    check("compute-array: 30 texels across two layers match the CPU", report["compute"] == expected,
          repr(report["compute"]))


def compare_references(report):
    for name in REFERENCES:
        pages = (f"{name}-generated", f"{name}-reference")
        for page in pages:
            messages = report["wgsl"].get(page, [])
            errors = [m for shader in messages for m in shader if m["type"] == "error"]
            check(f"{page}: {len(errors)} WGSL errors", bool(messages) and not errors, repr(errors))
            console = report["errors"].get(page, [])
            check(f"{page}: no console errors", not console, repr(console))
            frames = report["frames"].get(page, {}).get("frames", 0)
            check(f"{page}: stopped at frame 30", frames == 30, str(frames))
        generated, reference = (shot(report, f"{page}.png") for page in pages)
        if generated is None or reference is None:
            continue
        total = over = changed = 0
        for x, y in zip(range(0, len(generated.px), generated.bpp), range(0, len(reference.px), reference.bpp)):
            diff = [abs(generated.px[x+c] - reference.px[y+c]) for c in range(3)]
            total += sum(diff)
            over += max(diff) > 2
            changed += any(diff)
        mean = total / (W * H * 3)
        percent = over * 100 / (W * H)
        detail = f"mean {mean:.6f}, over 2 levels {percent:.6f}%, changed {changed} pixels"
        check(f"{name}: {detail}", mean <= 1 and percent <= 0.5 and changed == 0)
        check(f"{name}: generated frame has drawn pixels", solid_count(generated) > 500)


def main():
    os.makedirs(OUT, exist_ok=True)
    build(os.path.join(EXAMPLES, "triangle.vibe"), os.path.join(WEBROOT, "triangle"))
    build(os.path.join(EXAMPLES, "cube.vibe"), os.path.join(WEBROOT, "cube"))
    build(os.path.join(EXAMPLES, "cube.vibe"), os.path.join(WEBROOT, "cube-single"), ["--single-file"])
    single = os.listdir(os.path.join(WEBROOT, "cube-single"))
    check("single-file build is index.html only", single == ["index.html"], repr(single))

    if DRIVER == "vibe":
        build_references()
        compute_output = build_compute()
    rep = browser_run()
    print("adapter: " + json.dumps(rep["adapter"]))
    check("adapter is not NVIDIA", rep["adapter"] is not None and "nvidia" not in json.dumps(rep["adapter"]).lower())
    check("no problems in the browser run", not rep["problems"], "; ".join(rep["problems"]))
    for page in ("triangle", "cube", "single"):
        errs = rep["errors"].get(page, [])
        check("no console errors on " + page, not errs, repr(errs[:3]))

    if DRIVER == "vibe":
        check("SwiftShader adapter", "swiftshader" in json.dumps(rep["adapter"]).lower())
        compare_references(rep)
        compare_compute(rep, compute_output)

    # Triangle
    tri = shot(rep, "triangle.png")
    if tri:
        check("triangle: background is dark blue", is_bg(tri.at(5, 5)), repr(tri.at(5, 5)))
        cx, cy = 400, 340  # centroid of the triangle in pixels
        corners = {"top": (400, 120), "bottom left": (160, 450), "bottom right": (640, 450)}
        want = {"top": "red", "bottom left": "green", "bottom right": "blue"}
        for name, (x, y) in corners.items():
            px = int(x + 0.2 * (cx - x))
            py = int(y + 0.2 * (cy - y))
            avg = tri.patch_avg(px, py)
            got = dominant(avg)
            check("triangle: %s corner is %s" % (name, want[name]), got == want[name], "%s avg %s" % (got, avg))
        mid = tri.at(cx, cy)
        check("triangle: centre is a mix", not is_bg(mid) and min(mid) >= 40, repr(mid))

    # Cube, spinning and at rest
    c1 = shot(rep, "cube-1.png")
    c2 = shot(rep, "cube-2.png")
    cp = shot(rep, "cube-paused.png")
    cp2 = shot(rep, "cube-paused-2.png")
    ck = shot(rep, "cube-after-keys.png")
    cd = shot(rep, "cube-after-drag.png")
    cw = shot(rep, "cube-after-wheel.png")
    if c1:
        centre = solid_count(c1, 300, 200, 500, 400)
        check("cube: centre region has the cube", centre >= 0.25 * 200 * 200, "%d pixels" % centre)
        found = {}
        for y in range(0, H, 2):
            for x in range(0, W, 2):
                c = c1.at(x, y)
                if is_bg(c):
                    continue
                for name, ref in CUBE_COLOURS.items():
                    if near(c, ref, 60):
                        found[name] = found.get(name, 0) + 1
                        break
        big = sorted(k for k, v in found.items() if v >= 75)
        check("cube: at least 3 face colours", len(big) >= 3, "found %s" % found)
    if c1 and c2:
        d = diff_count(c1, c2)
        check("cube: spins (500 ms apart differ)", d > 500, "%d pixels differ" % d)
    if cp and cp2:
        d = diff_count(cp, cp2)
        check("cube: paused (500 ms apart identical)", d <= 20, "%d pixels differ" % d)
    if cp and ck:
        d = diff_count(cp, ck)
        check("cube: arrow key turns the paused cube", d > 500, "%d pixels differ" % d)
    if ck and cd:
        d = diff_count(ck, cd)
        check("cube: mouse drag turns the cube", d > 500, "%d pixels differ" % d)
    if cd and cw:
        a0 = solid_count(cd)
        a1 = solid_count(cw)
        check("cube: wheel zooms (area changes)", a0 > 0 and abs(a1 - a0) > 0.05 * a0,
              "area %d -> %d" % (a0, a1))

    single_img = shot(rep, "cube-single.png")
    if single_img:
        found = set()
        for y in range(0, H, 4):
            for x in range(0, W, 4):
                c = single_img.at(x, y)
                for name, ref in CUBE_COLOURS.items():
                    if not is_bg(c) and near(c, ref, 60):
                        found.add(name)
        check("single-file cube: at least 3 face colours", len(found) >= 3, repr(sorted(found)))

    for page in ("triangle", "cube", "single"):
        s = rep["frames"].get(page)
        if s:
            print("frames %s: %d run, median %.3f ms, p99 %.3f ms" % (
                page, s["frames"], s["median_ms"], s["p99_ms"]))
    cube_frames = rep["frames"].get("cube") or {}
    check("cube: frame loop ran", cube_frames.get("frames", 0) >= 3, repr(cube_frames))

    print("\n%s: gpu-browser, %d checks" % ("ok" if all(CHECKS) else "failed", len(CHECKS)))
    return 0 if all(CHECKS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
