/**
 * inner/mcp_animator.js — MCP-driven content animator.
 *
 * Lives in the INNER layer. Receives animation instructions from the MCP layer
 * and applies them to rendered content in the viewport.
 */
(() => {
  const animations = new Map();
  let seq = 0;

  // Scope queries to the inner content layer (route-mount/viewport) so MCP
  // animations can't reach into the basement chrome and hijack it.
  function innerScope() {
    return document.getElementById('route-mount')
        || document.getElementById('viewport')
        || null;
  }

  function animate(selector, keyframes, opts = {}) {
    const root = innerScope();
    const els = root ? root.querySelectorAll(selector) : [];
    if (!els.length) return { ok: false, error: 'no elements matched' };
    const id = 'anim-' + (++seq);
    const duration = opts.duration || 300;
    const easing = opts.easing || 'ease';
    const iterations = opts.iterations || 1;
    const anims = [];
    els.forEach((el) => {
      const a = el.animate(keyframes, { duration, easing, iterations, fill: opts.fill || 'both' });
      anims.push(a);
    });
    animations.set(id, anims);
    return { ok: true, id, targets: els.length };
  }

  function stop(id) {
    const anims = animations.get(id);
    if (!anims) return { ok: false, error: 'unknown animation' };
    anims.forEach((a) => a.cancel());
    animations.delete(id);
    return { ok: true };
  }

  function pulse(selector, opts = {}) {
    return animate(selector, [
      { transform: 'scale(1)', opacity: 1 },
      { transform: 'scale(1.05)', opacity: 0.9 },
      { transform: 'scale(1)', opacity: 1 },
    ], { duration: 400, ...opts });
  }

  function fadeIn(selector, opts = {}) {
    return animate(selector, [
      { opacity: 0 },
      { opacity: 1 },
    ], { duration: 300, ...opts, fill: 'forwards' });
  }

  window.innerMcpAnimator = {
    animate,
    pulse,
    fadeIn,
    stop,
    list: () => Array.from(animations.keys()),
  };
})();
