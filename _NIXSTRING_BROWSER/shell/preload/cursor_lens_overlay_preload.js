// Minimal preload for the native cursor-lens overlay WebContentsView.
// Exposes only the channels the overlay page needs to talk to main.

const { contextBridge, ipcRenderer } = require('electron');

const invoke = (ch, args) => ipcRenderer.invoke(ch, args || {});

contextBridge.exposeInMainWorld('cursorNative', {
  // True when this page is running inside the native overlay view.
  isNative: true,

  // Ask main to sample the DOM stack under (x,y) in the active browser tab.
  stack: (x, y) => invoke('cursor:stack', { x, y }),

  // Listen for main-driven lifecycle events.
  onShow: (cb) => ipcRenderer.on('cursor:show', (_e, ev) => cb(ev)),
  onHide: (cb) => ipcRenderer.on('cursor:hide', (_e, ev) => cb(ev)),
  onStack: (cb) => ipcRenderer.on('cursor:stack-result', (_e, ev) => cb(ev)),
  onPen: (cb) => ipcRenderer.on('workbench:pen', (_e, ev) => cb(ev)),

  // Toggle the workbench pen capture mode.
  setPenMode: (on, opts) => invoke('cursor:pen', { on: !!on, ...(opts || {}) }),

  // Tell main to change pointer-event passthrough.
  setPointerEvents: (on) => invoke('cursor:pointer', { capture: !!on }),

  // Evaluate JS in the active browser tab (trusted control channel).
  eval: (expr, await_promise) => invoke('cursor:eval', { expr, await_promise: !!await_promise }),
});
