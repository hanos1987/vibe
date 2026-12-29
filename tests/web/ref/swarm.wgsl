struct Cam { vp: mat4x4<f32>, };
@group(0) @binding(0) var<uniform> cam: Cam;
struct VIn { @location(0) pos: vec3<f32>, @location(1) col: vec3<f32>,
  @location(2) m0: vec4<f32>, @location(3) m1: vec4<f32>,
  @location(4) m2: vec4<f32>, @location(5) m3: vec4<f32>, };
struct VOut { @builtin(position) pos: vec4<f32>, @location(0) col: vec3<f32>, };
@vertex fn vs(i: VIn) -> VOut {
  var o: VOut;
  let model = mat4x4<f32>(i.m0, i.m1, i.m2, i.m3);
  o.pos = cam.vp * (model * vec4<f32>(i.pos, 1.0));
  o.col = i.col;
  return o;
}
@fragment fn fs(o: VOut) -> @location(0) vec4<f32> {
  return vec4<f32>(o.col, 1.0);
}
