#!/usr/bin/env node
// run_yabs.js — standalone WASM host for yabs_scanner
//
// Loads yabs_scanner.wasm, provides host imports via Node.js fetch/http,
// and drives a scan of http://localhost:7000/yabs.
//
// Usage:
//   node run_yabs.js              # headless HTTP scan
//   node run_yabs.js --browser    # launch Electron + CDP control
//   node run_yabs.js --dom        # fetch DOM and feed into WASM

const fs = require('fs');
const path = require('path');
const http = require('http');

const WASM_PATH = path.join(__dirname, 'yabs_scanner.wasm');
const TARGET = 'http://localhost:7000/yabs';

// Shared memory: 10 pages initial (640KB), max 100 pages (6.4MB)
const memory = new WebAssembly.Memory({ initial: 10, maximum: 100 });
const encoder = new TextEncoder();
const decoder = new TextDecoder();

let instance = null;
let scanLog = [];
let capturedDom = null;

// ── memory helpers ─────────────────────────────────────────────────────────
function writeStr(str) {
  const buf = encoder.encode(str + '\0');
  const ptr = malloc(buf.length);
  if (ptr === 0) return { ptr: 0, len: 0 };
  const u8 = new Uint8Array(memory.buffer, ptr, buf.length);
  u8.set(buf);
  return { ptr, len: buf.length - 1 };
}

function readStr(ptr, len) {
  if (!ptr || !len) return '';
  const u8 = new Uint8Array(memory.buffer, ptr, len);
  return decoder.decode(u8);
}

function malloc(size) {
  // Simple bump allocator for demo purposes
  const ptr = (instance && instance.exports && instance.exports.alloc_bytes)
    ? instance.exports.alloc_bytes(size)
    : 0;
  if (ptr === 0) {
    // Fallback: use a fixed offset in shared memory (fragile but works for demo)
    // In production, the wasm exports alloc_bytes / dealloc_bytes
    return fallbackMalloc(size);
  }
  return ptr;
}

let _fallbackOffset = 64 * 1024; // start after first 64KB
function fallbackMalloc(size) {
  const align = 8;
  const aligned = (size + align - 1) & ~(align - 1);
  const ptr = _fallbackOffset;
  _fallbackOffset += aligned;
  if (_fallbackOffset > memory.buffer.byteLength) {
    console.error('[host] fallback malloc out of memory');
    return 0;
  }
  return ptr;
}

function free(ptr) {
  // no-op for bump allocator; dealloc_bytes would be called if exported
}

// ── host imports ───────────────────────────────────────────────────────────
const hostApi = {};

function bind(name, fn) {
  hostApi[name] = (...args) => {
    try { return fn(...args); }
    catch (e) { console.error('[wasm]', name, e.message); return 0; }
  };
}

bind('host_log', (ptr, len) => {
  const text = readStr(ptr, len);
  scanLog.push({ ts: Date.now(), kind: 'log', text });
  console.log('[wasm]', text);
});

bind('host_navigate', async (ptr, len) => {
  const url = readStr(ptr, len);
  console.log('[host] navigate →', url);
  scanLog.push({ ts: Date.now(), kind: 'navigate', url });
  // In headless mode we just note it; browser mode would CDP navigate
});

bind('host_click', (x, y, button) => {
  console.log('[host] click at', x, y, 'button', button);
  scanLog.push({ ts: Date.now(), kind: 'click', x, y, button });
});

bind('host_type', (ptr, len) => {
  const text = readStr(ptr, len);
  console.log('[host] type:', text);
  scanLog.push({ ts: Date.now(), kind: 'type', text });
});

bind('host_eval', (ptr, len) => {
  const js = readStr(ptr, len);
  console.log('[host] eval (skipped in headless):', js.substring(0, 200));
  scanLog.push({ ts: Date.now(), kind: 'eval', js: js.substring(0, 500) });
});

bind('host_screenshot', () => {
  console.log('[host] screenshot requested (headless: returning empty)');
  const { ptr } = writeStr('data:image/png;base64,iVBORw0KGgo=');
  return ptr;
});

bind('host_get_dom', () => {
  console.log('[host] get_dom requested');
  if (capturedDom) {
    const { ptr } = writeStr(capturedDom.substring(0, 100000));
    return ptr;
  }
  const { ptr } = writeStr('<html><body><p>DOM not yet captured</p></body></html>');
  return ptr;
});

bind('malloc', (size) => fallbackMalloc(size));
bind('free', (ptr) => { /* no-op */ });
bind('realloc', (ptr, size) => fallbackMalloc(size));

// ── load wasm ─────────────────────────────────────────────────────────────
async function loadWasm() {
  if (!fs.existsSync(WASM_PATH)) {
    throw new Error('WASM not found: ' + WASM_PATH);
  }
  const bytes = fs.readFileSync(WASM_PATH);
  const mod = await WebAssembly.compile(bytes);
  instance = await WebAssembly.instantiate(mod, {
    env: {
      memory,
      host_log: hostApi.host_log,
      host_navigate: hostApi.host_navigate,
      host_click: hostApi.host_click,
      host_type: hostApi.host_type,
      host_eval: hostApi.host_eval,
      host_screenshot: hostApi.host_screenshot,
      host_get_dom: hostApi.host_get_dom,
      host_key_event: () => {}, // not used by this scanner
      malloc: hostApi.malloc,
      free: hostApi.free,
      realloc: hostApi.realloc,
    }
  });
  console.log('[host] WASM loaded. exports:', Object.keys(instance.exports));
}

// ── headless HTTP scan ───────────────────────────────────────────────────
async function headlessScan() {
  console.log('\n=== HEADLESS SCAN ===');
  console.log('Target:', TARGET);

  return new Promise((resolve, reject) => {
    const req = http.get(TARGET, (res) => {
      let data = '';
      res.on('data', chunk => data += chunk);
      res.on('end', () => {
        capturedDom = data;
        console.log('[scan] status:', res.statusCode, 'length:', data.length);
        scanLog.push({ ts: Date.now(), kind: 'fetch', status: res.statusCode, length: data.length });

        // Feed synthetic events into WASM
        const { ptr: e1, len: l1 } = writeStr(JSON.stringify({ t: 'page.loaded', url: TARGET, status: res.statusCode }));
        if (instance.exports.on_event) {
          instance.exports.on_event(e1, l1);
        }

        // Simulate a click event at center
        const { ptr: e2, len: l2 } = writeStr(JSON.stringify({ t: 'click', x: 540, y: 540, button: 1 }));
        if (instance.exports.on_event) {
          instance.exports.on_event(e2, l2);
        }

        // Get report
        if (instance.exports.get_report) {
          const rptr = instance.exports.get_report();
          if (rptr) {
            // Find null terminator
            const u8 = new Uint8Array(memory.buffer, rptr, 65536);
            let end = 0;
            while (end < u8.length && u8[end] !== 0) end++;
            const report = decoder.decode(u8.subarray(0, end));
            console.log('[scan] report:', report);
            scanLog.push({ ts: Date.now(), kind: 'report', report });
          }
        }

        resolve();
      });
    });
    req.on('error', reject);
  });
}

// ── CDP browser mode (Electron via nix) ──────────────────────────────────
async function browserMode() {
  const { spawn } = require('child_process');
  console.log('\n=== BROWSER MODE (Electron + CDP) ===');

  // Check if we can launch via nix electron
  const electronPath = 'electron'; // expects nix shell or global electron
  const child = spawn('nix', [
    'shell', '--impure', 'nixpkgs#electron',
    '--command', 'electron', '.',
    '--no-sandbox',
    '--remote-debugging-port=9222'
  ], {
    cwd: path.join(__dirname, '..', '..', 'electron'),
    stdio: 'ignore',
    detached: true
  });
  child.unref();
  console.log('[browser] Electron launched with CDP :9222 (PID', child.pid, ')');

  // Wait for CDP
  await new Promise(r => setTimeout(r, 3000));

  // Simple CDP navigate via HTTP
  const navigateViaCDP = () => new Promise((resolve, reject) => {
    http.get('http://127.0.0.1:9222/json/list', (res) => {
      let data = '';
      res.on('data', chunk => data += chunk);
      res.on('end', () => {
        try {
          const tabs = JSON.parse(data);
          if (!tabs.length) { console.log('[cdp] no tabs yet'); resolve(); return; }
          const wsUrl = tabs[0].webSocketDebuggerUrl;
          console.log('[cdp] tab found, ws:', wsUrl);
          // For a real implementation we'd open a ws connection here
          // This demo logs the capability
          scanLog.push({ ts: Date.now(), kind: 'cdp', wsUrl });
          resolve();
        } catch (e) { reject(e); }
      });
    }).on('error', reject);
  });

  await navigateViaCDP().catch(e => console.log('[cdp] not ready yet:', e.message));

  // Even in browser mode, do the headless fetch for comparison
  await headlessScan();
}

// ── main ───────────────────────────────────────────────────────────────────
(async () => {
  try {
    await loadWasm();

    if (instance.exports.init) {
      instance.exports.init();
    }

    const useBrowser = process.argv.includes('--browser');
    if (useBrowser) {
      await browserMode();
    } else {
      await headlessScan();
    }

    // Write scan log
    const outPath = path.join(__dirname, 'yabs_scanner_report.json');
    fs.writeFileSync(outPath, JSON.stringify(scanLog, null, 2));
    console.log('\n[host] Scan complete. Report written to:', outPath);
  } catch (err) {
    console.error('[host] fatal:', err.message);
    process.exit(1);
  }
})();
