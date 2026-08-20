/**
 * cursor_lens_overlay.js — WebContentsView overlay for the AI mouse hotbox.
 *
 * Lives inside the main BrowserWindow's contentView, above the chrome renderer
 * and above the browser tab WebContentsViews. We keep it topmost by re-adding
 * it to contentView whenever a tab is created or shown.
 */
'use strict';

const { ipcMain, WebContentsView } = require('electron');
const path = require('path');

const GUI_PORT = process.env.ATLAS_GUI_PORT || '7805';
const OVERLAY_URL = `http://127.0.0.1:${GUI_PORT}/browser/chrome/cursor_lens_overlay`;
const PRELOAD_PATH = path.join(__dirname, '..', 'preload', 'cursor_lens_overlay_preload.js');

let win = null;
let view = null;
let tabViews = null;
let shown = false;

function safe(fn, dflt) { try { return fn(); } catch { return dflt; } }

function clLog(...args) {
  const msg = `[cursor_lens_overlay] ${args.join(' ')}`;
  console.log(msg);
  try {
    const fs = require('fs');
    const p = '/data/Projects/ATLAS/.runs/shell/cursor_lens_overlay.log';
    fs.mkdirSync('/data/Projects/ATLAS/.runs/shell', { recursive: true });
    fs.appendFileSync(p, `${new Date().toISOString()} ${msg}\n`);
  } catch (_) {}
}

function boundsForWindow() {
  if (!win || win.isDestroyed()) return { x: 0, y: 0, width: 0, height: 0 };
  const size = win.getContentSize();
  return { x: 0, y: 0, width: size[0], height: size[1] };
}

function applyLayout() {
  if (!view || !win || win.isDestroyed()) return;
  safe(() => view.setBounds(boundsForWindow()));
}

function send(ch, payload) {
  if (view && !view.webContents.isDestroyed()) {
    safe(() => view.webContents.send(ch, payload));
  }
}

let _raiseTs = 0;
function raiseOverlay() {
  if (!view || !win || win.isDestroyed()) return;
  const now = Date.now();
  if (now - _raiseTs < 80) return; // throttle: tab storms collapse into one raise
  _raiseTs = now;
  safe(() => {
    // Only re-add if not already the last child (topmost).
    const kids = win.contentView.children || [];
    if (kids[kids.length - 1] === view) return;
    win.contentView.removeChildView(view);
    win.contentView.addChildView(view);
  });
  clLog('raised to top of contentView');
}

function getActiveTab() {
  return tabViews ? tabViews.getActive() : null;
}

async function captureStack(x, y) {
  const t = getActiveTab();
  if (!t) return { ok: false, error: 'no active tab' };
  const expr = `(() => {
    function xpath(el) {
      if (!el) return '';
      const parts = [];
      while (el && el.nodeType === Node.ELEMENT_NODE) {
        let idx = 1;
        let sib = el.previousSibling;
        while (sib) { if (sib.nodeType === Node.ELEMENT_NODE && sib.nodeName === el.nodeName) idx++; sib = sib.previousSibling; }
        parts.unshift(el.nodeName.toLowerCase() + (idx > 1 ? '[' + idx + ']' : ''));
        el = el.parentNode;
      }
      return '/' + parts.join('/');
    }
    function selector(el) {
      const tag = el.tagName.toLowerCase();
      const id = el.id ? '#' + el.id : '';
      const cls = Array.from(el.classList).slice(0, 3).map(c => '.' + c).join('');
      return (tag + id + cls).slice(0, 200);
    }
    const stack = [];
    for (const el of document.elementsFromPoint(${x}, ${y})) {
      const tag = el.tagName.toLowerCase();
      const rect = el.getBoundingClientRect();
      const comp = window.getComputedStyle(el);
      stack.push({
        tag,
        selector: selector(el),
        xpath: xpath(el),
        attrs: {
          id: el.id || null,
          class: el.className || null,
          href: el.getAttribute('href') || null,
          src: el.getAttribute('src') || null,
          alt: el.getAttribute('alt') || null,
          title: el.getAttribute('title') || null,
          'aria-label': el.getAttribute('aria-label') || null,
          contenteditable: el.getAttribute('contenteditable') || null,
        },
        text: (el.textContent || '').slice(0, 400),
        rect: { x: rect.x, y: rect.y, w: rect.width, h: rect.height },
        style: {
          color: comp.color,
          backgroundColor: comp.backgroundColor,
          fontFamily: comp.fontFamily,
          fontSize: comp.fontSize,
          fontWeight: comp.fontWeight,
        },
        visible: rect.width > 0 && rect.height > 0,
      });
      if (stack.length >= 12) break;
    }
    return { ok: true, x: ${x}, y: ${y}, stack };
  })()`;
  try {
    const result = await t.view.webContents.executeJavaScript(expr, true);
    return result;
  } catch (e) {
    return { ok: false, error: String(e && e.message || e).slice(0, 300) };
  }
}

function createOverlay() {
  if (view) return;
  if (!win || win.isDestroyed()) { clLog('no win, deferring'); return; }
  clLog('creating WebContentsView overlay');
  view = new WebContentsView({
    webPreferences: {
      preload: PRELOAD_PATH,
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      transparent: true,
    },
  });
  view.setBackgroundColor('#00000000');
  view.webContents.loadURL(OVERLAY_URL).catch((err) => {
    clLog('load failed:', err.message);
  });

  view.webContents.on('did-finish-load', () => {
    clLog('overlay page loaded', OVERLAY_URL);
  });

  view.webContents.on('dom-ready', () => {
    updatePointerEvents();
  });

  if (win && !win.isDestroyed()) {
    win.contentView.addChildView(view);
    applyLayout();
  }
}

function updatePointerEvents() {
  if (!view || view.webContents.isDestroyed()) return;
  // setIgnoreMouseEvents lives on webContents, not the view (Electron 41).
  view.webContents.setIgnoreMouseEvents(!shown);
}

function show() {
  if (!view) createOverlay();
  shown = true;
  updatePointerEvents();
  raiseOverlay();
  send('cursor:show', {});
}

function hide() {
  shown = false;
  updatePointerEvents();
  send('cursor:hide', {});
}

function toggle() {
  if (shown) hide(); else show();
}

function register(mainWindow, tabModule) {
  win = mainWindow;
  tabViews = tabModule;
  clLog('register called');

  createOverlay();

  win.on('resize', applyLayout);
  win.on('closed', () => {
    win = null;
    view = null;
    tabViews = null;
  });

  // Keep the overlay above browser tabs whenever a tab is added or shown.
  // Also re-raise after layout-done so the chrome layer (which raises AFTER
  // tab-shown) never slides above us (2026-08-03).
  if (tabViews.events) {
    tabViews.events.on('tab-added', () => { applyLayout(); raiseOverlay(); });
    tabViews.events.on('tab-shown', () => { applyLayout(); raiseOverlay(); });
    tabViews.events.on('layout-done', () => { applyLayout(); raiseOverlay(); });
  }

  ipcMain.handle('cursor:stack', async (_e, a = {}) => {
    const x = a.x ?? 0;
    const y = a.y ?? 0;
    return captureStack(x, y);
  });

  ipcMain.handle('cursor:eval', async (_e, a = {}) => {
    const t = getActiveTab();
    if (!t) return { ok: false, error: 'no active tab' };
    const expr = String(a.expr || '');
    if (!expr) return { ok: false, error: 'expr required' };
    try {
      const result = await t.view.webContents.executeJavaScript(expr, !!a.await_promise);
      return { ok: true, result };
    } catch (e) {
      return { ok: false, error: String(e && e.message || e).slice(0, 300) };
    }
  });

  ipcMain.handle('cursor:pointer', (_e, a = {}) => {
    shown = !!a.capture;
    updatePointerEvents();
    return { ok: true, shown };
  });

  // Forward pen-mode toggle to the workbench plane.
  ipcMain.handle('cursor:pen', (_e, a = {}) => {
    try {
      const workbench = require('./cursor_lens_workbench');
      workbench.setPenMode(!!a.on, { color: a.color, width: a.width });
      return { ok: true, pen: workbench.isPenMode() };
    } catch (e) {
      return { ok: false, error: String(e && e.message || e).slice(0, 200) };
    }
  });
}

module.exports = {
  register,
  show,
  hide,
  toggle,
  isOpen: () => shown,
  updateBounds: applyLayout,
  raise: raiseOverlay,
};
