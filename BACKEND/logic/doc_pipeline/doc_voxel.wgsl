// doc_voxel.wgsl — the GPU realization of the voxel doc volume.
//
// Inputs we already have:
//   - L0 page rasters  → a 2D texture ARRAY (one slice per page = the z-axis)
//   - L3 records       → instanced 3D boxes (x,y,z = page, w,h,d) with label-color +
//                        confidence-opacity uniforms
//
// The fragment shader does THREE things in one pass — the things a 2D pipeline can't:
//   1. BACKGROUND REMOVAL: the box IS the content region; outside the box is discarded.
//      Inside, a luminance threshold drops whitespace → only ink survives. No ML.
//   2. VOXEL MAPPING: page is the z-axis; instances live at z = page * step. A field
//      across pages is a column through the volume.
//   3. IMAGE AS TEXTURE SHADER VALUE: the raster is the texture; the structure is the
//      uniforms. color = texture(pages, vec3(uv, z)) * labelColor * opacity * keep.
//
// This file is well-formed WGSL but is NOT compiled in the dep-free test env — the
// data proof (mask / voxel scene / field columns) is in voxel.py + test_voxel.py.

struct Camera {
  view_proj: mat4x4f,
  bg_thresh: f32,     // luminance below this = whitespace → removed (background removal)
  _pad: vec3f,
};

struct Instance {            // one L3 ELEM → one instance
  offset: vec3f,            // x, y, z(=page*step)
  scale:  vec3f,            // w, h, d
  label_color: vec3f,       // OKLCH(label hue) → RGB on the CPU side
  opacity: f32,             // confidence / 255
  page_z: f32,              // which texture-array slice to sample
  _p: vec3f,
};

@group(0) @binding(0) var<uniform> cam: Camera;
@group(0) @binding(1) var<storage> instances: array<Instance>;
@group(0) @binding(2) var t_pages: texture_2d_array<f32>;
@group(0) @binding(3) var s: sampler;

struct VOut {
  @builtin(position) clip: vec4f,
  @location(0) uv: vec2f,         // 0..1 across the box face
  @location(1) label_color: vec3f,
  @location(2) opacity: f32,
  @location(3) page_z: f32,
};

// unit quad [0,1]×[0,1] in the XY plane, instanced per L3 box, placed at offset/scale in 3D
@vertex
fn vs(@builtin(vertex_index) vi: u32, @builtin(instance_index) ii: u32) -> VOut {
  let quad = array<vec2f, 4>(vec2f(0.0,0.0), vec2f(1.0,0.0), vec2f(0.0,1.0), vec2f(1.0,1.0));
  let q = quad[vi];
  let inst = instances[ii];
  let pos = vec3f(inst.offset.x + q.x * inst.scale.x,
                  inst.offset.y + q.y * inst.scale.y,
                  inst.offset.z);
  var out: VOut;
  out.clip = cam.view_proj * vec4f(pos, 1.0);
  out.uv = q;
  out.label_color = inst.label_color;
  out.opacity = inst.opacity;
  out.page_z = inst.page_z;
  return out;
}

@fragment
fn fs(in: VOut) -> @location(0) vec4f {
  // 3. IMAGE AS TEXTURE — sample this instance's page slice at the box UV
  let pix = textureSample(t_pages, s, vec2f(in.uv.x, 1.0 - in.uv.y), u32(in.page_z));
  // 1. BACKGROUND REMOVAL — luminance threshold drops whitespace inside the box;
  //    outside the box is never rasterized (instances ARE the content regions)
  let lum = dot(pix.rgb, vec3f(0.299, 0.587, 0.114));
  let keep = step(cam.bg_thresh, lum);
  let a = pix.a * in.opacity * keep;
  // label-color tints the kept ink (the L3 meaning painted onto the L0 pixels)
  return vec4f(pix.rgb * in.label_color, a);
}