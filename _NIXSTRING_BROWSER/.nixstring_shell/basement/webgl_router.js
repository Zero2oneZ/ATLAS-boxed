// atlas-browser · WebGL Overlay Router — DISABLED STUB
//
// The deterministic SVG renderer is the canonical visual surface. WebGL/particle
// overlays are dormant until explicitly requested. This stub keeps the public API
// alive so chrome.js and other callers do not crash, but it creates no canvas and
// runs no animation loop.

(() => {
  if (window.__webglRouter) return;

  // Remove any legacy WebGL canvas artifacts created by previous versions.
  const legacy = document.getElementById('webgl-overlay');
  if (legacy) legacy.remove();

  window.__webglRouter = {
    _disabled: true,
    spawnFireworks() {},
    routePacket() {},
    setApiTexture(key, base64) {
      console.log('[webgl_router] disabled: api texture ignored:', key, base64?.slice?.(0, 20));
    },
    setEnabled() {},
    stats: () => ({ particles: 0, packets: 0 }),
  };

  console.log('[webgl_router] disabled: deterministic SVG renderer is canonical');
})();
