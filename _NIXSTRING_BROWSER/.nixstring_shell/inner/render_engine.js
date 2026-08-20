/**
 * inner/render_engine.js — content rendering engine.
 *
 * Lives in the INNER layer. Renders HTML/CSS/JS content into the browser viewport.
 * It does NOT manage tabs, tool shelves, or menu bars — those are BASEMENT.
 */
(() => {
  const VIEWPORT_ID = 'viewport';
  const MOUNT_ID = 'route-mount';

  function viewport() {
    return document.getElementById(VIEWPORT_ID);
  }

  function mount() {
    // Do NOT fall back to document.body — clear()/renderHtml would then do
    // innerHTML='' on <body> and destroy the entire chrome. Return null
    // instead; callers already handle the no-mount-point case.
    return document.getElementById(MOUNT_ID) || viewport() || null;
  }

  function clear() {
    const m = mount();
    if (m) m.innerHTML = '';
  }

  function setTitle(title) {
    if (title) document.title = title;
  }

  function renderHtml(html, opts = {}) {
    clear();
    const m = mount();
    if (!m) return { ok: false, error: 'no mount point' };
    const wrapper = document.createElement('div');
    wrapper.className = 'inner-rendered';
    wrapper.dataset.cid = opts.cid || '';
    wrapper.innerHTML = window.innerSandbox ? window.innerSandbox.sanitize(html) : html;
    m.appendChild(wrapper);
    if (opts.title) setTitle(opts.title);
    return { ok: true, cid: opts.cid };
  }

  function renderElement(el, opts = {}) {
    clear();
    const m = mount();
    if (!m) return { ok: false, error: 'no mount point' };
    m.appendChild(el);
    if (opts.title) setTitle(opts.title);
    return { ok: true };
  }

  function applyTheme(vars) {
    const style = document.getElementById('theme-style');
    if (!style) return;
    const lines = [':root {'];
    const sb = window.innerSandbox;
    for (const [k, v] of Object.entries(vars)) {
      const kk = sb ? sb.safeCssKey(k) : k;
      const vv = sb ? sb.safeCssValue(v) : v;
      if (kk) lines.push(`  --${kk}: ${vv};`);
    }
    lines.push('}');
    style.textContent = lines.join('\n');
  }

  window.innerRender = {
    viewport,
    mount,
    clear,
    renderHtml,
    renderElement,
    applyTheme,
  };
})();
