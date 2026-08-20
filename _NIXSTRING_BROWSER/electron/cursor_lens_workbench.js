/**
 * cursor_lens_workbench.js — second WebContentsView plane for doodles + nodes.
 *
 * Sits above browser tabs, below the AI hotbox. We keep it right below the
 * overlay by re-adding it to contentView after every tab change and then
 * re-adding the overlay on top.
 */
'use strict';

const { WebContentsView } = require('electron');
const path = require('path');

const GUI_PORT = process.env.ATLAS_GUI_PORT || '7805';
const WORKBENCH_URL = `http://127.0.0.1:${GUI_PORT}/browser/chrome/cursor_lens_workbench`;
const PRELOAD_PATH = path.join(__dirname, '..', 'preload', 'cursor_lens_overlay_preload.js');

let win = null;
let workbench = null;
let penMode = false;
let overlayRef = null;

function safe(fn, dflt) { try { return fn(); } catch { return dflt; } }

function wbLog(...args) {
  const msg = `[cursor_lens_workbench] ${args.join(' ')}`;
  console.log(msg);
  try {
    const fs = require('fs');
    const p = '/data/Projects/ATLAS/.runs/shell/cursor_lens_workbench.log';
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
  if (!workbench || !win || win.isDestroyed()) return;
  safe(() => workbench.setBounds(boundsForWindow()));
}

let _wbRaiseTs = 0;
function raiseWorkbench() {
  if (!workbench || !win || win.isDestroyed()) return;
  const now = Date.now();
  if (now - _wbRaiseTs < 80) return;
  _wbRaiseTs = now;
  safe(() => {
    const kids = win.contentView.children || [];
    if (kids[kids.length - 1] === workbench) return;
    win.contentView.removeChildView(workbench);
    win.contentView.addChildView(workbench);
  });
  // Then re-raise the overlay so it stays on top.
  if (overlayRef) overlayRef.raise();
  wbLog('raised workbench, overlay on top');
}

function createWorkbench() {
  if (workbench) return;
  if (!win || win.isDestroyed()) { wbLog('no win, deferring'); return; }
  wbLog('creating WebContentsView workbench');
  workbench = new WebContentsView({
    webPreferences: {
      preload: PRELOAD_PATH,
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      transparent: true,
    },
  });
  workbench.setBackgroundColor('#00000000');
  // loadURL lives on webContents, not the view — calling it on the view
  // threw, the page never loaded, and the full-window black view sat on
  // top of everything (the 2026-08-02 black screen).
  workbench.webContents.loadURL(WORKBENCH_URL).catch((err) => {
    wbLog('load failed:', err.message);
  });

  workbench.on('closed', () => {
    workbench = null;
  });

  if (win && !win.isDestroyed()) {
    win.contentView.addChildView(workbench);
    // Starts HIDDEN — a full-window view that is visible on creation covers
    // the whole shell before pen mode is ever toggled. show() reveals it.
    safe(() => workbench.setVisible(false));
    // And MOUSE-TRANSPARENT until pen mode: a fresh webContents ACCEPTS mouse
    // events by default, so this plane ate every click the moment it was
    // shown — the app under it looked frozen (2026-08-02).
    safe(() => workbench.webContents.setIgnoreMouseEvents(true));
    applyLayout();
  }
}

function setPointerCapture(capture) {
  if (!workbench || workbench.webContents.isDestroyed()) return;
  // setIgnoreMouseEvents lives on webContents, not the view (Electron 41).
  workbench.webContents.setIgnoreMouseEvents(!capture);
}

function show() {
  if (!workbench) createWorkbench();
  safe(() => workbench.setVisible(true));
  raiseWorkbench();
}

function setPenMode(on, opts = {}) {
  penMode = !!on;
  if (!workbench || workbench.webContents.isDestroyed()) return;
  setPointerCapture(penMode);
  safe(() => workbench.webContents.send('workbench:pen', { on: penMode, ...opts }));
  show();
}

function register(mainWindow, overlayModule) {
  win = mainWindow;
  overlayRef = overlayModule;
  wbLog('register called');
  createWorkbench();

  win.on('resize', applyLayout);
  win.on('closed', () => {
    win = null;
    workbench = null;
  });

  const tabViews = overlayModule?.tabViews || (win && require('./tab_views'));
  if (tabViews && tabViews.events) {
    tabViews.events.on('tab-added', () => { applyLayout(); raiseWorkbench(); });
    tabViews.events.on('tab-shown', () => { applyLayout(); raiseWorkbench(); });
    tabViews.events.on('layout-done', () => { applyLayout(); raiseWorkbench(); });
  }
}

module.exports = {
  register,
  show,
  setPenMode,
  isPenMode: () => penMode,
  updateBounds: applyLayout,
  raise: raiseWorkbench,
};
