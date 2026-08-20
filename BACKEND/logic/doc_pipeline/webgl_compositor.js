// webgl_compositor — client-side WebGL2 blitter for the layer cache manifest.
//
// Consumes the JSON manifest from layer_cache.serialize_manifest():
//   { blobs: { hex: { svg, format } }, layers: [ { hex, z, transform, mat3, opacity, blend, ... } ] }
//
// The cache win: each unique blob is rasterized once → one GL texture, keyed by hex.
// Per frame we only bind the texture + upload a mat3 + opacity and draw one quad per
// occurrence. Repeated glyphs (same hex across pages/frames) cost one rasterize, ever.
// Video = mutating transform/opacity on the SAME cached textures — no re-render.
//
// Mirrors rust/nixstring_transformer/src/layer.rs: Transform{tx,ty,rotate,scale_x,
// scale_y}, BlendMode, opacity, z_index. z-order IS op-order (painter's algorithm).
(function () {
  const VS = `#version 300 es
  in vec2 a_pos;             // unit quad [0,1]
  uniform mat3 u_transform;  // occurrence placement
  uniform vec2 u_res;        // viewport px
  out vec2 v_uv;
  void main(){
    vec3 p = u_transform * vec3(a_pos, 1.0);
    vec2 ndc = (p.xy / u_res) * 2.0 - 1.0;
    gl_Position = vec4(ndc.x, -ndc.y, 0.0, 1.0);   // flip Y for image space
    v_uv = vec2(a_pos.x, 1.0 - a_pos.y);
  }`;
  const FS = `#version 300 es
  precision highp float;
  in vec2 v_uv;
  uniform sampler2D u_tex;
  uniform float u_opacity;
  uniform int u_blend;      // 0 normal 1 multiply 2 screen 3 overlay 4 difference
  out vec4 frag;
  vec3 blend(vec3 s, vec3 d, int mode){
    if(mode==1) return s*d;
    if(mode==2) return s+d-s*d;
    if(mode==3) return mix(d, 1.0-2.0*(1.0-s)*(1.0-d), step(0.5,d));
    if(mode==4) return abs(d-s);
    return s;
  }
  void main(){
    vec4 c = texture(u_tex, v_uv);
    if(u_blend==0){ frag = c * u_opacity; return; }
    // compositing blends need the dest; approximate against opaque black for now
    frag = vec4(blend(c.rgb, vec3(0.0), u_blend), c.a * u_opacity);
  }`;
  const BLEND = { normal: 0, multiply: 1, screen: 2, overlay: 3, difference: 4 };

  async function rasterize(svg) {
    const blob = new Blob([svg], { type: 'image/svg+xml' });
    const url = URL.createObjectURL(blob);
    const img = new Image();
    img.decoding = 'async';
    await (img.src = url, img.decode());
    const c = document.createElement('canvas');
    c.width = img.naturalWidth || 1000; c.height = img.naturalHeight || 1414;
    c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
    URL.revokeObjectURL(url);
    return c;
  }

  function Compositor(gl, manifest) {
    this.gl = gl;
    this.layers = manifest.layers.slice().sort((a, b) => a.z - b.z);
    this.res = [gl.canvas.clientWidth || 1000, gl.canvas.clientHeight || 1414];
    this.tex = {}; this.ready = false;
    // one quad
    const vbo = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0,0, 1,0, 0,1, 1,1]), gl.STATIC_DRAW);
    this.vbo = vbo;
    // program
    const p = link(gl, gl.VERTEX_SHADER, VS, gl.FRAGMENT_SHADER, FS);
    this.prog = p;
    this.a_pos = gl.getAttribLocation(p, 'a_pos');
    this.u_t = gl.getUniformLocation(p, 'u_transform');
    this.u_res = gl.getUniformLocation(p, 'u_res');
    this.u_tex = gl.getUniformLocation(p, 'u_tex');
    this.u_op = gl.getUniformLocation(p, 'u_opacity');
    this.u_bl = gl.getUniformLocation(p, 'u_blend');
  }
  function link(gl, vsType, vsSrc, fsType, fsSrc) {
    const s = (t, src) => { const o = gl.createShader(t); gl.shaderSource(o, src); gl.compileShader(o);
      if (!gl.getShaderParameter(o, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(o)); return o; };
    const p = gl.createProgram();
    gl.attachShader(p, s(gl.VERTEX_SHADER, vsSrc)); gl.attachShader(p, s(gl.FRAGMENT_SHADER, fsSrc));
    gl.linkProgram(p); if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    return p;
  }

  Compositor.prototype.setManifest = function (manifest) {
    this.layers = manifest.layers.slice().sort((a, b) => a.z - b.z);
    this._blobs = manifest.blobs;
  };
  Compositor.prototype._upload = async function () {
    const gl = this.gl;
    for (const hex in this._blobs) {
      if (this.tex[hex]) continue;
      const canvas = await rasterize(this._blobs[hex].svg);
      const t = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, t);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, canvas);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      this.tex[hex] = t;
    }
    this.ready = true;
  };

  // mutate transform/opacity per frame (video), then draw — no re-rasterize
  Compositor.prototype.frame = function (layersOverride) {
    const gl = this.gl, layers = layersOverride || this.layers;
    gl.viewport(0, 0, gl.canvas.width, gl.canvas.height);
    gl.clearColor(0.02, 0.024, 0.031, 1.0); gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    gl.useProgram(this.prog);
    gl.uniform2f(this.u_res, this.res[0], this.res[1]);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.vbo);
    gl.enableVertexAttribArray(this.a_pos);
    gl.vertexAttribPointer(this.a_pos, 2, gl.FLOAT, false, 0, 0);
    for (const L of layers) {
      const t = this.tex[L.hex]; if (!t) continue;
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, t);
      gl.uniform1i(this.u_tex, 0);
      gl.uniformMatrix3fv(this.u_t, false, new Float32Array(L.mat3 || mat3of(L.transform)));
      gl.uniform1f(this.u_op, L.opacity);
      gl.uniform1i(this.u_bl, BLEND[L.blend] || 0);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
  };
  function mat3of(t) { // Transform dict → mat3 column-major
    const r = (t.rotate_deg || 0) * Math.PI / 180, c = Math.cos(r), s = Math.sin(r);
    return [c * (t.scale_x||1), s * (t.scale_x||1), 0,
            -s * (t.scale_y||1), c * (t.scale_y||1), 0,
            t.tx||0, t.ty||0, 1];
  }

  // public entry: mount on a canvas + manifest URL, start the render loop.
  async function mount(canvas, manifestUrl) {
    const gl = canvas.getContext('webgl2');
    const manifest = await (await fetch(manifestUrl)).json();
    const comp = new Compositor(gl, manifest);
    comp.setManifest(manifest);
    await comp._upload();
    function loop() { comp.frame(); requestAnimationFrame(loop); }
    requestAnimationFrame(loop);
    return comp;
  }

  window.atlasWebGLCompositor = { mount, Compositor, rasterize, BLEND };
})();