/**
 * tab_views.js — real web browsing for the main GUI.
 *
 * The main GUI (:7000/yabs) is the command-and-control centre; the browser is a
 * tool serving it. So web content does NOT get its own window — it renders into
 * a rectangle the GUI reserves for it, and the GUI stays in charge of layout.
 *
 * Why not an iframe: the GUI used to render page tabs as <iframe src=…>, which
 * cannot load most of the web. Any site sending X-Frame-Options: DENY or a
 * frame-ancestors CSP refuses to frame — that is every bank, every DMV/RMV,
 * every login page, i.e. precisely the sites a research session needs. A
 * WebContentsView is a real browser context with no framing relationship to the
 * host page, so those headers do not apply.
 *
 * Positioning contract: the renderer owns layout and reports the pixel rect of
 * its pageview element via `tabs:bounds`. Main never guesses chrome height —
 * the GUI's own DOM is the single source of truth for where content goes.
 *
 * Security: these views host untrusted web content. They get NO preload, NO
 * node integration, and a separate session partition, so a page can never reach
 * `window.atlas` or the ipcRenderer bridge. The atlas preload belongs to the
 * chrome window only.
 *
 * Implements the channels ARENA/shell/preload/preload.js already declares:
 *   tabs:list · tabs:new · tabs:close · tabs:activate  → event tabs:changed
 *   nav:goto · nav:back · nav:forward · nav:reload
 * plus tabs:bounds and tabs:setVisible, which the renderer needs to place and
 * hide the view (a native view floats above the page — it must be hidden when
 * the GUI shows something else, or it covers the app).
 */
'use strict';

const { ipcMain, WebContentsView, shell, session } = require('electron');
const { EventEmitter } = require('events');

const PARTITION = 'persist:atlas-web';
const events = new EventEmitter();
const SOCIALS_HUB_URL = process.env.SOCIALS_HUB_URL || 'http://127.0.0.1:7828';

/** @type {Map<string, {id:string,view:any,url:string,title:string,shelf:string,locked?:boolean,platform?:string,label?:string,failed?:any}>} */
const tabs = new Map();
let order = [];
let activeId = null;
let visible = true;
let bounds = { x: 0, y: 0, width: 0, height: 0 };
let win = null;
let seq = 0;

const nextId = () => `wv-${Date.now().toString(36)}-${(++seq).toString(36)}`;

function serialize() {
  return order
    .map((id) => tabs.get(id))
    .filter(Boolean)
    .map((t) => ({
      id: t.id,
      url: t.url,
      title: t.title || t.url,
      shelf: t.shelf,
      active: t.id === activeId,
      canGoBack: safe(() => t.view.webContents.navigationHistory.canGoBack(), false),
      canGoForward: safe(() => t.view.webContents.navigationHistory.canGoForward(), false),
      loading: safe(() => t.view.webContents.isLoading(), false),
      failed: t.failed || null,
      locked: !!t.locked,
      platform: t.platform || '',
      label: t.label || '',
    }));
}

function safe(fn, dflt) { try { return fn(); } catch { return dflt; } }

function emit() {
  if (win && !win.isDestroyed()) {
    safe(() => win.webContents.send('tabs:changed', serialize()));
  }
}

// ═══════════════════════════════════════════════════════════════════════════
// Locked social-tab scraper (2026-08-18)
// Tabs marked `locked` + `platform` are treated as persistent social feeds.
// We scrape their DOM periodically for numeric badges and recent chat text,
// then push candidate notifications into the socials_hub DB on :7828.
// ═══════════════════════════════════════════════════════════════════════════
function lockedSocialTabs() {
  return [...tabs.values()].filter((t) => t.locked);
}

function socialScrapeExpr(platform) {
  return `(() => {
    const platform = ${JSON.stringify(platform)};
    const out = [];
    const seen = new Set();
    const add = (title, body, url) => {
      const key = (String(title) + '|' + String(body) + '|' + String(url)).slice(0, 400);
      if (seen.has(key)) return;
      seen.add(key);
      out.push({
        platform,
        title: String(title || '').slice(0, 200),
        body: String(body || '').slice(0, 500),
        url: String(url || location.href).slice(0, 500),
      });
    };
    // Title unread count: "(3) Instagram" or "3 notifications"
    const tm = document.title.match(/\((\d{1,3})\)/) || document.title.match(/(\d{1,3})\s+notifications?/i);
    if (tm) add(document.title, tm[1] + ' unread', location.href);
    // Numeric badge elements that are actually rendered
    const els = document.querySelectorAll('a, button, div, span, li, [role="button"], [role="link"]');
    for (const el of els) {
      const text = (el.innerText || '').trim();
      if (/^\d{1,3}$/.test(text) && text !== '0' && el.offsetParent) {
        const label = el.getAttribute('aria-label')
          || (el.closest('a, button, [role="button"], [role="link"]') || {}).getAttribute('aria-label')
          || document.title;
        add(label, text + ' unread', location.href);
      }
    }
    // Recent chat / message preview heuristics
    const chatSelectors = [
      '[role="listitem"]', '[data-testid="conversation"]', '[data-testid="message"]',
      '.message', '.chat', '.conversation', 'article', '[role="article"]'
    ];
    for (const sel of chatSelectors) {
      let i = 0;
      for (const el of document.querySelectorAll(sel)) {
        if (++i > 5) break;
        const txt = (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 220);
        if (txt.length > 8) add('Recent', txt, location.href);
      }
    }
    return out;
  })()`;
}

async function postSocialNotifications(items) {
  if (!items || !items.length) return;
  try {
    await fetch(`${SOCIALS_HUB_URL}/api/socials/notifications`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ user_id: 'anonymous', source: 'browser_tab', items }),
    });
  } catch (e) {
    // The socials_hub may not be running; do not let scraper errors break tabs.
    if (process.env.NODE_ENV !== 'production') console.error('[socials scrape post]', e);
  }
}

async function scrapeLockedSocialTabs() {
  const targets = lockedSocialTabs();
  if (!targets.length) return;
  const all = [];
  for (const t of targets) {
    if (!t.view || !t.view.webContents || t.view.webContents.isDestroyed()) continue;
    try {
      const raw = await t.view.webContents.executeJavaScript(socialScrapeExpr(t.platform || 'social'));
      if (Array.isArray(raw)) {
        for (const r of raw) {
          r.tab_id = t.id;
          r.account_id = t.label || t.platform || null;
          r.source = 'browser_tab';
          all.push(r);
        }
      }
    } catch (e) {
      if (process.env.NODE_ENV !== 'production') console.error('[socials scrape]', t.id, e);
    }
  }
  await postSocialNotifications(all);
}

// In containment mode (a chrome layer exists) the MAIN process owns the
// content area: window minus the chrome layer's height. A renderer pushing
// bounds measures its own view — the 26px chrome layer would hand every
// tab a 0-height rect ("not live", 2026-08-03).
function contentBounds() {
  if (!win || win.isDestroyed()) return { x: 0, y: 0, width: 0, height: 0 };
  const size = win.getContentSize();
  return { x: 0, y: chromeHeight, width: size[0], height: Math.max(0, size[1] - chromeHeight) };
}

/** Only the active tab is attached and only when the GUI says it is visible. */
function applyLayout() {
  if (chromeView) bounds = contentBounds();
  for (const t of tabs.values()) {
    const on = visible && t.id === activeId && bounds.width > 0 && bounds.height > 0;
    safe(() => t.view.setVisible(on));
    if (on) {
      safe(() => t.view.setBounds(bounds));
      // Raise the active view to the top of the z-order (last child wins).
      // setVisible alone loses to any plane that was added later — the app
      // tab rendered BENEATH a browser tab with the GUI answering clicks
      // through it (2026-08-02).
      if (win && !win.isDestroyed()) {
        safe(() => { win.contentView.removeChildView(t.view); win.contentView.addChildView(t.view); });
      }
      events.emit('tab-shown', t);
    }
  }
  // The chrome layer rides ABOVE whatever tab was just raised — the strip
  // must never slide under content.
  raiseChrome();
  // After chrome settles, broadcast layout-done so overlays (cursor-lens,
  // workbench) can re-raise themselves above it. Without this the chrome
  // swallows the top strip of a full-window overlay (2026-08-03).
  events.emit('layout-done');
}

// ── THE CHROME LAYER (2026-08-02) ────────────────────────────────────────
// The chrome (basement/index.html: strip + rails + omnibar) is a NATIVE
// WebContentsView pinned at the top of the window — not the window's base
// document. A document always loses z-order to native views; a chrome drawn
// in the document disappears under the first tab that raises. Contained:
// one window, chrome layer on top, tab views beneath it.
let chromeView = null;
let chromeHeight = 26;   // strip-only height; expands when the rails open

function raiseChrome() {
  if (!chromeView || !win || win.isDestroyed()) return;
  safe(() => { win.contentView.removeChildView(chromeView); win.contentView.addChildView(chromeView); });
}

function layoutChrome() {
  if (!chromeView || !win || win.isDestroyed()) return;
  const size = win.getContentSize();
  safe(() => chromeView.setBounds({ x: 0, y: 0, width: size[0], height: chromeHeight }));
}

function createChromeView(url) {
  if (chromeView) return chromeView;
  // Containment means the main process owns visibility too — tabs show
  // without waiting for a renderer to ask.
  visible = true;
  chromeView = new WebContentsView({
    webPreferences: {
      // Trusted: the chrome needs the atlas bridge to drive tabs.
      preload: require('path').join(__dirname, '..', 'preload', 'preload.js'),
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
      partition: PARTITION,
      webviewTag: false,
      transparent: true,
    },
  });
  safe(() => chromeView.setBackgroundColor('#00000000'));
  if (win && !win.isDestroyed()) win.contentView.addChildView(chromeView);
  layoutChrome();
  safe(() => chromeView.webContents.loadURL(url));
  chromeView.webContents.on('did-finish-load', () => { layoutChrome(); raiseChrome(); });
  return chromeView;
}

function attach(t) {
  const wc = t.view.webContents;
  const sync = () => {
    const live = safe(() => wc.getURL(), '') || '';
    // NEVER adopt the error page as the tab's identity. did-fail-load renders a
    // data: URL, and letting that become t.url meant the GUI's url bar, its
    // anchors and its promotes all recorded ~400 chars of encoded error HTML
    // instead of the page the user asked for — the real URL was lost, and the
    // case's chain of thought filled with the blob.
    if (live && !live.startsWith('data:')) t.url = live;
    const title = safe(() => wc.getTitle(), '') || '';
    if (title && !title.startsWith('data:')) t.title = title;
    emit();
  };
  wc.on('page-title-updated', sync);
  wc.on('did-navigate', sync);
  wc.on('did-navigate-in-page', sync);
  wc.on('did-stop-loading', sync);
  wc.on('did-start-loading', emit);

  // A failed load must surface as page state, not vanish. -3 is ABORTED, which
  // fires routinely on redirects and user-cancelled loads — not an error.
  wc.on('did-fail-load', (_e, code, desc, failedUrl, isMainFrame) => {
    if (!isMainFrame || code === -3) return;
    // Keep the tab pointed at what the user asked for. The error page is what
    // is DISPLAYED; failedUrl is what the tab IS, and anchors/promotes must
    // record the latter.
    if (failedUrl && !failedUrl.startsWith('data:')) t.url = failedUrl;
    t.title = `⚠ ${desc}`;
    t.failed = { code, desc, url: failedUrl };
    safe(() => wc.loadURL(
      'data:text/html;charset=utf-8,' + encodeURIComponent(
        `<body style="font:14px system-ui;background:#111;color:#ddd;padding:24px">
         <h3 style="margin:0 0 8px">Could not load</h3>
         <div style="opacity:.7">${desc} (${code})</div>
         <div style="opacity:.5;margin-top:8px;word-break:break-all">${failedUrl}</div></body>`)));
    emit();
  });

  // target=_blank and window.open become new tabs, not popup windows we do not
  // manage. External protocols (mailto:, tel:) go to the OS.
  wc.setWindowOpenHandler(({ url }) => {
    if (/^https?:/i.test(url)) { createTab(url, t.shelf); return { action: 'deny' }; }
    safe(() => shell.openExternal(url));
    return { action: 'deny' };
  });
}

function createTab(url, shelf, opts = {}) {
  const view = new WebContentsView({
    webPreferences: {
      // No preload, no node: this is untrusted web content and must never see
      // the atlas bridge. contextIsolation stays on for defence in depth.
      // TRUSTED tabs (the app itself — "the app as a tab", 2026-08-02) get
      // the shell preload so window.atlas exists inside the app tab. Only
      // main.js creates trusted tabs, and only for our own origin.
      preload: opts.trusted ? require('path').join(__dirname, '..', 'preload', 'preload.js') : undefined,
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
      partition: PARTITION,
      webviewTag: false,
    },
  });
  const t = { id: nextId(), view, url: url || 'about:blank', title: url || 'New tab', shelf: shelf || '' };
  tabs.set(t.id, t);
  order.push(t.id);
  if (win && !win.isDestroyed()) win.contentView.addChildView(view);
  attach(t);
  activeId = t.id;
  applyLayout();
  if (url) safe(() => view.webContents.loadURL(url));
  events.emit('tab-added', t);
  events.emit('tab-shown', t);
  emit();
  return t;
}

function closeTab(id) {
  const t = tabs.get(id);
  if (!t) return;
  safe(() => { if (win && !win.isDestroyed()) win.contentView.removeChildView(t.view); });
  safe(() => t.view.webContents.close());
  tabs.delete(id);
  order = order.filter((x) => x !== id);
  if (activeId === id) activeId = order[order.length - 1] || null;
  applyLayout();
  emit();
}

function normalize(v) {
  const s = String(v == null ? '' : v).trim();
  if (!s) return null;
  if (/^(https?|file|data|about):/i.test(s)) return s;
  // A bare host is a URL; anything with a space is a search.
  if (/^[\w-]+(\.[\w-]+)+(\/|$)/.test(s) && !/\s/.test(s)) return `https://${s}`;
  return `https://duckduckgo.com/?q=${encodeURIComponent(s)}`;
}

function activeTab() {
  return activeId ? tabs.get(activeId) : null;
}

function register(mainWindow) {
  win = mainWindow;

  const withTab = (a) => tabs.get(a && a.tab_id) || tabs.get(activeId);

  ipcMain.handle('tabs:list', () => serialize());

  // Ground truth for "registered but black" bugs: the per-view state as the
  // main process actually applied it — visibility and bounds per tab, plus
  // the child-view z-order (last = topmost).
  ipcMain.handle('tabs:debug', () => ({
    activeId, visible, bounds, chromeHeight,
    childOrder: win && !win.isDestroyed()
      ? win.contentView.children.map(v => {
          for (const [id, t] of tabs) if (t.view === v) return 'tab:' + id;
          if (v === chromeView) return 'CHROME';
          return 'other';
        })
      : [],
    tabs: [...tabs.values()].map(t => ({
      id: t.id,
      url: (t.url || '').slice(0, 60),
      visible: safe(() => t.view.isVisible(), '?'),
      bounds: safe(() => t.view.getBounds(), null),
    })),
  }));

  ipcMain.handle('tabs:new', (_e, a = {}) => {
    // SECURITY (2026-08-19): renderer-supplied `trusted` is IGNORED — a bridge
    // holder (or XSS in chrome/app tab) could mint a trusted tab pointing at a
    // data: URL and hold the full window.atlas bridge. Trusted tabs are created
    // only by main via createAppTab(). Renderers always get untrusted tabs.
    const t = createTab(normalize(a.url) || 'about:blank', a.shelf, { trusted: false });
    return { ok: true, tab_id: t.id, tabs: serialize() };
  });

  ipcMain.handle('tabs:close', (_e, a = {}) => { closeTab(a.tab_id); return { ok: true, tabs: serialize() }; });

  ipcMain.handle('tabs:activate', (_e, a = {}) => {
    if (tabs.has(a.tab_id)) { activeId = a.tab_id; applyLayout(); emit(); }
    return { ok: true, tabs: serialize() };
  });

  // Lock/unlock a tab as a persistent social feed. Locked tabs are scraped by
  // scrapeLockedSocialTabs() and surfaced in the AI-mouse notification floater.
  ipcMain.handle('tabs:lock', (_e, a = {}) => {
    const t = tabs.get(a.tab_id);
    if (t) {
      t.locked = true;
      t.platform = String(a.platform || 'social').slice(0, 40);
      t.label = String(a.label || '').slice(0, 80);
      emit();
      scrapeLockedSocialTabs().catch(() => {});
    }
    return { ok: !!t, tabs: serialize() };
  });
  ipcMain.handle('tabs:unlock', (_e, a = {}) => {
    const t = tabs.get(a.tab_id);
    if (t) { t.locked = false; t.platform = ''; t.label = ''; emit(); }
    return { ok: !!t, tabs: serialize() };
  });

  // Renderer-owned layout. Rounded because fractional CSS rects make the native
  // view jitter by a pixel on every scroll.
  ipcMain.handle('tabs:bounds', (_e, a = {}) => {
    bounds = {
      x: Math.round(a.x || 0), y: Math.round(a.y || 0),
      width: Math.round(a.width || 0), height: Math.round(a.height || 0),
    };
    applyLayout();
    return { ok: true, bounds };
  });

  // Evaluate JS inside a native tab — the tool-injection channel (grab-div
  // highlighters, automation, pinescript injection). The preload already
  // exposes this as atlas.eval.js; the handler simply did not exist.
  ipcMain.handle('eval:js', async (_e, a = {}) => {
    const t = withTab(a);
    if (!t) return { ok: false, error: 'no tab' };
    try {
      const r = await t.view.webContents.executeJavaScript(String(a.expr || ''), !!a.await_promise);
      return { ok: true, result: r };
    } catch (e) {
      return { ok: false, error: String(e && e.message || e).slice(0, 300) };
    }
  });

  ipcMain.handle('tabs:setVisible', (_e, a = {}) => {
    visible = !!a.visible;
    applyLayout();
    return { ok: true, visible };
  });

  // Cookie capture for the vault.
  //
  // NOT for restart survival — the persist:atlas-web partition already writes
  // ~/.config/nixstring-browser/Partitions/atlas-web/Cookies and survives on its
  // own. What the vault adds is encryption under OUR key (AES-256-GCM via
  // bin/secrets_store.py rather than whatever the OS keyring gives us),
  // portability between machines/profiles, and an explicit per-case record of
  // which domains a case actually holds a login for.
  //
  // Returns material to the RENDERER, which decides what to persist and under
  // which case. Main has no idea which case is active, and guessing would file
  // credentials against the wrong one.
  ipcMain.handle('session:cookies', async (_e, a = {}) => {
    const domain = (a.domain || '').trim();
    if (!domain) return { ok: false, error: 'domain required' };
    try {
      const ses = session.fromPartition(PARTITION);
      const jar = await ses.cookies.get({ domain });
      return {
        ok: true,
        domain,
        count: jar.length,
        cookies: jar.map(c => ({
          name: c.name, value: c.value, domain: c.domain, path: c.path,
          secure: !!c.secure, httpOnly: !!c.httpOnly,
          expirationDate: c.expirationDate || null,
        })),
      };
    } catch (e) {
      return { ok: false, error: String(e && e.message || e) };
    }
  });

  // ── DOM AUTHORITY (2026-08-02) ─────────────────────────────────────────
  // The app tab grabs any tab's DOM and injects its own markup into it —
  // full per-tab render authority from the AI surface. Main-process
  // executeJavaScript works on untrusted tabs too (they have no preload —
  // that is what makes this THE control channel, not a page script).
  ipcMain.handle('dom:grab', async (_e, a = {}) => {
    const t = withTab(a);
    if (!t) return { ok: false, error: 'no tab' };
    const mode = a.mode || 'text';           // text | outer | tree
    const sel = a.selector ? JSON.stringify(String(a.selector)) : 'null';
    const expr = mode === 'outer'
      ? `(() => { const el = ${sel} ? document.querySelector(${sel}) : document.documentElement; return el ? el.outerHTML.slice(0, ${Math.min(a.max || 200000, 500000)}) : null; })()`
      : mode === 'tree'
      ? `(() => { const walk = (el, d) => d > ${a.depth || 4} ? null : { tag: el.tagName ? el.tagName.toLowerCase() : '?', id: el.id || '', cls: (el.className && el.className.baseVal !== undefined ? '' : el.className || ''), kids: [...el.children].map(c => walk(c, d + 1)).filter(Boolean) }; return walk(document.body, 0); })()`
      : `(() => { const el = ${sel} ? document.querySelector(${sel}) : document.body; return el ? (el.innerText || '').slice(0, ${Math.min(a.max || 50000, 200000)}) : null; })()`;
    try {
      const r = await t.view.webContents.executeJavaScript(expr);
      return { ok: true, tab_id: t.id, url: t.url, mode, result: r };
    } catch (e) {
      return { ok: false, error: String(e && e.message || e).slice(0, 300) };
    }
  });

  ipcMain.handle('dom:inject', async (_e, a = {}) => {
    const t = withTab(a);
    if (!t) return { ok: false, error: 'no tab' };
    const injectId = String(a.inject_id || 'default').replace(/[^a-z0-9_-]/gi, '').slice(0, 40) || 'default';
    const html = String(a.html || '');
    if (!html.trim()) return { ok: false, error: 'html required' };
    // Injected nodes carry data-atlas-inject so dom:clear finds exactly them.
    // Default position: a fixed overlay panel — the app's div riding ON the
    // page, visible above its content, never rewriting the page's own DOM.
    const expr = `(() => {
      const old = document.querySelector('[data-atlas-inject="${injectId}"]');
      if (old) old.remove();
      const host = document.createElement('div');
      host.setAttribute('data-atlas-inject', '${injectId}');
      host.style.cssText = ${JSON.stringify(String(a.style || 'position:fixed;bottom:16px;left:16px;z-index:2147483647;max-width:420px;'))};
      host.innerHTML = ${JSON.stringify(html)};
      (document.body || document.documentElement).appendChild(host);
      return host.querySelectorAll('*').length;
    })()`;
    try {
      const nodes = await t.view.webContents.executeJavaScript(expr);
      return { ok: true, tab_id: t.id, inject_id: injectId, nodes };
    } catch (e) {
      return { ok: false, error: String(e && e.message || e).slice(0, 300) };
    }
  });

  ipcMain.handle('dom:clear', async (_e, a = {}) => {
    const t = withTab(a);
    if (!t) return { ok: false, error: 'no tab' };
    const injectId = String(a.inject_id || '').replace(/[^a-z0-9_-]/gi, '').slice(0, 40);
    const expr = injectId
      ? `(() => { const el = document.querySelector('[data-atlas-inject="${injectId}"]'); if (el) { el.remove(); return 1; } return 0; })()`
      : `(() => { const els = document.querySelectorAll('[data-atlas-inject]'); els.forEach(e => e.remove()); return els.length; })()`;
    try {
      const removed = await t.view.webContents.executeJavaScript(expr);
      return { ok: true, tab_id: t.id, removed };
    } catch (e) {
      return { ok: false, error: String(e && e.message || e).slice(0, 300) };
    }
  });

  ipcMain.handle('nav:goto', (_e, a = {}) => {
    const t = withTab(a); const u = normalize(a.url);
    if (!t || !u) return { ok: false };
    safe(() => t.view.webContents.loadURL(u));
    return { ok: true, url: u };
  });

  const hist = (fn) => (_e, a = {}) => {
    const t = withTab(a);
    if (t) safe(() => fn(t.view.webContents));
    return { ok: !!t };
  };
  ipcMain.handle('nav:back', hist((wc) => wc.navigationHistory.goBack()));
  ipcMain.handle('nav:forward', hist((wc) => wc.navigationHistory.goForward()));
  ipcMain.handle('nav:reload', hist((wc) => wc.reload()));

  // The chrome layer asks for its own height — strip (26) closed, taller
  // when the rails open (F12). Content bounds are the caller's job (the
  // chrome page pushes tab bounds itself via tabs:bounds).
  ipcMain.handle('chrome:expand', (_e, a = {}) => {
    chromeHeight = Math.max(26, Math.min(Math.round(a.height || 26), 400));
    layoutChrome();
    raiseChrome();
    applyLayout();   // content area shrinks/grows with the layer
    return { ok: true, height: chromeHeight };
  });

  // Scrape locked social tabs every 30s. A locked tab is a persistent feed;
  // the backend deduplicates notifications by (url, body) within an hour.
  setInterval(() => { scrapeLockedSocialTabs().catch(() => {}); }, 30000);

  win.on('resize', () => { layoutChrome(); applyLayout(); });

  win.on('closed', () => {
    for (const id of [...tabs.keys()]) closeTab(id);
    // Reset the chrome layer reference so the NEXT window gets a fresh one.
    // Without this createChromeView() returns the dead view from the closed
    // window and the new window has no visible chrome (2026-08-03).
    chromeView = null;
    win = null;
  });
}

/** The app as a tab: trusted (shell preload — window.atlas must exist in
 * the app document), on the browsing shelf so it sits in the same strip as
 * the web tabs. Only callable from main — renderers get tabs:new. */
function createAppTab(url) {
  return createTab(url, 'gui', { trusted: true });
}

module.exports = { register, getActive: activeTab, events, createAppTab, createChromeView };
