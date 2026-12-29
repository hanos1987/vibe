"""Build the same example host with the hand-written shader for comparison."""

from pathlib import Path

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE.parents[1] / "examples" / "web"


def reference_host(name):
    source = (EXAMPLES / f"{name}.vibe").read_text(encoding="utf-8")
    generated = f'\\wgsl("../shaders/{name}.vibe")'
    if source.count(generated) != 1:
        raise ValueError(f"{name}.vibe needs one {generated} to build its reference")
    shader = HERE / "ref" / f"{name}.wgsl"
    return source.replace(generated, f'\\embed("{shader}")')
