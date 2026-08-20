// atlas-browser chrome · thin renderer controller
//
// This runs inside the chrome renderer (the page loaded from
// http://127.0.0.1:7805/browser/chrome). It cooperates with the Electron
// preload bridge (window.atlas) when a real BrowserView surface exists, and
// degrades gracefully when the browser chrome is operating standalone.

(() => {
  const atlas = window.atlas;
  if (!atlas) {
    console.warn('[chrome] window.atlas not available — running standalone');
  }

  const $ = (s) => document.querySelector(s);
  const $$ = (s) => document.querySelectorAll(s);

  // The current surface is the BrowserView tab this chrome frame is driving.
  // If none exists (standalone chrome), surface.id stays '0' and nav calls
  // are skipped.
  const surface = { id: '0', url: '', title: '', loading: false };
  let _surfaceReady = false;

  function updateOmnibar() {
    const urlInput = $('#url');
    if (urlInput && document.activeElement !== urlInput) {
      urlInput.value = (surface.url === 'about:blank' || !surface.url) ? '' : surface.url;
    }
  }

  function normalizeUrl(v) {
    v = String(v || '').trim();
    if (!v) return null;
    if (/^https?:\/\//i.test(v)) return v;
    if (/^(atlas|file|data|chrome|blob):/i.test(v)) return v;
    if (/^[\w-]+\.[\w.-]+/.test(v) && !/\s/.test(v)) return `https://${v}`;
    return `https://duckduckgo.com/?q=${encodeURIComponent(v)}`;
  }

  function hasTabSurface() {
    return atlas && typeof atlas.nav?.goto === 'function' && surface.id && surface.id !== '0';
  }

  function safeSrc(u) {
    const s = String(u == null ? '' : u);
    if (/^(javascript|vbscript|data:text\/html|data:image\/svg)/i.test(s)) return 'about:blank';
    return s.replace(/&/g, '&amp;').replace(/"/g, '%22').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function gotoUrl(url) {
    if (hasTabSurface()) {
      atlas.nav.goto(surface.id, url).catch((e) => console.warn('[chrome] nav.goto failed:', e.message));
    } else if (atlas?.tabs?.newTab) {
      atlas.tabs.newTab({ url, activate: true }).then((id) => {
        if (id) surface.id = id;
      }).catch((e) => console.warn('[chrome] newTab failed:', e.message));
    } else {
      // Standalone fallback: navigate the chrome iframe viewport or open externally.
      const viewport = $('#viewport');
      if (viewport && viewport.style.display !== 'none') {
        viewport.innerHTML = `<iframe src="${safeSrc(url)}" style="width:100%;height:100%;border:none;"></iframe>`;
      } else {
        window.open(url, '_blank');
      }
    }
  }

  function focusUrl() {
    const urlInput = $('#url');
    if (urlInput) {
      urlInput.focus();
      urlInput.select();
    }
  }

  const urlInput = $('#url');
  if (urlInput) {
    urlInput.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      const url = normalizeUrl(e.target.value);
      if (!url) return;
      surface.url = url; surface.title = url;
      gotoUrl(url);
    });
  }

  const goBtn = $('#go');
  if (goBtn && urlInput) {
    goBtn.addEventListener('click', () => {
      const url = normalizeUrl(urlInput.value);
      if (!url) return;
      surface.url = url; surface.title = url;
      gotoUrl(url);
    });
  }

  $$('#omnibar button[data-nav]').forEach((b) => {
    const action = b.dataset.nav;
    b.addEventListener('click', () => {
      if (!atlas?.nav?.[action]) {
        console.warn('[chrome] nav action not available:', action);
        return;
      }
      if (!hasTabSurface()) {
        console.warn('[chrome] no active tab surface for nav:', action);
        return;
      }
      atlas.nav[action](surface.id).catch((e) => console.warn('[chrome] nav.' + action + ' failed:', e.message));
    });
  });

  // Surface updates from main process (only meaningful with a BrowserView tab).
  if (atlas?.on) {
    atlas.on('surface:update', (info) => {
      _surfaceReady = true;
      if (info.url != null) surface.url = info.url;
      if (info.title != null) surface.title = info.title;
      if (info.loading != null) surface.loading = info.loading;
      if (info.tab_id != null) surface.id = info.tab_id;
      updateOmnibar();
      updateBottomBar();
    });

    atlas.on('tabs:changed', (tabs) => {
      const active = (tabs || []).find((t) => t.active);
      if (active) {
        _surfaceReady = true;
        surface.id = active.id;
        surface.url = active.url || '';
        surface.title = active.title || '';
        surface.loading = active.loading || false;
        updateOmnibar();
        updateBottomBar();
      }
    });
  }

  // ─── bottom bar controller ──────────────────────────────────────────────
  const bb = {
    smartChunks: 0,
    nixiStatus: 'idle',
    transformerCycle: 0,
    transformerPhase: false,
    orchestratorTick: 0,
    fireworksOn: false,
    webglOn: false,
    inspectorOpen: false,
    zoom: 100,
  };

  function updateBottomBar() {
    const t = surface;
    const secureEl = $('#bb-secure');
    const domainEl = $('#bb-domain');
    const statusEl = $('#bb-page-status');
    if (secureEl && domainEl) {
      if (t && t.url && t.url !== 'about:blank') {
        try {
          const u = new URL(t.url);
          const isSecure = u.protocol === 'https:';
          secureEl.textContent = isSecure ? '🔒' : '🔓';
          secureEl.classList.toggle('insecure', !isSecure);
          domainEl.textContent = u.hostname;
        } catch {
          secureEl.textContent = '⚪';
          secureEl.classList.remove('insecure');
          domainEl.textContent = t.url.slice(0, 60);
        }
      } else {
        secureEl.textContent = '⚪';
        secureEl.classList.remove('insecure');
        domainEl.textContent = 'nixstring://local';
      }
    }
    if (statusEl) statusEl.textContent = t?.loading ? 'loading…' : '';

    const smartEl = $('#bb-smart');
    if (smartEl) {
      smartEl.textContent = `🧠 ${bb.smartChunks}`;
      smartEl.classList.toggle('active', bb.smartChunks > 0);
    }
    const nixiEl = $('#bb-nixi');
    if (nixiEl) {
      nixiEl.textContent = `🌀 ${bb.nixiStatus}`;
      nixiEl.classList.toggle('active', bb.nixiStatus !== 'idle');
    }
    const transEl = $('#bb-transformer');
    if (transEl) {
      transEl.textContent = `⚙️ ${bb.transformerCycle} ${bb.transformerPhase ? 'T' : 'F'}`;
      transEl.classList.toggle('active', bb.transformerCycle > 0);
    }
    const orchEl = $('#bb-orch');
    if (orchEl) orchEl.textContent = `∞ ${bb.orchestratorTick || 0}`;

    const fireBtn = $('#bb-toggle-fireworks');
    const webglBtn = $('#bb-toggle-webgl');
    const inspBtn = $('#bb-toggle-inspector');
    if (fireBtn) fireBtn.classList.toggle('active', bb.fireworksOn);
    if (webglBtn) webglBtn.classList.toggle('active', bb.webglOn);
    if (inspBtn) inspBtn.classList.toggle('active', bb.inspectorOpen);

    const zoomEl = $('#bb-zoom');
    if (zoomEl) zoomEl.textContent = bb.zoom + '%';
  }

  const fireBtn = $('#bb-toggle-fireworks');
  if (fireBtn) {
    fireBtn.addEventListener('click', () => {
      bb.fireworksOn = !bb.fireworksOn;
      updateBottomBar();
      if (atlas?.emit) atlas.emit('fireworks:toggle', { on: bb.fireworksOn }).catch(() => {});
      if (window.__webglRouter && !window.__webglRouter._disabled) {
        window.__webglRouter.setEnabled(bb.webglOn && bb.fireworksOn);
      }
    });
  }

  const webglBtn = $('#bb-toggle-webgl');
  if (webglBtn) {
    webglBtn.addEventListener('click', () => {
      bb.webglOn = !bb.webglOn;
      updateBottomBar();
      const canvas = $('#webgl-overlay');
      if (canvas) canvas.style.display = bb.webglOn ? 'block' : 'none';
    });
  }

  const inspBtn = $('#bb-toggle-inspector');
  if (inspBtn) {
    inspBtn.addEventListener('click', () => {
      bb.inspectorOpen = !bb.inspectorOpen;
      document.body.classList.toggle('insp-closed', !bb.inspectorOpen);
      updateBottomBar();
      if (atlas?.inspector?.setOpen) {
        atlas.inspector.setOpen(bb.inspectorOpen).catch(() => {});
      }
    });
  }

  // Status push from main process
  if (atlas?.on) {
    atlas.on('bb:smart', ({ chunks }) => { bb.smartChunks = chunks; updateBottomBar(); });
    atlas.on('bb:nixi', ({ status }) => { bb.nixiStatus = status; updateBottomBar(); });
    atlas.on('bb:transformer', ({ cycle, phase }) => {
      bb.transformerCycle = cycle; bb.transformerPhase = phase; updateBottomBar();
    });
    atlas.on('bb:orch', ({ tick }) => { bb.orchestratorTick = tick; updateBottomBar(); });
    atlas.on('bb:progress', ({ pct }) => {
      const bar = $('#bb-progress');
      if (bar) {
        bar.classList.toggle('hidden', pct <= 0 || pct >= 100);
        const inner = bar.querySelector('.bar');
        if (inner) inner.style.width = pct + '%';
      }
    });
  }

  // ─── AI-powered mouse overlay (cursor_lens) ─────────────────────────────
  let cursorLensLoaded = false;
  function ensureCursorLens() {
    if (cursorLensLoaded) return Promise.resolve(window.atlasCursorLens);
    // In the Electron shell the cursor lens lives in a topmost WebContentsView,
    // so the chrome renderer DOM overlay would be duplicated and behind tabs.
    // Load the DOM overlay only in standalone browser mode (no atlas bridge).
    if (window.atlas) {
      console.log('[chrome] atlas bridge present; native cursor lens overlay handles ctrl+space');
      return Promise.resolve(null);
    }
    const base = window.__ATLAS_BROWSER?.api || 'http://127.0.0.1:7805';
    return new Promise((resolve) => {
      const css = document.createElement('link');
      css.rel = 'stylesheet';
      css.href = base + '/browser/static/cursor_lens/overlay.css';
      document.head.appendChild(css);
      const js = document.createElement('script');
      js.src = base + '/browser/static/cursor_lens/overlay.js';
      js.onload = () => {
        cursorLensLoaded = true;
        resolve(window.atlasCursorLens);
      };
      js.onerror = () => resolve(null);
      document.head.appendChild(js);
    });
  }

  // Keyboard shortcuts
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'l') {
      e.preventDefault();
      focusUrl();
      return;
    }
  });

  // cursor_lens overlay bootstraps itself from ctrl+space directly;
  // chrome.js just ensures the assets are loaded once per session.
  ensureCursorLens();

  // init
  updateBottomBar();
  updateOmnibar();
  console.log('[chrome] boot; window.atlas typeof =', typeof window.atlas);
})();
