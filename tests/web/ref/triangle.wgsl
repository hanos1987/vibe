struct VIn { @location(0) pos: vec3<f32>, @location(1) col: vec3<f32>, };
struct VOut { @builtin(position) pos: vec4<f32>, @location(0) col: vec3<f32>, };
@vertex fn vs(i: VIn) -> VOut {
  var o: VOut;
  o.pos = vec4<f32>(i.pos, 1.0);
  o.col = i.col;
  return o;
}
@fragment fn fs(o: VOut) -> @location(0) vec4<f32> {
  return vec4<f32>(o.col, 1.0);
}
