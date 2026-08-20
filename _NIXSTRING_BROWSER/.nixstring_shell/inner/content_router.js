/**
 * inner/content_router.js — routes content inside the viewport.
 *
 * Lives in the INNER layer. Decides what content gets rendered in the current tab.
 * The BASEMENT router decides which tab is active; this router decides what fills it.
 */
(() => {
  const handlers = {
    async component(name, data = {}) {
      if (!window.nixstring) return { ok: false, error: 'nixstring API not loaded' };
      return window.nixstring.mount(name, data, { mount: document.getElementById('route-mount') });
    },
    async raw(html) {
      return window.innerRender?.renderHtml(html, { title: 'raw' });
    },
    async url(url) {
      // Validate the URL through the inner sandbox gate before navigating —
      // blocks javascript:/vbscript:/data:text/html and bare schemes.
      if (window.innerSandbox && !window.innerSandbox.isSafeUrl(url)) {
        return { ok: false, error: 'unsafe url' };
      }
      if (window.__atlas?.host_navigate) {
        window.__atlas.host_navigate(url);
        return { ok: true, navigated: true, url };
      }
      return { ok: false, error: 'no webview navigation available' };
    },
  };

  async function render(type, payload) {
    const h = handlers[type];
    if (!h) return { ok: false, error: `unknown content type: ${type}` };
    return h(payload);
  }

  function register(type, fn) {
    handlers[type] = fn;
  }

  window.addEventListener('basement:tab:switch', async (e) => {
    const url = e.detail?.url;
    if (!url || url === 'about:blank') {
      await render('component', 'card');
      return;
    }
    if (/^https?:\/\//.test(url)) {
      await render('url', url);
    } else {
      await render('component', url.replace(/^\//, ''));
    }
  });

  window.innerContentRouter = { render, register, handlers };
})();
