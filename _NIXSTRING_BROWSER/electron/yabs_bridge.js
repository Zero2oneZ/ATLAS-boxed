#!/usr/bin/env node
// yabs_bridge.js — Bidirectional bridge between Electron (/yabs) and terminal Claude.
//
// What it does:
//   1. Launches Electron → loads http://localhost:7000/dashboard
//   2. Connects CDP, injects a MutationObserver to capture every click + chat mutation
//   3. Serves an HTTP API on :7930 so the terminal Claude can read state + inject commands
//
// Background launch:
//   cd /data/Projects/ATLAS/_NIXSTRING_BROWSER/electron
//   nohup node yabs_bridge.js > /tmp/yabs_bridge.log 2>&1 &
//
// Terminal Claude queries:
//   curl -s http://127.0.0.1:7930/state | jq .
//   curl -s http://127.0.0.1:7930/messages
//   curl -s http://127.0.0.1:7930/clicks
//
// Terminal Claude commands:
//   curl -X POST http://127.0.0.1:7930/send -H 'Content-Type: application/json' -d '{"text":"hello"}'
//   curl -X POST http://127.0.0.1:7930/eval  -H 'Content-Type: application/json' -d '{"js":"document.title='x'"}'
//   curl -X POST http://127.0.0.1:7930/edit  -H 'Content-Type: application/json' -d '{"index":0,"text":"new ai response"}'

const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');
const http = require('http');
const CDP = require('chrome-remote-interface');

const TARGET = 'http://localhost:7000/dashboard';
const CDP_PORT = 9222;
const BRIDGE_PORT = 7930;
const REPORT_PATH = path.join(__dirname, '..', 'shell', 'wasm', 'yabs_bridge_state.json');
const LOG_PATH = path.join(__dirname, '..', 'shell', 'wasm', 'yabs_bridge_events.jsonl');

let cdpClient = null;
let state = {
  connected: false,
  url: TARGET,
  title: '',
  messages: [],
  clicks: [],
  mutations: [],
  lastUpdate: Date.now(),
};

// ── CDP helpers ────────────────────────────────────────────────────────────
async function cdpEval(js) {
  if (!cdpClient || !cdpClient.Runtime) return { result: { value: null } };
  try {
    return await cdpClient.Runtime.evaluate({ expression: js, returnByValue: true, awaitPromise: true });
  } catch (e) { console.error('[cdp] eval error:', e.message); return { result: { value: null } }; }
}

async function cdpType(text) {
  if (!cdpClient || !cdpClient.Input) return;
  try {
    for (const ch of text) {
      await cdpClient.Input.dispatchKeyEvent({ type: 'keyDown', text: ch });
      await cdpClient.Input.dispatchKeyEvent({ type: 'keyUp', text: ch });
    }
  } catch (e) { console.error('[cdp] type error:', e.message); }
}

// ── state capture ──────────────────────────────────────────────────────────
async function captureState() {
  const r = await cdpEval(`
    (function(){
      const feed = document.getElementById('chatfeed');
      const msgs = Array.from(document.querySelectorAll('.msg')).map((m,i) => ({
        index: i,
        role: m.classList.contains('u') ? 'user' : (m.classList.contains('a') ? 'agent' : 'unknown'),
        text: m.innerText,
        html: m.outerHTML.substring(0, 500),
      }));
      const input = document.querySelector('input[type="text"], textarea, [contenteditable]');
      const sendBtn = document.querySelector('button[type="submit"], .send-button, .send');
      return {
        url: location.href,
        title: document.title,
        messages: msgs,
        messageCount: msgs.length,
        inputSelector: input ? input.tagName + (input.id ? '#' + input.id : '') + (input.className ? '.' + input.className.split(' ').join('.') : '') : null,
        sendSelector: sendBtn ? sendBtn.tagName + (sendBtn.id ? '#' + sendBtn.id : '') + (sendBtn.className ? '.' + sendBtn.className.split(' ').join('.') : '') : null,
        pickerOpen: !!document.getElementById('picker'),
      };
    })()
  `);
  const val = r.result.value || {};
  state.url = val.url || state.url;
  state.title = val.title || state.title;
  state.messages = val.messages || state.messages;
  state.lastUpdate = Date.now();
  return val;
}

function logEvent(kind, payload) {
  const line = JSON.stringify({ ts: Date.now(), kind, ...payload });
  fs.appendFileSync(LOG_PATH, line + '\n');
}

// ── Electron launch ────────────────────────────────────────────────────────
function launchElectron() {
  return new Promise((resolve, reject) => {
    console.log('[bridge] Starting Electron (nix shell) with CDP :' + CDP_PORT + '…');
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
    let attempts = 0;
    const tryConnect = () => {
      http.get(`http://127.0.0.1:${CDP_PORT}/json/list`, (res) => {
        let data = '';
        res.on('data', c => data += c);
        res.on('end', () => {
          try {
            const tabs = JSON.parse(data);
            console.log('[bridge] CDP ready. Tabs:', tabs.length);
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

// ── HTTP bridge server (:7930) ────────────────────────────────────────────
function startBridgeServer() {
  const server = http.createServer(async (req, res) => {
    res.setHeader('Access-Control-Allow-Origin', '*');
    res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
    res.setHeader('Access-Control-Allow-Headers', 'Content-Type');
    if (req.method === 'OPTIONS') { res.writeHead(204); res.end(); return; }

    const url = new URL(req.url, `http://${req.headers.host}`);

    // ── GET /state ── full dump
    if (url.pathname === '/state' && req.method === 'GET') {
      await captureState();
      const payload = JSON.stringify(state, null, 2);
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(payload);
      return;
    }

    // ── GET /messages ── just chat messages
    if (url.pathname === '/messages' && req.method === 'GET') {
      await captureState();
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(state.messages, null, 2));
      return;
    }

    // ── GET /clicks ── recent button clicks
    if (url.pathname === '/clicks' && req.method === 'GET') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(state.clicks.slice(-50), null, 2));
      return;
    }

    // ── POST /send ── type + submit a message
    if (url.pathname === '/send' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c);
      req.on('end', async () => {
        try {
          const j = JSON.parse(body);
          const text = j.text || '';
          const domInfo = await captureState();
          if (domInfo.inputSelector) {
            await cdpEval(`document.querySelector('${domInfo.inputSelector.replace(/'/g, "\\'")}').focus()`);
          }
          await cdpType(text);
          if (domInfo.sendSelector) {
            await cdpEval(`document.querySelector('${domInfo.sendSelector.replace(/'/g, "\\'")}').click()`);
          } else {
            await cdpClient.Input.dispatchKeyEvent({ type: 'keyDown', key: 'Enter', code: 'Enter' });
            await cdpClient.Input.dispatchKeyEvent({ type: 'keyUp', key: 'Enter', code: 'Enter' });
          }
          logEvent('send', { text });
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: true, sent: text }));
        } catch (e) {
          res.writeHead(500, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: false, error: e.message }));
        }
      });
      return;
    }

    // ── POST /eval ── run arbitrary JS in page context
    if (url.pathname === '/eval' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c);
      req.on('end', async () => {
        try {
          const j = JSON.parse(body);
          const r = await cdpEval(j.js || '');
          logEvent('eval', { js: (j.js || '').substring(0, 200), result: r.result.value });
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: true, result: r.result.value }));
        } catch (e) {
          res.writeHead(500, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: false, error: e.message }));
        }
      });
      return;
    }

    // ── POST /edit ── edit a specific AI message by index
    if (url.pathname === '/edit' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c);
      req.on('end', async () => {
        try {
          const j = JSON.parse(body);
          const idx = j.index ?? -1;
          const text = j.text || '';
          const js = `
            (function(){
              const msgs = document.querySelectorAll('.msg');
              if (${idx} < 0 || ${idx} >= msgs.length) return { ok: false, error: 'index out of range' };
              const m = msgs[${idx}];
              // Only edit agent messages (class 'a')
              const isAgent = m.classList.contains('a');
              m.innerText = ${JSON.stringify(text)};
              return { ok: true, index: ${idx}, isAgent: isAgent, newText: ${JSON.stringify(text)} };
            })()
          `;
          const r = await cdpEval(js);
          logEvent('edit', { index: idx, text: text.substring(0, 200), result: r.result.value });
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: true, result: r.result.value }));
        } catch (e) {
          res.writeHead(500, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: false, error: e.message }));
        }
      });
      return;
    }

    // ── POST /click ── click at coordinates or selector
    if (url.pathname === '/click' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c);
      req.on('end', async () => {
        try {
          const j = JSON.parse(body);
          if (j.selector) {
            await cdpEval(`document.querySelector('${j.selector.replace(/'/g, "\\'")}').click()`);
          } else if (j.x != null && j.y != null) {
            await cdpClient.Input.dispatchMouseEvent({ type: 'mousePressed', x: j.x, y: j.y, button: 'left', clickCount: 1 });
            await cdpClient.Input.dispatchMouseEvent({ type: 'mouseReleased', x: j.x, y: j.y, button: 'left', clickCount: 1 });
          }
          logEvent('click', j);
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: true }));
        } catch (e) {
          res.writeHead(500, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: false, error: e.message }));
        }
      });
      return;
    }

    // 404
    res.writeHead(404, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ ok: false, error: 'unknown endpoint' }));
  });

  server.listen(BRIDGE_PORT, '127.0.0.1', () => {
    console.log(`[bridge] HTTP API live on http://127.0.0.1:${BRIDGE_PORT}`);
    console.log('  GET  /state     → full DOM + messages + clicks');
    console.log('  GET  /messages  → just chat messages');
    console.log('  GET  /clicks    → recent button clicks');
    console.log('  POST /send      → {text:"..."}  — submit chat message');
    console.log('  POST /eval      → {js:"..."}   — run JS in page');
    console.log('  POST /edit      → {index:0, text:"..."} — edit message by index');
    console.log('  POST /click     → {selector:"..."} or {x:123, y:456}');
  });
}

// ── mutation observer injection (click capture) ──────────────────────────
async function injectClickCapture() {
  const js = `
    (function(){
      if (window.__yabsBridgeInjected) return 'already injected';
      window.__yabsBridgeInjected = true;

      // Capture all clicks
      document.addEventListener('click', function(e){
        const el = e.target;
        const info = {
          tag: el.tagName,
          id: el.id || null,
          class: el.className || null,
          text: (el.innerText || el.textContent || '').substring(0, 100),
          x: e.clientX,
          y: e.clientY,
          ts: Date.now()
        };
        // Store in a global queue the bridge can read
        if (!window.__yabsClicks) window.__yabsClicks = [];
        window.__yabsClicks.push(info);
        if (window.__yabsClicks.length > 200) window.__yabsClicks.shift();
        console.log('[yabs-bridge] click:', info.tag, info.id, info.text.substring(0, 40));
      }, true);

      // Capture chat mutations
      const feed = document.getElementById('chatfeed');
      if (feed) {
        const mo = new MutationObserver(function(recs){
          if (!window.__yabsMutations) window.__yabsMutations = [];
          for (const r of recs) {
            window.__yabsMutations.push({
              type: r.type,
              added: r.addedNodes.length,
              removed: r.removedNodes.length,
              ts: Date.now()
            });
          }
          if (window.__yabsMutations.length > 200) window.__yabsMutations.splice(0, window.__yabsMutations.length - 200);
        });
        mo.observe(feed, { childList: true, subtree: true });
      }

      // Heartbeat every 2s
      setInterval(function(){
        if (!window.__yabsHeartbeats) window.__yabsHeartbeats = 0;
        window.__yabsHeartbeats++;
      }, 2000);

      return 'injected ok';
    })()
  `;
  const r = await cdpEval(js);
  console.log('[bridge] click capture:', r.result.value);
}

// ── main ───────────────────────────────────────────────────────────────────
(async () => {
  try {
    // clean old logs
    try { fs.unlinkSync(LOG_PATH); } catch (e) {}

    const { child } = await launchElectron();

    cdpClient = await CDP({ port: CDP_PORT });
    console.log('[bridge] CDP connected');
    await cdpClient.Page.enable();
    await cdpClient.Runtime.enable();
    await cdpClient.DOM.enable();
    // Input domain does not require enable() — dispatch methods work directly

    // Navigate to yabs
    console.log('[bridge] Navigating to', TARGET);
    await cdpClient.Page.navigate({ url: TARGET });
    await new Promise(r => setTimeout(r, 4000));

    // Inject click/mutation capture
    await injectClickCapture();

    // Initial state capture
    await captureState();
    fs.writeFileSync(REPORT_PATH, JSON.stringify(state, null, 2));

    // Start background polling: capture state every 2 seconds
    setInterval(async () => {
      await captureState();
      // Pull captured clicks from page global
      const r = await cdpEval('(function(){ var c=window.__yabsClicks||[]; window.__yabsClicks=[]; return c; })()');
      const clicks = r.result.value || [];
      for (const c of clicks) {
        state.clicks.push(c);
        logEvent('click', c);
      }
      // Pull mutations
      const m = await cdpEval('(function(){ var c=window.__yabsMutations||[]; window.__yabsMutations=[]; return c; })()');
      const muts = m.result.value || [];
      for (const mu of muts) {
        state.mutations.push(mu);
        logEvent('mutation', mu);
      }
      // Persist report
      fs.writeFileSync(REPORT_PATH, JSON.stringify(state, null, 2));
    }, 2000);

    // Start HTTP bridge server
    startBridgeServer();

    // Graceful shutdown
    process.on('SIGINT', async () => {
      console.log('\n[bridge] shutting down…');
      await cdpClient.close();
      child.kill();
      process.exit(0);
    });

  } catch (err) {
    console.error('[bridge] fatal:', err.message);
    process.exit(1);
  }
})();
