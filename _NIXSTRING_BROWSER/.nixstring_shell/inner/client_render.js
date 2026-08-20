/**
 * client_render.js — Gradio-style cached GUI API for the NIXSTRING_BROWSER shell.
 *
 * The browser chrome talks to the local backend (or a remote nixstring node) to:
 *   - fetch registered components/templates
 *   - render a component by name with data substitutions
 *   - cache rendered output by CID so repeated renders are instant
 *   - apply theme updates and push them to the live DOM
 *
 * Exposed on window.nixstring.render / nixstring.theme / nixstring.inject.
 */
(() => {
  const API = window.__ATLAS_BROWSER?.api || '';
  const cache = window.__ATLAS_BROWSER?.cache || new Map();

  async function post(path, body) {
    const r = await fetch(API + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    return r.json();
  }

  async function get(path) {
    const r = await fetch(API + path);
    return r.json();
  }

  function _tpl(template, data) {
    return template.replace(/\$\{([^}]+)\}/g, (_, key) => {
      const k = key.trim();
      return data[k] !== undefined ? data[k] : '';
    });
  }

  function _cid(text) {
    // simple content hash for cache keying
    let h = 0;
    for (let i = 0; i < text.length; i++) {
      h = ((h << 5) - h + text.charCodeAt(i)) | 0;
    }
    return 'c' + Math.abs(h).toString(36);
  }

  const nixstring = window.nixstring || {
    health: () => get('/health'),

    components: () => get('/gui/component'),

    component: async (name) => {
      const r = await get('/gui/component/' + encodeURIComponent(name));
      return r;
    },

    render: async (template, data = {}, opts = {}) => {
      const cacheKey = template + '|' + JSON.stringify(data) + '|' + (opts.theme || '');
      const id = _cid(cacheKey);
      if (!opts.nocache && cache.has(id)) {
        return { ...cache.get(id), cached: true, cid: id };
      }
      const r = await post('/gui/render', { template, data, theme: opts.theme || 'auto' });
      if (r.html !== undefined) {
        cache.set(id, r);
      }
      return { ...r, cid: id };
    },

    mount: async (template, data = {}, opts = {}) => {
      const r = await nixstring.render(template, data, opts);
      const mount = opts.mount || document.getElementById('route-mount');
      if (!mount) return { ...r, mounted: false, error: 'no mount point' };
      const wrap = document.createElement('div');
      wrap.className = 'nixstring-rendered';
      wrap.dataset.cid = r.cid;
      wrap.innerHTML = window.innerSandbox ? window.innerSandbox.sanitize(r.html) : r.html;
      mount.innerHTML = '';
      mount.appendChild(wrap);
      return { ...r, mounted: true };
    },

    theme: async (spec) => {
      const r = await post('/gui/theme', spec || {});
      if (r.vars) {
        nixstring.applyTheme(r.vars, r.customCss);
      }
      return r;
    },

    applyTheme: (vars, customCss = '') => {
      const sb = window.innerSandbox;
      const root = [':root {'];
      for (const [k, v] of Object.entries(vars)) {
        const kk = sb ? sb.safeCssKey(k) : k;
        const vv = sb ? sb.safeCssValue(v) : v;
        if (kk) root.push(`  --${kk}: ${vv};`);
      }
      root.push('}');
      if (customCss) root.push(customCss);
      const style = document.getElementById('theme-style');
      if (style) style.textContent = root.join('\n');
      window.__ATLAS_BROWSER.theme = vars;
      window.dispatchEvent(new CustomEvent('nixstring:theme', { detail: vars }));
    },

    inject: (script, target = 'chrome') => post('/gui/inject', { script, target }),

    serve: () => get('/gui/serve'),
  };

  window.nixstring = nixstring;

  // Bootstrap theme from backend on load.
  document.addEventListener('DOMContentLoaded', async () => {
    try {
      const theme = await get('/gui/theme');
      if (theme.vars) nixstring.applyTheme(theme.vars, theme.vars.customCss || '');
    } catch (e) {
      console.warn('[nixstring] theme bootstrap failed', e);
    }
  });
})();
