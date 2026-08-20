/**
 * _NIXSTRING_BROWSER/electron/main.js — Rust-Electron orchestrator entry point.
 *
 * This is the canonical Electron main process for the nixstring shell.
 * It loads the chrome from the backend renderer so HTML/CSS/JS are controlled
 * by the browser_core backend + MCP layer, not by static files on disk.
 *
 * Environment:
 *   ATLAS_GUI_PORT   — backend renderer port (default 7805)
 *   ATLAS_GUI_URL    — override the chrome URL entirely
 *   TARGET_URL       — load this URL directly (bridge mode)
 *   DISABLE_YABS_BRIDGE — skip auto-bridge spawn
 */
const { app, BrowserWindow, Menu } = require('electron');
const path = require('path');
const { spawn } = require('child_process');
// Real web browsing. Page tabs used to be <iframe>, which cannot load any site
// sending X-Frame-Options/frame-ancestors — banks, DMV, logins, i.e. the whole
// point. tab_views renders them as native WebContentsViews instead.
const tabViews = require('./tab_views');
const cursorLensOverlay = require('./cursor_lens_overlay');
const cursorLensWorkbench = require('./cursor_lens_workbench');

const TARGET_URL = process.env.TARGET_URL;
// CDP port — yabs_bridge_daemon.js (spawned below) attaches over the Chrome
// DevTools Protocol on this port. Without the switch the bridge always died
// with "[bridge] fatal: CDP never came up", because Electron never opened it.
const CDP_PORT = process.env.CDP_PORT || '9222';
app.commandLine.appendSwitch('remote-debugging-port', CDP_PORT);
const GUI_PORT = process.env.ATLAS_GUI_PORT || '7805';
const GUI_URL = process.env.ATLAS_GUI_URL || `http://127.0.0.1:${GUI_PORT}/browser/chrome`;
const FALLBACK_FILE = path.join(__dirname, '..', '.nixstring_shell', 'index.html');
const CLAUDE_PANEL = path.join(__dirname, 'devtools', 'claude_panel.html');

let win;
let bridgeChild = null;
let claudeBridgeWin = null;

function createWindow() {
  const { screen } = require('electron');
  const primary = screen.getPrimaryDisplay();
  const { width: sw, height: sh } = primary.workAreaSize;

  const size = TARGET_URL ? { w: 1280, h: 900 } : { w: 1080, h: 1080 };
  const x = Math.round((sw - size.w) / 2);
  const y = Math.round((sh - size.h) / 2);

  win = new BrowserWindow({
    width: size.w,
    height: size.h,
    x,
    y,
    resizable: !!TARGET_URL,
    // Chrome around the app is noise: hide the View menu bar (Alt toggles it
    // back — DevTools/Reload stay reachable).
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, '..', 'preload', 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  // CONTAINMENT (2026-08-02): the window document is just the vessel — a
  // dark container. The chrome (strip/rails/omnibar) is a NATIVE layer
  // pinned on top (createChromeView), the app + web tabs are native views
  // contained beneath it. A chrome drawn in the base document always loses
  // z-order to native views — that's why the strip kept vanishing.
  const CHROME_MODE = !TARGET_URL || TARGET_URL.includes('/browser/chrome');
  if (CHROME_MODE) {
    win.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(
      '<body style="margin:0;background:#0a0a0e"></body>')).catch(() => {});
  } else {
    const url = TARGET_URL || GUI_URL;
    win.loadURL(url).catch((err) => {
      console.warn('[nixstring-electron] load failed, falling back to file:', err.message);
      win.loadFile(FALLBACK_FILE);
    });
  }

  // Must come before any renderer code runs, or the first atlas.tabs.* call
  // arrives with no handler registered and hangs forever with no error.
  tabViews.register(win);

  if (CHROME_MODE) {
    // The chrome layer — the strip at minimum, rails when expanded. Sits
    // above every tab view.
    try { tabViews.createChromeView(GUI_URL); } catch (e) { console.warn('[main] chrome layer:', e.message); }
    try { tabViews.createSongBubbleView(); } catch (e) { console.warn('[main] song bubble:', e.message); }
    // THE APP AS A TAB: the app (:7000/yabs) is a native tab in the same
    // strip as web tabs — a sibling, never the document the browser floats
    // above. ?astab=1 (QUERY — the app rewrites its own hash for chat
    // deep-links, which killed the hash marker and flipped the scene back
    // to overlay mode, hiding every tab) tells the app it is a tab.
    const appUrl = (process.env.ATLAS_APP_URL || 'http://localhost:7000/yabs') + '?astab=1';
    const openAppTab = () => {
      try { tabViews.createAppTab(appUrl); } catch (e) { console.warn('[main] app tab:', e.message); }
    };
    if (win.webContents.isLoading()) win.webContents.once('did-finish-load', openAppTab);
    else openAppTab();
  }

  // Cursor-lens planes are gated (2026-08-02): their view churn wedged the
  // main process — window painted once, then froze; CDP accepted and never
  // answered. ATLAS_LENS=1 re-enables them when they're stable.
  if (process.env.ATLAS_LENS === '1') {
    cursorLensOverlay.register(win, tabViews);
    cursorLensWorkbench.register(win, cursorLensOverlay);
  }

  // Global ctrl+space toggles the native cursor-lens overlay above browser tabs.
  // Shift+ctrl+space toggles pen/workbench capture mode. Only bound when the
  // lens planes are registered — otherwise these keys would create them.
  if (process.env.ATLAS_LENS === '1') {
    const { globalShortcut } = require('electron');
    globalShortcut.register('CommandOrControl+Space', () => {
      cursorLensOverlay.toggle();
    });
    globalShortcut.register('Shift+CommandOrControl+Space', () => {
      cursorLensWorkbench.setPenMode(!cursorLensWorkbench.isPenMode());
    });
  }

  win.on('closed', () => {
    win = null;
    try {
      globalShortcut.unregister('CommandOrControl+Space');
      globalShortcut.unregister('Shift+CommandOrControl+Space');
    } catch (_) {}
  });

  // When DevTools opens, auto-launch the bridge + Claude panel
  win.webContents.on('devtools-opened', () => {
    console.log('[main] DevTools opened — auto-launching Claude Bridge…');
    if (TARGET_URL) spawnBridge();
    openClaudeBridge();
  });

  buildMenu(win);
}

function openClaudeBridge() {
  if (claudeBridgeWin && !claudeBridgeWin.isDestroyed()) {
    claudeBridgeWin.focus();
    return;
  }
  claudeBridgeWin = new BrowserWindow({
    width: 900,
    height: 600,
    title: 'Claude Bridge',
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
    },
  });
  claudeBridgeWin.loadFile(CLAUDE_PANEL);
  claudeBridgeWin.on('closed', () => { claudeBridgeWin = null; });
}

function toggleClaudeBridge() {
  if (claudeBridgeWin && !claudeBridgeWin.isDestroyed()) {
    claudeBridgeWin.close();
  } else {
    openClaudeBridge();
  }
}

// The bridge is NOT spawned here any more, and must not be.
//
// It used to be a child of this process. A child inherits open descriptors, and
// Electron's CDP listening socket is one of them — the bridge ended up holding
// :9222 on fd 63. When Electron exited the bridge kept that socket alive, so the
// next instance could not bind the port and came up with NO control surface
// while looking completely fine. One orphan held :9222 for 2.5 days; three more
// accumulated in a single evening of restarts. `stdio` is not the fix: fd 63 is
// not stdio, and no stdio setting closes an inherited listening socket.
//
// The bridge talks to Electron over CDP — a network protocol. It has no reason
// to be a child at all. `launch shell --bridge` now starts it as a SIBLING, so
// there is nothing to inherit and nothing to strand.
function spawnBridge() {
  if (bridgeChild) return;
  console.log('[main] bridge not spawned here — use: ./launch shell --bridge');
}

function buildMenu(mainWin) {
  const template = [
    {
      label: 'View',
      submenu: [
        {
          label: 'Claude Bridge',
          accelerator: 'CmdOrCtrl+Shift+C',
          click: () => {
            if (TARGET_URL) spawnBridge();
            toggleClaudeBridge();
          }
        },
        { type: 'separator' },
        {
          label: 'Developer Tools',
          accelerator: process.platform === 'darwin' ? 'Alt+Command+I' : 'Ctrl+Shift+I',
          click: () => {
            if (mainWin) mainWin.webContents.toggleDevTools();
          }
        },
        {
          label: 'Reload',
          accelerator: 'CmdOrCtrl+R',
          click: () => {
            if (mainWin) mainWin.webContents.reload();
          }
        }
      ]
    }
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

app.whenReady().then(() => {
  createWindow();
  if (TARGET_URL) spawnBridge();
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

app.on('activate', () => {
  if (BrowserWindow.getAllWindows().length === 0) createWindow();
});
