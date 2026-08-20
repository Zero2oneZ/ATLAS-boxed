#!/usr/bin/env node
// cdp_yabs_chat.js — Launch Electron, navigate to localhost:7000/yabs,
//                    load yabs_scanner.wasm, and let it control the chat feed via CDP.
//
// Usage:
//   cd /data/Projects/ATLAS/_NIXSTRING_BROWSER/electron
//   node cdp_yabs_chat.js
//
// Requires: nix shell (NixOS), electron in nixpkgs, chrome-remote-interface (installed).

const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');
const http = require('http');
const CDP = require('chrome-remote-interface');

const TARGET = 'http://localhost:7000/dashboard';
const WASM_PATH = path.join(__dirname, '..', 'shell', 'wasm', 'yabs_scanner.wasm');
const CDP_PORT = 9222;

// ── shared memory for wasm ────────────────────────────────────────────────
const memory = new WebAssembly.Memory({ initial: 10, maximum: 100 });
const encoder = new TextEncoder();
const decoder = new TextDecoder();
let instance = null;
let cdpClient = null;
let lastDom = '';
let scanLog = [];
let _fallbackOffset = 64 * 1024;

// ── memory helpers ─────────────────────────────────────────────────────────
function writeStr(str) {
  const buf = encoder.encode(str + '\0');
  const ptr = fallbackMalloc(buf.length);
  if (ptr === 0) return { ptr: 0, len: 0 };
  new Uint8Array(memory.buffer, ptr, buf.length).set(buf);
  return { ptr, len: buf.length - 1 };
}

function readStr(ptr, len) {
  if (!ptr || !len) return '';
  return decoder.decode(new Uint8Array(memory.buffer, ptr, len));
}

function fallbackMalloc(size) {
  const align = 8;
  const aligned = (size + align - 1) & ~(align - 1);
  const ptr = _fallbackOffset;
  _fallbackOffset += aligned;
  if (_fallbackOffset > memory.buffer.byteLength) {
    console.error('[host] out of memory');
    return 0;
  }
  return ptr;
}

// ── CDP helpers ────────────────────────────────────────────────────────────
async function cdpEval(js) {
  if (!cdpClient || !cdpClient.Runtime) return { result: { value: null } };
  try {
    return await cdpClient.Runtime.evaluate({
      expression: js,
      returnByValue: true,
      awaitPromise: true,
    });
  } catch (e) {
    console.error('[cdp] eval error:', e.message);
    return { result: { value: null } };
  }
}

async function cdpClick(x, y) {
  if (!cdpClient || !cdpClient.Input) return;
  try {
    await cdpClient.Input.dispatchMouseEvent({
      type: 'mousePressed',
      x, y,
      button: 'left',
      clickCount: 1,
    });
    await cdpClient.Input.dispatchMouseEvent({
      type: 'mouseReleased',
      x, y,
      button: 'left',
      clickCount: 1,
    });
  } catch (e) {
    console.error('[cdp] click error:', e.message);
  }
}

async function cdpType(text) {
  if (!cdpClient || !cdpClient.Input) return;
  try {
    for (const ch of text) {
      await cdpClient.Input.dispatchKeyEvent({ type: 'keyDown', text: ch });
      await cdpClient.Input.dispatchKeyEvent({ type: 'keyUp', text: ch });
    }
  } catch (e) {
    console.error('[cdp] type error:', e.message);
  }
}

async function cdpScreenshot() {
  if (!cdpClient || !cdpClient.Page) return null;
  try {
    const { data } = await cdpClient.Page.captureScreenshot({ format: 'png' });
    return data;
  } catch (e) {
    console.error('[cdp] screenshot error:', e.message);
    return null;
  }
}

async function cdpGetDom() {
  const r = await cdpEval(`
    (function(){
      const feed = document.getElementById('chatfeed');
      const msgs = Array.from(document.querySelectorAll('.msg')).map(m => ({
        role: m.classList.contains('u') ? 'user' : (m.classList.contains('a') ? 'agent' : 'unknown'),
        text: m.innerText.substring(0, 200),
      }));
      const input = document.querySelector('input[type="text"], textarea, [contenteditable]');
      const sendBtn = document.querySelector('button[type="submit"], .send-button, .send');
      return {
        url: location.href,
        title: document.title,
        chatfeedHTML: feed ? feed.outerHTML.substring(0, 5000) : null,
        messages: msgs.slice(-20),
        messageCount: msgs.length,
        inputSelector: input ? input.tagName + (input.id ? '#' + input.id : '') + (input.className ? '.' + input.className.split(' ').join('.') : '') : null,
        sendSelector: sendBtn ? sendBtn.tagName + (sendBtn.id ? '#' + sendBtn.id : '') + (sendBtn.className ? '.' + sendBtn.className.split(' ').join('.') : '') : null,
        hasPicker: !!document.getElementById('picker'),
      };
    })()
  `);
  return r.result.value || {};
}

// ── host imports for wasm ────────────────────────────────────────────────
const hostApi = {};
function bind(name, fn) { hostApi[name] = fn; }

bind('host_log', (ptr, len) => {
  const text = readStr(ptr, len);
  scanLog.push({ ts: Date.now(), kind: 'log', text });
  console.log('[wasm]', text);
});

bind('host_navigate', async (ptr, len) => {
  const url = readStr(ptr, len);
  console.log('[host] navigate →', url);
  scanLog.push({ ts: Date.now(), kind: 'navigate', url });
  if (cdpClient && cdpClient.Page) {
    await cdpClient.Page.navigate({ url });
  }
});

bind('host_click', async (x, y, button) => {
  console.log('[host] click', x, y, 'button', button);
  scanLog.push({ ts: Date.now(), kind: 'click', x, y, button });
  await cdpClick(x, y);
});

bind('host_type', async (ptr, len) => {
  const text = readStr(ptr, len);
  console.log('[host] type:', text.substring(0, 80));
  scanLog.push({ ts: Date.now(), kind: 'type', text: text.substring(0, 200) });
  await cdpType(text);
});

bind('host_eval', async (ptr, len) => {
  const js = readStr(ptr, len);
  console.log('[host] eval:', js.substring(0, 200));
  scanLog.push({ ts: Date.now(), kind: 'eval', js: js.substring(0, 500) });
  const r = await cdpEval(js);
  console.log('[host] eval result:', JSON.stringify(r.result.value).substring(0, 200));
});

bind('host_screenshot', async () => {
  const b64 = await cdpScreenshot();
  if (!b64) return 0;
  const { ptr } = writeStr('data:image/png;base64,' + b64);
  return ptr;
});

bind('host_get_dom', () => {
  const dom = lastDom || '<html><body><p>DOM not captured</p></body></html>';
  const { ptr } = writeStr(dom.substring(0, 100000));
  return ptr;
});

bind('host_key_event', (typePtr, typeLen, keyPtr, keyLen, codePtr, codeLen) => {
  const type = readStr(typePtr, typeLen);
  const key = readStr(keyPtr, keyLen);
  const code = readStr(codePtr, codeLen);
  scanLog.push({ ts: Date.now(), kind: 'key', type, key, code });
});

bind('malloc', (size) => fallbackMalloc(size));
bind('free', () => {});
bind('realloc', (ptr, size) => fallbackMalloc(size));

// ── wasm load ─────────────────────────────────────────────────────────────
async function loadWasm() {
  if (!fs.existsSync(WASM_PATH)) throw new Error('WASM missing: ' + WASM_PATH);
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
      host_key_event: hostApi.host_key_event,
      malloc: hostApi.malloc,
      free: hostApi.free,
      realloc: hostApi.realloc,
    }
  });
  console.log('[host] WASM loaded. exports:', Object.keys(instance.exports));
}

// ── electron launch ──────────────────────────────────────────────────────
function launchElectron() {
  return new Promise((resolve, reject) => {
    console.log('[launcher] Starting Electron (nix shell) with CDP :' + CDP_PORT + '…');
    const child = spawn('/run/current-system/sw/bin/nix', [
      'shell', 'nixpkgs#electron',
      '--command', 'electron', '.',
      '--no-sandbox',
      `--remote-debugging-port=${CDP_PORT}`
    ], {
      cwd: __dirname,
      stdio: 'inherit',
      detached: false,
      env: { ...process.env, TARGET_URL: TARGET }
    });

    child.on('error', reject);

    // Wait for CDP HTTP endpoint
    let attempts = 0;
    const tryConnect = () => {
      http.get(`http://127.0.0.1:${CDP_PORT}/json/list`, (res) => {
        let data = '';
        res.on('data', c => data += c);
        res.on('end', () => {
          try {
            const tabs = JSON.parse(data);
            console.log('[launcher] CDP ready. Tabs:', tabs.length);
            resolve({ child, tabs });
          } catch (e) { reject(e); }
        });
      }).on('error', () => {
        attempts++;
        if (attempts > 30) reject(new Error('CDP never came up'));
        else setTimeout(tryConnect, 500);
      });
    };
    setTimeout(tryConnect, 2000);
  });
}

// ── main loop ─────────────────────────────────────────────────────────────
(async () => {
  try {
    // 1. Launch Electron
    const { child } = await launchElectron();

    // 2. Connect CRI to the first tab
    cdpClient = await CDP({ port: CDP_PORT });
    console.log('[cdp] Connected to Electron');

    await cdpClient.Page.enable();
    await cdpClient.Runtime.enable();
    await cdpClient.DOM.enable();
    await cdpClient.Input.enable();

    // 3. Load WASM
    await loadWasm();
    if (instance.exports.init) {
      instance.exports.init();
    }

    // 4. Navigate to target
    console.log('[cdp] Navigating to', TARGET);
    await cdpClient.Page.navigate({ url: TARGET });

    // Wait for load
    await new Promise(r => setTimeout(r, 3000));

    // 5. Discover chat feed
    const domInfo = await cdpGetDom();
    console.log('[cdp] DOM discovery:', JSON.stringify(domInfo, null, 2).substring(0, 1200));
    lastDom = JSON.stringify(domInfo);

    // Feed page-loaded event into WASM
    const { ptr: e1, len: l1 } = writeStr(JSON.stringify({
      t: 'page.loaded',
      url: TARGET,
      title: domInfo.title,
      messages: domInfo.messageCount,
      hasPicker: domInfo.hasPicker,
    }));
    if (instance.exports.on_event) instance.exports.on_event(e1, l1);

    // 6. Interactive chat control loop
    console.log('\n=== CHAT CONTROL READY ===');
    console.log('Commands:');
    console.log('  send <text>     — type + submit a chat message');
    console.log('  read            — capture current chat DOM and feed to WASM');
    console.log('  click <x> <y>   — click at coordinates');
    console.log('  eval <js>       — evaluate JS in page context');
    console.log('  wasm            — call WASM get_report()');
    console.log('  newchat         — click + New chat button');
    console.log('  q / quit        — exit');
    console.log('');

    const readline = require('readline');
    const rl = readline.createInterface({ input: process.stdin, output: process.stdout });

    const ask = () => {
      rl.question('yabs> ', async (line) => {
        const parts = line.trim().split(/\s+/);
        const cmd = parts[0];

        try {
          if (cmd === 'send' && parts.length > 1) {
            const text = parts.slice(1).join(' ');
            // Focus input
            if (domInfo.inputSelector) {
              await cdpEval(`document.querySelector('${domInfo.inputSelector.replace(/'/g, "\\'")}').focus()`);
            }
            await cdpType(text);
            // Click send if known
            if (domInfo.sendSelector) {
              await cdpEval(`document.querySelector('${domInfo.sendSelector.replace(/'/g, "\\'")}').click()`);
            } else {
              // Fallback: press Enter
              await cdpClient.Input.dispatchKeyEvent({ type: 'keyDown', key: 'Enter', code: 'Enter' });
              await cdpClient.Input.dispatchKeyEvent({ type: 'keyUp', key: 'Enter', code: 'Enter' });
            }
            console.log('[ctrl] sent:', text);
            // Wait for response then re-discover
            await new Promise(r => setTimeout(r, 2000));
            const updated = await cdpGetDom();
            lastDom = JSON.stringify(updated);
            console.log('[ctrl] messages now:', updated.messageCount);
          }
          else if (cmd === 'read') {
            const updated = await cdpGetDom();
            lastDom = JSON.stringify(updated);
            console.log('[ctrl] captured', updated.messageCount, 'messages');
            // Feed into WASM
            const { ptr, len } = writeStr(JSON.stringify({ t: 'dom.update', ...updated }));
            if (instance.exports.on_event) instance.exports.on_event(ptr, len);
          }
          else if (cmd === 'click' && parts.length === 3) {
            const x = parseInt(parts[1], 10);
            const y = parseInt(parts[2], 10);
            await cdpClick(x, y);
            console.log('[ctrl] clicked', x, y);
          }
          else if (cmd === 'eval') {
            const js = parts.slice(1).join(' ');
            const r = await cdpEval(js);
            console.log('[ctrl] result:', JSON.stringify(r.result.value).substring(0, 500));
          }
          else if (cmd === 'wasm') {
            if (instance.exports.get_report) {
              const rptr = instance.exports.get_report();
              if (rptr) {
                const u8 = new Uint8Array(memory.buffer, rptr, 65536);
                let end = 0;
                while (end < u8.length && u8[end] !== 0) end++;
                console.log('[wasm] report:', decoder.decode(u8.subarray(0, end)));
              }
            }
          }
          else if (cmd === 'newchat') {
            await cdpEval(`document.querySelector('.newchat')?.click()`);
            console.log('[ctrl] clicked New chat');
          }
          else if (cmd === 'q' || cmd === 'quit') {
            rl.close();
            await cdpClient.close();
            child.kill();
            // Write scan log
            const out = path.join(__dirname, '..', 'shell', 'wasm', 'yabs_scanner_report.json');
            fs.writeFileSync(out, JSON.stringify(scanLog, null, 2));
            console.log('[host] Report saved to', out);
            process.exit(0);
          }
          else {
            console.log('Unknown command. Type: send, read, click, eval, wasm, newchat, quit');
          }
        } catch (e) {
          console.error('[ctrl] error:', e.message);
        }

        ask();
      });
    };

    ask();

  } catch (err) {
    console.error('[launcher] fatal:', err.message);
    process.exit(1);
  }
})();
