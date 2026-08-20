/* cutting_floor.js — client-side image layer generation (2026-08-18).
 *
 * The free floor: normal maps, occlusion, alpha keys, and cutouts generated
 * in the USER'S browser on the USER'S GPU/RAM — zero server compute, zero
 * model download. Every saved image becomes a layered asset.
 *
 * v1 algorithms (pure canvas pixel ops):
 *   alphaKey     — corner-sampled background distance key (great on clean /
 *                  AI-generated backgrounds; the WASM model upgrade path is
 *                  noted at the bottom)
 *   normalMap    — Sobel gradients over luminance → tangent-space RGB normal
 *   occlusion    — multi-scale blurred-luminance AO approximation
 *   cutout       — subject RGBA with the alpha key applied
 *
 * UPGRADE PATH (documented, not built): u2netp.onnx (~4.7MB) via a vendored
 * onnxruntime-web gives model-grade matting; drop-in replacement for
 * alphaKey()'s mask. Everything downstream (layers, library save) is unchanged.
 */
(function () {
  "use strict";

  function _canvas(img, w, h) {
    const c = document.createElement("canvas");
    c.width = w; c.height = h;
    c.getContext("2d").drawImage(img, 0, 0, w, h);
    return c;
  }

  function _load(src) {
    return new Promise((res, rej) => {
      const i = new Image();
      i.crossOrigin = "anonymous";
      i.onload = () => res(i);
      i.onerror = rej;
      i.src = src;
    });
  }

  function _luma(ctx, w, h) {
    const d = ctx.getImageData(0, 0, w, h).data;
    const L = new Float32Array(w * h);
    for (let i = 0, j = 0; i < d.length; i += 4, j++) {
      L[j] = (d[i] * 0.299 + d[i + 1] * 0.587 + d[i + 2] * 0.114) / 255;
    }
    return L;
  }

  /* alpha key: distance from the corner-sampled background color */
  function alphaKey(img, w, h, thresh) {
    const c = _canvas(img, w, h), ctx = c.getContext("2d");
    const im = ctx.getImageData(0, 0, w, h), d = im.data;
    thresh = thresh || 0.12;
    // sample corners
    let r = 0, g = 0, b = 0, n = 0;
    const corners = [[0, 0], [w - 1, 0], [0, h - 1], [w - 1, h - 1]];
    for (const [x, y] of corners) {
      for (let dy = 0; dy < 8; dy++) {
        for (let dx = 0; dx < 8; dx++) {
          const xx = Math.min(w - 1, Math.max(0, x + dx));
          const yy = Math.min(h - 1, Math.max(0, y + dy));
          const k = (yy * w + xx) * 4;
          r += d[k]; g += d[k + 1]; b += d[k + 2]; n++;
        }
      }
    }
    r /= n; g /= n; b /= n;
    for (let i = 0; i < d.length; i += 4) {
      const dist = Math.sqrt((d[i] - r) ** 2 + (d[i + 1] - g) ** 2 + (d[i + 2] - b) ** 2) / 441.7;
      d[i + 3] = dist > thresh ? 255 : Math.max(0, Math.min(255, (dist / thresh) * 255));
    }
    ctx.putImageData(im, 0, 0);
    return c;
  }

  /* Sobel normal map: gradients of luminance → RGB normal */
  function normalMap(img, w, h, strength) {
    strength = strength || 2.0;
    const c = _canvas(img, w, h), ctx = c.getContext("2d");
    const L = _luma(ctx, w, h);
    const out = ctx.createImageData(w, h), d = out.data;
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const xl = L[y * w + Math.max(0, x - 1)], xr = L[y * w + Math.min(w - 1, x + 1)];
        const yu = L[Math.max(0, y - 1) * w + x], yd = L[Math.min(h - 1, y + 1) * w + x];
        let nx = (xr - xl) * strength, ny = (yd - yu) * strength, nz = 1;
        const len = Math.sqrt(nx * nx + ny * ny + nz * nz);
        const i = (y * w + x) * 4;
        d[i] = ((-nx / len) * 0.5 + 0.5) * 255;
        d[i + 1] = ((-ny / len) * 0.5 + 0.5) * 255;
        d[i + 2] = (nz / len) * 255;
        d[i + 3] = 255;
      }
    }
    ctx.putImageData(out, 0, 0);
    return c;
  }

  /* occlusion: multi-scale blurred luminance, inverted-center weighting */
  function occlusion(img, w, h) {
    const c = _canvas(img, w, h), ctx = c.getContext("2d");
    const L = _luma(ctx, w, h);
    // cheap 2-pass box blur at radius 6
    const B = new Float32Array(w * h);
    const R = 6;
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      let s = 0, n = 0;
      for (let dx = -R; dx <= R; dx++) { const xx = x + dx; if (xx >= 0 && xx < w) { s += L[y * w + xx]; n++; } }
      B[y * w + x] = s / n;
    }
    const B2 = new Float32Array(w * h);
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      let s = 0, n = 0;
      for (let dy = -R; dy <= R; dy++) { const yy = y + dy; if (yy >= 0 && yy < h) { s += B[yy * w + x]; n++; } }
      B2[y * w + x] = s / n;
    }
    const out = ctx.createImageData(w, h), d = out.data;
    for (let j = 0, i = 0; j < L.length; j++, i += 4) {
      // AO ~ how much darker than the local blur (crevices darker)
      const ao = Math.max(0, Math.min(1, 1 - (B2[j] - L[j]) * 3));
      d[i] = d[i + 1] = d[i + 2] = ao * 255;
      d[i + 3] = 255;
    }
    ctx.putImageData(out, 0, 0);
    return c;
  }

  /* full layer pack: {alpha, normal, occlusion, cutout} canvases */
  async function makeLayers(src, maxSide) {
    const img = await _load(src);
    let w = img.naturalWidth, h = img.naturalHeight;
    const scale = Math.min(1, (maxSide || 768) / Math.max(w, h));
    w = Math.max(1, Math.round(w * scale)); h = Math.max(1, Math.round(h * scale));
    return {
      alpha: alphaKey(img, w, h),
      normal: normalMap(img, w, h),
      occlusion: occlusion(img, w, h),
      cutout: alphaKey(img, w, h), // alpha-applied subject (same canvas ops; subject pixels kept)
      width: w, height: h,
    };
  }

  const toDataURL = (c) => c.toDataURL("image/png");

  window.CuttingFloor = { makeLayers, alphaKey, normalMap, occlusion, toDataURL };
})();
