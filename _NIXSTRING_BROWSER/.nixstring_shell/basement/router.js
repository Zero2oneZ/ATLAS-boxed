/**
 * router.js — client-side routing for the NIXSTRING_BROWSER shell.
 *
 * Routes are resolved locally in the chrome; content is rendered through the
 * cached GUI API (window.nixstring.render/mount). This keeps the shell fast
 * even when the backend is remote, because templates and themes are cached.
 *
 * Supported route schemes:
 *   /route/<name>            → mount rendered component named <name>
 *   atlas://<verb>/<args>    → dispatch to a local verb handler
 *   http(s)://...            → open in the webview / navigate the Electron view
 *   file://...               → local file
 */
(() => {
  const mount = document.getElementById('route-mount') || document.body;
  const urlInput = document.getElementById('url');

  // Escape a URL for use in an <iframe src="..."> attribute and reject active
  // schemes (javascript:/vbscript:/data:text/html) so a crafted url can't break
  // out of the attribute or execute script.
  function safeSrc(u) {
    const s = String(u == null ? '' : u);
    if (/^(javascript|vbscript|data:text\/html|data:image\/svg)/i.test(s)) return 'about:blank';
    return s.replace(/&/g, '&amp;').replace(/"/g, '%22').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  const routes = {
    'home': async () => {
      return nixstring.mount('card', {
        title: 'nixstring browser',
        body: 'Type a route, URL, or atlas:// command in the omnibar. Cached renders land here.'
      });
    },
    'theme': async () => {
      return nixstring.mount('card', {
        title: 'Theme Studio',
        body: 'Use nixstring.theme({accent:"#00d2d3"}) or call /gui/theme from the console.'
      });
    },
    'smart': async () => {
      return nixstring.mount('card', {
        title: 'Smart Browser',
        body: 'Embedding cache, semantic capture, and Nixi behavior live here.'
      });
    },
    'code': async (name = '') => {
      return nixstring.mount('codeblock', { code: `workspace: ${name || 'none'}` });
    },
    'explorer': async () => {
      const g = window.portalGateway;
      const info = g ? g.resolve(g.defaultSlug) : { url: 'http://127.0.0.1:7900/realtor-portal' };
      if (window.__atlas?.host_navigate) {
        window.__atlas.host_navigate(info.url);
        return { navigated: true, url: info.url };
      }
      const mount = document.getElementById('route-mount');
      if (mount) {
        mount.innerHTML = `<iframe src="${safeSrc(info.url)}" style="width:100%;height:100%;border:none;"></iframe>`;
      }
      return { mounted: true, url: info.url };
    },
    'archviz': async (slug = '') => {
      if (slug) {
        return nixstring.mount('archviz_listing', { slug });
      }
      // the standalone dashboard app was purged 2026-08-15 — listings live in the app
      return mountExternal('http://127.0.0.1:7000/yabs#archviz');
    },
    'room': async (design_id = '') => {
      return nixstring.mount('archviz_room_design', { design_id });
    },
    'socials': async () => { return mountExternal('http://127.0.0.1:7805/socials_dashboard.html'); },
    'portal': async () => { return mountExternal('http://127.0.0.1:7805/nixportal.html'); },
    'store': async () => { return mountExternal('http://127.0.0.1:7000/yabs#store'); },
    'mail': async () => { return mountExternal('http://127.0.0.1:7805/mail_hub.html'); },
    'gpu': async () => { return mountExternal('http://127.0.0.1:7805/gpu_pool.html'); },
    'automation': async () => { return mountExternal('http://127.0.0.1:7805/automation_hub.html'); },
    'ops': async () => { return mountExternal('http://127.0.0.1:7000/yabs#automation'); },
    'creator_hub': async () => { return mountExternal('http://127.0.0.1:7805/creator_hub.html'); },
    'bitwisex': async () => { return mountExternal('http://127.0.0.1:7805/bitwisex_hub.html'); },
    'settings': async () => { return mountExternal('http://127.0.0.1:7000/yabs#profile'); },
    'profile': async () => { return mountExternal('http://127.0.0.1:7000/yabs#profile'); },
    'onboarding': async () => { return mountExternal('http://127.0.0.1:7000/yabs#onboarding'); },
  };

  function mountExternal(url) {
    const mount = document.getElementById('route-mount');
    if (mount) {
      mount.innerHTML = `<iframe src="${safeSrc(url)}" style="width:100%;height:100%;border:none;"></iframe>`;
    }
    return { mounted: true, url };
  }

  async function resolve(path) {
    if (!path || path === '/') return routes.home();

    // External URL → hand off to Electron/webview navigation if available.
    if (/^(https?|file|atlas):\/\//.test(path)) {
      if (window.__atlas?.host_navigate) {
        window.__atlas.host_navigate(path);
        return { navigated: true, url: path };
      }
      if (path.startsWith('atlas://')) {
        return handleAtlas(path);
      }
      // Fallback: load the external URL as an iframe in #route-mount.
      const mount = document.getElementById('route-mount');
      if (mount) mount.innerHTML = `<iframe src="${safeSrc(path)}" style="width:100%;height:100%;border:none;"></iframe>`;
      return { mounted: true, url: path };
    }

    // Internal route: /name or /route/name
    let name = path.replace(/^\//, '').replace(/\?.*$/, '').split('/')[0];
    const handler = routes[name] || routes.home;
    const args = path.replace(/^\//, '').split('/').slice(1);
    return handler(...args);
  }

  async function handleAtlas(url) {
    const m = url.match(/^atlas:\/\/([^/]+)\/?(.*)$/);
    if (!m) return nixstring.mount('card', { title: 'bad atlas://', body: url });
    const verb = m[1];
    const args = m[2];
    if (verb === 'code') return routes.code(args);
    if (verb === 'theme') return routes.theme();
    if (verb === 'smart') return routes.smart();
    if (window.__atlas?.verbs?.[verb]) {
      return window.__atlas.verbs[verb](args);
    }
    return nixstring.mount('card', { title: 'atlas://' + verb, body: args || 'no args' });
  }

  function setRoute(path, push = true) {
    const clean = path.trim();
    window.__ATLAS_BROWSER.route = clean;
    document.body.dataset.route = clean.replace(/^\//, '').split('/')[0] || 'shell';
    if (push && history) {
      const hash = clean.startsWith('http') ? '#url=' + encodeURIComponent(clean) : '#' + clean;
      history.pushState({ route: clean }, '', hash);
    }
    updateStatus(clean);
    return resolve(clean);
  }

  function updateStatus(text) {
    const el = document.getElementById('bb-page-status');
    if (el) el.textContent = text;
    const dom = document.getElementById('bb-domain');
    if (dom) dom.textContent = text.split('/')[0] || 'nixstring://local';
  }

  // Omnibar + nav buttons.
  document.addEventListener('DOMContentLoaded', () => {
    const go = document.getElementById('go');
    if (go) go.addEventListener('click', () => setRoute(urlInput.value));
    if (urlInput) {
      urlInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') setRoute(urlInput.value);
      });
    }

    document.querySelectorAll('#omnibar button[data-nav]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const nav = btn.dataset.nav;
        if (nav === 'back') history.back();
        else if (nav === 'forward') history.forward();
        else if (nav === 'reload') setRoute(window.__ATLAS_BROWSER.route, false);
      });
    });

    window.addEventListener('popstate', (e) => {
      const path = (e.state?.route) || location.hash.replace(/^#/, '') || '/';
      setRoute(path, false);
    });

    // Initial route from hash, else honor the boot tab's url (e.g. the realtor portal).
    // Full http shelf-tab URLs are owned by tabs.js (iframe/BrowserView), so don't
    // re-resolve them here — only route internal/hash routes.
    const bootUrl = window.basementTabs?.list()?.[0]?.url;
    const initial = location.hash.replace(/^#/, '') ||
                     (bootUrl && !/^https?:\/\//.test(bootUrl) ? bootUrl : '/') ;
    setRoute(initial, false);
  });

  window.nixstringRouter = { setRoute, resolve, routes };
})();
