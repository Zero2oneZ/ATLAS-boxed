// atlas-browser · SVG Unified Runtime — DISABLED STUB
//
// The canonical deterministic renderer now lives in the Rust nixstring_renderer
// on :7810 and is driven by the inline script in chrome.html. This file is kept
// as a no-op placeholder so existing script tags do not 404. It exports a stub
// window.__svgRuntime for backward compatibility.

(() => {
  if (window.__svgRuntime) return;

  // Remove any legacy SVG overlay artifacts created by previous versions.
  const legacyIds = ['__svg_unified', 'spiral-core', 'spiral-mirror', 'vector-line', 'mirror-square'];
  for (const id of legacyIds) {
    const el = document.getElementById(id);
    if (el) el.remove();
  }

  window.__svgRuntime = {
    _unified: true,
    _disabled: true,
    setWdTime: () => {},
    getWdTime: () => 0,
    spawn: () => {},
    calcLight: () => '#000000',
    toggle: () => false,
    stats: () => ({ mouseVel: 0, activeSpirals: 0, maxSpirals: 0, visible: false, wdTime: 0 }),
  };
  console.log('[SVG Unified Runtime] disabled: deterministic Rust renderer is canonical');
})();
