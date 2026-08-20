/**
 * basement/tabs.js — tool-shelf + tabstrip layer.
 *
 * Salvaged from the legacy master chrome (chrome.js.bak) and adapted to the
 * backend-rendered .nixstring_shell basement/inner split. Manages the #tool-shelf
 * Explorer rail (per-shelf tab caches) and the #tabstrip (the tab bar). It does
 * NOT render web content; in Electron it drives main-process BrowserViews via
 * atlas.tabs.*, and standalone it loads shelf pages as iframes into #route-mount.
 *
 * The shelf caches are renderer-side only — there is no tabs:setShelf IPC (the
 * preload exposes atlas.tabs.{list,new,close,activate,onChanged}). The realtor
 * shelf resolves its portal URL through window.portalGateway (._gateway gate, LAW 0)
 * so the :7900 origin is single-sourced there.
 */
(() => {
  const atlas = window.atlas;
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => document.querySelectorAll(s);
  const el = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === 'class') n.className = v;
      else if (k.startsWith('on') && typeof v === 'function') n.addEventListener(k.slice(2), v);
      else if (v !== false && v != null) n.setAttribute(k, v);
    }
    for (const k of kids) n.append(k?.nodeType ? k : document.createTextNode(String(k)));
    return n;
  };

  const DEFAULT_SHELF = 'realtor';          // portal front-and-center on boot
  const state = {
    shelf: DEFAULT_SHELF,
    caches: {},    // shelf -> { tabs: [], activeTabId: null }
    tabs: [],
    activeTabId: null,
  };

  // Each shelf maps to a bin/home :7900 route. The :7900 base URL is sourced
  // exclusively from window.portalGateway (._gateway gate, LAW 0) — never hardcoded
  // here. The realtor shelf resolves the portal slug through the same gate.
  const SHELF_PATHS = {
    nixstring: '/',
    feed: '/feed',
    builder: '/builder',
    annotate: '/atlas_screen_annotate.html',
    clans: '/hub',
    tools: '/toolboxes',
    theme: '/theme',
    net: '/net',
    nixi_annotate: '/nixi_annotate',
    socials: 'http://127.0.0.1:7805/socials_dashboard.html',
    settings: 'http://127.0.0.1:7000/yabs#profile',
    portal: 'http://127.0.0.1:7805/nixportal.html',
    store: 'http://127.0.0.1:7000/yabs#store',
    mail: 'http://127.0.0.1:7805/mail_hub.html',
    gpu: 'http://127.0.0.1:7805/gpu_pool.html',
    automation: 'http://127.0.0.1:7805/automation_hub.html',
    bitwisex: 'http://127.0.0.1:7805/bitwisex_hub.html',
    creator_hub: 'http://127.0.0.1:7805/creator_hub.html',
    profile: 'http://127.0.0.1:7000/yabs#profile',
    onboarding: 'http://127.0.0.1:7000/yabs#onboarding',
  };

  function shelfUrl(shelf) {
    const g = window.portalGateway;
    if (shelf === 'realtor') {
      return g ? g.resolve(g.defaultSlug).url : null;
    }
    const path = SHELF_PATHS[shelf] || '/';
    // Absolute URLs (e.g. socials/settings surfaces) pass through as-is
    if (typeof path === 'string' && path.startsWith('http')) return path;
    const base = g ? g.portalBase : null;
    return base ? base + path : null;
  }

  function ensureCache(shelf) {
    if (!state.caches[shelf]) state.caches[shelf] = { tabs: [], activeTabId: null };
    return state.caches[shelf];
  }
  function currentCache() { return ensureCache(state.shelf); }

  function setShelf(name) {
    if (state.shelf === name) return;
    state.caches[state.shelf].activeTabId = state.activeTabId;
    state.shelf = name;
    const c = currentCache();
    state.tabs = c.tabs;
    state.activeTabId = c.activeTabId;
    renderShelf();
    renderTabs();
    // If the new shelf has no tabs yet, open its gateway tab.
    if (!c.tabs.length) newTab(shelfUrl(name), { focusUrl: false });
    else updateOmnibar();
  }

  function renderShelf() {
    $$('#tool-shelf .ts-btn[data-shelf]').forEach((b) => {
      const on = b.dataset.shelf === state.shelf;
      b.classList.toggle('on', on);
      if (on) b.setAttribute('aria-pressed', 'true'); else b.removeAttribute('aria-pressed');
    });
  }

  function renderTabs() {
    // Persist BEFORE the early return. renderTabs is the choke point every
    // mutation passes through, but it bails when the tabstrip element is absent
    // ("disabled in this chrome mode") — so persisting after that guard would
    // never fire in exactly the mode this runs in. Tab state must outlive the
    // window whether or not the strip is drawn.
    if (!restoring) persist();
    const strip = $('#tabstrip');
    if (!strip) return;
    strip.innerHTML = '';
    // THE GLOBAL STRIP (2026-08-02): every tab across every shelf, app tab
    // pinned first. A shelf-scoped strip hid the app the moment a site
    // opened — "no going back". Shelves still group NEW tabs; the strip
    // shows ALL of them.
    const all = [];
    const seenIds = new Set();
    const seenUrls = new Set();
    for (const [shelfName, c] of Object.entries(state.caches)) {
      for (const t of c.tabs) {
        // APP-AS-TAB: the app itself (?astab=1, /yabs) is the window's
        // document, not one tab among many. The strip must NOT echo it —
        // a green "Nixzlab" pill above the topnav was pure noise. Web tabs
        // still render.
        const u = t.url || '';
        if (/astab=1|#astab|\/yabs(\?|#|$)/.test(u)) continue;
        // Dedupe: the same tab arrives via native merge + persist restore +
        // per-shelf caches — without this the strip fills with triples.
        // URL key strips BOTH query and hash: ?astab=1 and #astab are the
        // same tab.
        const key = t.id || '';
        const urlKey = u.split('#')[0].split('?')[0];
        if (urlKey && seenUrls.has(urlKey)) continue;
        if (key && seenIds.has(key)) continue;
        if (key) seenIds.add(key);
        if (urlKey) seenUrls.add(urlKey);
        all.push({ ...t, _shelf: shelfName });
      }
    }
    // Empty strip = just the app open — the 26px bar with nothing in it is
    // pure chrome around the GUI. Auto-hide; it reappears the moment a real
    // web tab exists (the way back stays a web-tab property).
    strip.style.display = all.length ? '' : 'none';
    all.sort((a, b) => ((a.order || 0) - (b.order || 0)));
    const nativeActive = (window.__atlasActiveTabId) || state.activeTabId;
    for (const t of all) {
      const label = (t.title || t.url || 'tab');
      const btn = el('button', {
        class: 'strip-tab' + (t.id === nativeActive ? ' active' : ''),
        title: t.url || '',
        onclick: () => globalActivate(t.id),
      }, label.length > 26 ? label.slice(0, 26) + '…' : label);
      strip.appendChild(btn);
    }
    updateOmnibar();
  }

  // Activate any tab regardless of which shelf cache holds it.
  function globalActivate(id) {
    for (const [shelfName, c] of Object.entries(state.caches)) {
      if (c.tabs.find(x => x.id === id)) {
        if (shelfName !== state.shelf) state.shelf = shelfName;
        for (const x of c.tabs) x.active = false;
        const t = c.tabs.find(x => x.id === id);
        t.active = true;
        c.activeTabId = id;
        state.activeTabId = id;
        window.__atlasActiveTabId = id;
        if (atlas?.tabs?.activate) atlas.tabs.activate(id).catch(() => {});
        pushNativeBounds();
        renderTabs();
        return;
      }
    }
    // Not in any cache yet (native-born) — activate natively anyway.
    if (atlas?.tabs?.activate) atlas.tabs.activate(id).catch(() => {});
    window.__atlasActiveTabId = id;
    pushNativeBounds();
    renderTabs();
  }

  function updateOmnibar() {
    const c = currentCache();
    const t = c.tabs.find((x) => x.active);
    const urlInput = $('#url');
    if (t && urlInput && document.activeElement !== urlInput) {
      urlInput.value = (t.url === 'about:blank' || !t.url) ? '' : t.url;
    }
  }

  // ── viewport loading (standalone iframe fallback) ──────────────────
  function safeSrc(u) {
    const s = String(u == null ? '' : u);
    if (/^(javascript|vbscript|data:text\/html|data:image\/svg)/i.test(s)) return 'about:blank';
    return s.replace(/&/g, '&amp;').replace(/"/g, '%22').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function loadIntoViewport(url) {
    if (atlas) return;                       // Electron BrowserView owns content
    const mount = document.getElementById('route-mount');
    if (!mount) return;
    mount.innerHTML = `<iframe src="${safeSrc(url)}" style="width:100%;height:100%;border:none;"></iframe>`;
  }

  function activateTab(id) {
    const c = currentCache();
    const t = c.tabs.find((x) => x.id === id);
    if (!t) return;
    for (const x of c.tabs) x.active = false;
    t.active = true;
    c.activeTabId = id;
    state.activeTabId = id;
    if (atlas?.tabs?.activate) atlas.tabs.activate(id).catch(() => {});
    else loadIntoViewport(t.url);
    pushNativeBounds();
    window.dispatchEvent(new CustomEvent('basement:tab:switch', { detail: { id, url: t.url } }));
    renderTabs();
  }

  // Native tabs float as WebContentsViews — the chrome owns WHERE they sit
  // (the content area under the strip). Pushed on activate/change/resize;
  // without this a freshly created tab is a 0×0 view that looks like a
  // failed load. FALLBACK (2026-08-02): in chrome modes where #route-mount
  // is absent or collapsed (0×0), the content area IS the window — a 0×0
  // push hides the tab entirely ("registered but not on screen").
  function pushNativeBounds() {
    if (!atlas?.tabs?.setBounds) return;
    const mount = document.getElementById('route-mount');
    let r = mount ? mount.getBoundingClientRect() : null;
    if (!r || r.width < 2 || r.height < 2) {
      // Full window MINUS the always-on strip — page content never slides
      // under the tabs.
      r = { left: 0, top: 26, width: window.innerWidth, height: window.innerHeight - 26 };
    }
    atlas.tabs.setVisible(true).catch(() => {});
    atlas.tabs.setBounds({ x: r.left, y: r.top, width: r.width, height: r.height }).catch(() => {});
  }
  window.addEventListener('resize', pushNativeBounds);

  function closeTab(id) {
    const c = currentCache();
    const idx = c.tabs.findIndex((x) => x.id === id);
    if (idx < 0 || c.tabs[idx].pinned) return;
    c.tabs.splice(idx, 1);
    if (c.activeTabId === id) {
      const next = c.tabs.find((x) => !x.pinned) || c.tabs[0];
      c.activeTabId = next ? next.id : null;
    }
    if (atlas?.tabs?.close) atlas.tabs.close(id).catch(() => {});
    renderTabs();
    if (c.activeTabId) activateTab(c.activeTabId);
  }

  let _tabSeq = 0;
  function newTab(url = '', opts = {}) {
    const c = currentCache();
    const id = 'tab-' + (++_tabSeq);
    c.tabs.push({ id, url, title: url, active: false, pinned: !!opts.pinned, loading: !!url });
    if (atlas?.tabs?.new) {
      atlas.tabs.new(url, { shelf: state.shelf }).catch(() => {});
    }
    activateTab(id);
    if (opts.focusUrl !== false) $('#url')?.focus();
    return id;
  }

  // ── omnibar ────────────────────────────────────────────────────────
  function normalizeUrl(v) {
    v = String(v || '').trim();
    if (!v) return null;
    if (/^(https?|file|atlas):\/\//i.test(v)) return v;
    if (/^[\w-]+\.[\w.-]+/.test(v) && !/\s/.test(v)) return `https://${v}`;
    return `https://duckduckgo.com/?q=${encodeURIComponent(v)}`;
  }

  function activeTab() { return currentCache().tabs.find((x) => x.active); }

  // ── WebContentsView layout reporting ─────────────────────────────────
  // Electron BrowserViews/WebContentsViews are native surfaces that float above
  // the chrome DOM. The renderer owns the layout: it tells main exactly where
  // the viewport is so the tab surface can be sized/positioned there.
  function reportBounds() {
    if (!atlas?.tabs?.setBounds) return;
    const viewport = document.getElementById('viewport') || document.getElementById('__nixstring_stack');
    if (!viewport) return;
    const rect = viewport.getBoundingClientRect();
    atlas.tabs.setBounds({
      x: Math.round(rect.x),
      y: Math.round(rect.y),
      width: Math.round(rect.width),
      height: Math.round(rect.height),
    }).catch(() => {});
  }

  document.addEventListener('DOMContentLoaded', () => {
    // Omnibar Enter / Go / nav buttons are owned by router.js + chrome.js.
    // tabs.js owns: shelf rail, tabstrip, and the new-tab button.
    const newTabBtn = $('#omnibar button[data-new-tab]');
    if (newTabBtn) newTabBtn.addEventListener('click', () => newTab());
    $$('#tool-shelf .ts-btn[data-shelf]').forEach((b) => {
      b.addEventListener('click', () => setShelf(b.dataset.shelf));
    });

    // Boot: open the default shelf's portal tab only when chrome is visible.
    const c = ensureCache(DEFAULT_SHELF);
    if (!c.tabs.length && document.body.classList.contains('chrome-visible')) {
      newTab(shelfUrl(DEFAULT_SHELF), { focusUrl: false });
    }

    // Position the native WebContentsView over the viewport.
    reportBounds();
    window.addEventListener('resize', () => { reportBounds(); });
    new MutationObserver(reportBounds).observe(document.body, { attributes: true, attributeFilter: ['class'], subtree: false });

    // Merge main-process tab list if present (Electron).
    if (atlas?.tabs?.list) {
      atlas.tabs.list().then((tabs) => {
        for (const t of (tabs || [])) {
          const cc = ensureCache(t.shelf || DEFAULT_SHELF);
          if (!cc.tabs.find((x) => x.id === t.id)) cc.tabs.push({ ...t, active: false });
        }
        renderShelf();
        renderTabs();
      }).catch(() => {});
    }
    if (atlas?.tabs?.onChanged) {
      atlas.tabs.onChanged((tabs) => {
        // Every incoming tab lands in ITS shelf's cache regardless of the
        // active shelf — the strip is global now; filtering by state.shelf
        // dropped the app tab (gui shelf) whenever another shelf was active.
        for (const inc of (tabs || [])) {
          const cc = ensureCache(inc.shelf || state.shelf);
          const existing = cc.tabs.find((x) => x.id === inc.id);
          if (existing) Object.assign(existing, inc);
          else cc.tabs.push({ ...inc, active: false });
        }
        renderTabs();
        pushNativeBounds();
      });
    }
  });

  // ── persistence ──────────────────────────────────────────────────────────
  // state.caches was in-memory only: every shelf's tab set died with the
  // window. For a research session whose whole value is cross-tab context that
  // is fatal — nothing survives long enough to become the inference point it
  // was gathered to be.
  //
  // Goes through :7805 (this origin), which proxies to :7000 — the same
  // one-origin rule as /gui/mcp. Two origins would hit CORS the moment this
  // stops being localhost.
  let restoring = false;
  const SCOPE_CASE = () => (window.ATLAS_CASE || 'default');
  let saveTimer = null;

  function persist() {
    // Debounced. Tab churn is bursty — open five results, close four — and a
    // POST per change is precisely how the previous daemon wrote 24k rows.
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      try {
        // Read from currentCache(), NOT state.tabs. newTab() pushes into
        // currentCache().tabs while state.tabs is only reassigned by setShelf,
        // so on a fresh boot they are different arrays — persisting state.tabs
        // overwrote the cache with an empty list and silently lost the tab.
        const c = currentCache();
        c.activeTabId = state.activeTabId || c.activeTabId;
        state.caches[state.shelf] = { tabs: c.tabs, activeTabId: c.activeTabId };
        fetch(`/gui/scope/${encodeURIComponent(SCOPE_CASE())}/tabs`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ caches: state.caches, shelf: state.shelf }),
        }).catch(() => {});      // a failed persist must never break browsing
      } catch (e) {}
    }, 1200);
  }

  async function restore() {
    restoring = true;
    try {
      const r = await fetch(`/gui/scope/${encodeURIComponent(SCOPE_CASE())}/state`);
      const j = await r.json();
      if (!j || !j.caches || !Object.keys(j.caches).length) return false;
      state.caches = j.caches;
      const c = j.caches[j.shelf];
      if (j.shelf && c) {
        state.shelf = j.shelf;
        state.tabs = c.tabs || [];
        state.activeTabId = c.activeTabId || null;
      }
      try { renderShelf(); } catch (e) {}
      try { renderTabs(); } catch (e) {}
      return true;
    } catch (e) { return false; }
    finally {
      restoring = false;
      // Always persist once after restore settles. The boot tab is created by
      // DOMContentLoaded while this fetch is still in flight, so its renderTabs
      // is suppressed by the guard — and nothing calls renderTabs again, so
      // without this the very first session never persists at all.
      persist();
    }
  }

  window.basementTabs = {
    create: newTab,
    switch: activateTab,
    close: closeTab,
    setShelf,
    list: () => [...currentCache().tabs],
    active: () => state.activeTabId,
    shelf: () => state.shelf,
    persist,
    restore,
  };

  restore();
})();