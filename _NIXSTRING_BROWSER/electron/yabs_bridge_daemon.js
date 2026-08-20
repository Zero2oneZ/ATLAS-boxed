#!/usr/bin/env node
// yabs_bridge_daemon.js — Persistent bidirectional bridge for Electron ↔ /yabs
//
// CDP-CONNECT-ONLY MODE: Connects to an already-running Electron via CDP.
// Does NOT spawn Electron itself.
//
// Usage:
//   node yabs_bridge_daemon.js [target_url]
//
// Environment:
//   CDP_PORT    — Chrome DevTools Protocol port (default 9222)
//   BRIDGE_PORT — HTTP API port (default 7930)

const { spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const http = require('http');
const CDP = require('chrome-remote-interface');

const TARGET = process.argv[2] || process.env.TARGET_URL || 'http://localhost:7000/dashboard';
const CDP_PORT = parseInt(process.env.CDP_PORT || '9222', 10);
const BRIDGE_PORT = parseInt(process.env.BRIDGE_PORT || '7930', 10);
const ATLAS = '/data/Projects/ATLAS';
const DB_PY = path.join(__dirname, 'yabs_bridge_db.py');
const DB_PATH = path.join(ATLAS, 'stores', 'yabs_bridge.sqlite');

let cdpClient = null;
let state = { connected: false, url: TARGET, title: '', messages: [], clicks: [], mutations: [] };
let sessionId = null;
let pollingTimer = null;

// ── Python DB helper ───────────────────────────────────────────────────────
function dbCall(args) {
  return new Promise((resolve, reject) => {
    const child = require('child_process').spawn('python3', [DB_PY, ...args], { cwd: __dirname });
    let out = '';
    child.stdout.on('data', d => out += d);
    child.stderr.on('data', d => console.error('[db]', d.toString()));
    child.on('close', () => {
      try { resolve(JSON.parse(out)); }
      catch (e) { resolve({ ok: false, error: 'db parse: ' + e.message, raw: out }); }
    });
    child.on('error', reject);
  });
}

async function initDb() { await dbCall(['init', DB_PATH]); console.log('[db] initialized at', DB_PATH); }
async function insertSession(targetUrl, title) {
  const r = await dbCall(['insert_session', DB_PATH, targetUrl, title || '']);
  if (r.ok) sessionId = r.session_id;
  return r;
}
async function insertClick(data) {
  if (!sessionId) return;
  await dbCall(['insert_click', DB_PATH, String(sessionId), JSON.stringify(data)]);
}
async function insertMessage(role, text, source = 'bridge') {
  if (!sessionId) return;
  await dbCall(['insert_message', DB_PATH, String(sessionId), role, text, source]);
}
async function insertMutation(data) {
  if (!sessionId) return;
  await dbCall(['insert_mutation', DB_PATH, String(sessionId), JSON.stringify(data)]);
}
async function queryDb(sql, params = []) {
  return dbCall(['query', DB_PATH, sql, JSON.stringify(params)]);
}
async function closeSession() {
  if (!sessionId) return;
  await dbCall(['close_session', DB_PATH, String(sessionId)]);
}

// ── ATLAS backend forwarder ────────────────────────────────────────────────
const ATLAS_API = 'http://127.0.0.1:7000';
let atlasStatus = { ok: false, ts: 0 };

// ── ATLAS ingest ───────────────────────────────────────────────────────────
// This used to POST every poll's DOM scrape to /api/atlas/ingest as a chat turn
// keyed on node_path: state.url. It produced 24,786 rows — 99.3% of chat_turns
// — from 18 distinct strings, because a poll is not an event and a URL is not
// an identity. The capture was always right; only the destination was.
//
// Now: /api/tab/event, which is event-shaped and deduped on the server.
//   nav    fires only on URL CHANGE; the server keys the anchor by (case,url),
//          so a page reloaded fifty times is one anchor seen fifty times
//   clicks send only what is NEW since the last post, as one batch that becomes
//          one line in the TAB's own scoped chat — never the macro feed
// DOM turns are no longer ingested at all. Scraped page text is not conversation.
let lastSentUrl = null;
let sentClickCount = 0;

function tabId() {
  // the CDP target is the tab; fall back to the session so events still group
  return (state.targetId || ('sess-' + sessionId)).toString().slice(0, 32);
}

function postEvent(body) {
  try {
    const payload = JSON.stringify(body);
    const req = http.request(`${ATLAS_API}/api/tab/event`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(payload) }
    }, (res) => {
      let data = '';
      res.on('data', c => data += c);
      res.on('end', () => {
        try {
          const j = JSON.parse(data);
          if (j.ok && body.kind === 'nav' && j.anchor && j.anchor.new)
            console.log('[bridge] anchored', body.url);
        } catch (e) {}
      });
    });
    req.on('error', () => {});
    req.write(payload);
    req.end();
  } catch (e) { console.error('[bridge] event error:', e.message); }
}

async function ingestToAtlas(_turns, clicks) {
  // navigation — only when it actually changed
  if (state.url && state.url !== lastSentUrl) {
    lastSentUrl = state.url;
    postEvent({ tab_id: tabId(), kind: 'nav', url: state.url, title: state.title });
  }
  // clicks — only the ones not sent yet
  const all = clicks || [];
  if (all.length > sentClickCount) {
    const fresh = all.slice(sentClickCount);
    sentClickCount = all.length;
    postEvent({ tab_id: tabId(), kind: 'clicks', items: fresh });
  }
}

let currentPersona = { persona_id: 'director', name: 'NorthStar Director', mask: 'director' };
let lastOrchestratedMsg = '';

async function orchestrate(userMsg) {
  return new Promise((resolve, reject) => {
    const payload = JSON.stringify({
      stream_id: 'yabs-' + sessionId,
      message: userMsg,
      user_id: 'gui-user',
      node_path: state.url
    });
    const req = http.request(`${ATLAS_API}/api/dashboard/orchestrate`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(payload) }
    }, (res) => {
      let data = '';
      res.on('data', c => data += c);
      res.on('end', () => {
        try {
          const j = JSON.parse(data);
          if (j.ok && j.persona) {
            currentPersona = j.persona;
            console.log('[bridge] orchestrator →', currentPersona.persona_id, ':', userMsg.substring(0, 60));
          }
          resolve(j);
        } catch (e) { resolve({ ok: false, error: e.message }); }
      });
    });
    req.on('error', (e) => { console.error('[bridge] orchestrate error:', e.message); resolve({ ok: false }); });
    req.write(payload);
    req.end();
  });
}

async function pollAtlasStatus() {
  try {
    http.get(`${ATLAS_API}/api/atlas/status`, (res) => {
      let data = '';
      res.on('data', c => data += c);
      res.on('end', () => { try { atlasStatus = JSON.parse(data); } catch (e) {} });
    }).on('error', () => {});
  } catch (e) {}
}

// ── CDP helpers ────────────────────────────────────────────────────────────
async function cdpEval(js) {
  if (!cdpClient || !cdpClient.Runtime) return { result: { value: null } };
  try {
    return await cdpClient.Runtime.evaluate({ expression: js, returnByValue: true, awaitPromise: true });
  } catch (e) { console.error('[cdp] eval error:', e.message); return { result: { value: null } }; }
}

async function cdpClick(x, y) {
  if (!cdpClient || !cdpClient.Input) return;
  try {
    await cdpClient.Input.dispatchMouseEvent({ type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
    await cdpClient.Input.dispatchMouseEvent({ type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
  } catch (e) { console.error('[cdp] click error:', e.message); }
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
async function captureMessages() {
  const r = await cdpEval(`
    (function(){
      const msgs = [];
      const bubbles = Array.from(document.querySelectorAll('[class*="message"], [class*="bubble"], [class*="turn"], .msg, [class*="chat-row"]'));
      for (const b of bubbles) {
        const isUser = b.classList.contains('u') || b.classList.contains('user') || b.querySelector('.user') !== null;
        const isAgent = b.classList.contains('a') || b.classList.contains('assistant') || b.classList.contains('agent') || b.querySelector('.assistant') !== null;
        const role = isUser ? 'user' : (isAgent ? 'assistant' : 'unknown');
        msgs.push({ tag: b.tagName, class: b.className, text: b.innerText.substring(0, 500), role });
      }
      const ta = document.querySelector('textarea');
      return { messages: msgs, textarea: ta ? { placeholder: ta.placeholder, value: ta.value } : null };
    })()
  `);
  return r.result.value || { messages: [], textarea: null };
}

async function captureState() {
  const dom = await cdpEval(`
    (function(){
      const root = document.getElementById('root');
      const body = root ? root.innerHTML : document.body.innerHTML;
      const inputs = Array.from(document.querySelectorAll('input, textarea')).map(i => ({
        tag: i.tagName, id: i.id, placeholder: i.placeholder, class: i.className
      }));
      const buttons = Array.from(document.querySelectorAll('button')).slice(0, 20).map(b => ({
        tag: b.tagName, text: b.innerText.substring(0, 60), class: b.className
      }));
      return {
        url: location.href,
        title: document.title,
        inputs,
        buttons,
        bodyPreview: body.substring(0, 1000)
      };
    })()
  `);
  const val = dom.result.value || {};
  const msgs = await captureMessages();
  state.url = val.url || state.url;
  state.title = val.title || state.title;
  state.messages = msgs.messages;
  state.lastUpdate = Date.now();
  return { ...val, ...msgs };
}

// ── mutation observer injection ──────────────────────────────────────────
async function injectCapture() {
  const js = `
    (function(){
      if (window.__yabsBridgeInjected) return 'already injected';
      window.__yabsBridgeInjected = true;

      document.addEventListener('click', function(e){
        const el = e.target;
        const info = {
          tag: el.tagName,
          id: el.id || null,
          class: el.className || null,
          text: (el.innerText || el.textContent || '').substring(0, 200),
          x: e.clientX,
          y: e.clientY,
          ts: Date.now()
        };
        if (!window.__yabsClicks) window.__yabsClicks = [];
        window.__yabsClicks.push(info);
        if (window.__yabsClicks.length > 500) window.__yabsClicks.shift();
      }, true);

      const feed = document.getElementById('chatfeed') || document.getElementById('root');
      if (feed) {
        const mo = new MutationObserver(function(recs){
          if (!window.__yabsMutations) window.__yabsMutations = [];
          for (const r of recs) {
            window.__yabsMutations.push({
              type: r.type,
              added: r.addedNodes.length,
              removed: r.removedNodes.length,
              target: (r.target.id || r.target.className || r.target.tagName).toString().substring(0, 100),
              ts: Date.now()
            });
          }
          if (window.__yabsMutations.length > 500) window.__yabsMutations.splice(0, window.__yabsMutations.length - 500);
        });
        mo.observe(feed, { childList: true, subtree: true });
      }

      // ── scroll-twitch fix: block scrollIntoView when user has scrolled up ──
      (function(){
        if (window.__scrollFixed) return 'already fixed';
        const container = document.querySelector('.messages-container');
        if (!container) return 'no messages-container';
        const orig = Element.prototype.scrollIntoView;
        Element.prototype.scrollIntoView = function(opts) {
          const inChat = this.closest && this.closest('.messages-container');
          if (inChat) {
            const el = document.querySelector('.messages-container');
            const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight <= 150;
            if (!nearBottom) {
              console.log('[scroll-fix] blocked snap (user scrolled up)');
              return;
            }
          }
          return orig.call(this, opts);
        };
        window.__scrollFixed = true;
        return 'scroll fix injected';
      })();

      return 'injected ok';
    })()
  `;
  const r = await cdpEval(js);
  console.log('[bridge] capture:', r.result.value);
}

// ── knowledge pre-prompt ─────────────────────────────────────────────────
function loadKnowledge() {
  const parts = [];
  try {
    const claudeMd = fs.readFileSync(path.join(ATLAS, 'CLAUDE.md'), 'utf8');
    parts.push('=== ATLAS ARCHITECTURE ===\n' + claudeMd.substring(0, 3000));
  } catch (e) {}
  try {
    const dccOut = spawnSync('bash', ['-c', `cd ${ATLAS} && bin/dcc status --json 2>/dev/null || echo {}`], { encoding: 'utf8' });
    parts.push('=== DCC STATUS ===\n' + dccOut.stdout.substring(0, 1000));
  } catch (e) {}
  try {
    const tasks = fs.readFileSync(path.join(ATLAS, 'MASTERMIND', 'loop_tasks.jsonl'), 'utf8');
    const lines = tasks.split('\n').filter(l => l.trim()).slice(-10);
    parts.push('=== RECENT TASKS ===\n' + lines.join('\n').substring(0, 1500));
  } catch (e) {}
  return parts.join('\n\n');
}

// ── systems_it wrapper ─────────────────────────────────────────────────────
function systemsIt(args) {
  return new Promise((resolve, reject) => {
    const sub = args[0] || 'status';
    const rest = args.slice(1);
    let bin = null;
    if (sub === 'dcc') bin = 'bin/dcc';
    else if (sub === 'mm') bin = 'bin/mm';
    else if (sub === 'sen') bin = 'bin/sen';
    else if (sub === 'status') {
      resolve({ ok: true, systems: ['dcc', 'mm', 'sen'], note: 'use systems_it <system> <args>' });
      return;
    }
    if (!bin) {
      resolve({ ok: false, error: 'unknown system: ' + sub });
      return;
    }
    const { spawn } = require('child_process');
    const child = spawn('bash', ['-c', `cd ${ATLAS} && ${bin} ${rest.join(' ')}`], { cwd: ATLAS, env: process.env });
    let out = '';
    child.stdout.on('data', d => out += d);
    child.stderr.on('data', d => out += d);
    child.on('close', code => resolve({ ok: code === 0, returncode: code, output: out.substring(0, 2000) }));
    child.on('error', err => reject(err));
  });
}

// ── MCP JSON-RPC handler ───────────────────────────────────────────────────
const MCP_TOOLS = [
  { name: 'browser_state', description: 'Get current browser state: URL, title, messages, clicks' },
  { name: 'browser_click', description: 'Click an element by CSS selector or x,y coordinates' },
  { name: 'browser_send', description: 'Type and submit a chat message' },
  { name: 'browser_eval', description: 'Evaluate JavaScript in the page context' },
  { name: 'browser_history', description: 'Query cached chat history from SQLite' },
  { name: 'systems_it', description: 'Invoke ATLAS backend system (dcc, mm, sen)' },
];

async function handleMcp(req) {
  const { method, params, id } = req;
  if (method === 'tools/list') {
    return { jsonrpc: '2.0', id, result: { tools: MCP_TOOLS } };
  }
  if (method === 'tools/call') {
    const tool = params?.name;
    const args = params?.arguments || {};
    try {
      let result = null;
      if (tool === 'browser_state') {
        await captureState();
        result = state;
      } else if (tool === 'browser_click') {
        if (args.selector) await cdpEval(`document.querySelector('${args.selector.replace(/'/g, "\\'")}').click()`);
        else if (args.x != null && args.y != null) await cdpClick(args.x, args.y);
        result = { ok: true };
      } else if (tool === 'browser_send') {
        const text = args.text || '';
        const domInfo = await captureState();
        if (domInfo.inputs?.length) {
          const input = domInfo.inputs.find(i => i.tag === 'TEXTAREA') || domInfo.inputs[0];
          if (input) await cdpEval(`document.querySelector('${input.class ? '.' + input.class.split(' ').join('.') : input.tag}').focus()`);
        }
        await cdpType(text);
        await cdpClient.Input.dispatchKeyEvent({ type: 'keyDown', key: 'Enter', code: 'Enter' });
        await cdpClient.Input.dispatchKeyEvent({ type: 'keyUp', key: 'Enter', code: 'Enter' });
        insertMessage('user', text, 'mcp');
        result = { ok: true, sent: text };
      } else if (tool === 'browser_eval') {
        const r = await cdpEval(args.js || '');
        result = { ok: true, result: r.result.value };
      } else if (tool === 'browser_history') {
        const limit = args.limit || 50;
        const q = await queryDb('SELECT ts, role, text, source FROM messages WHERE session_id = ? ORDER BY ts DESC LIMIT ?', [sessionId, limit]);
        result = { messages: q.rows || [] };
      } else if (tool === 'systems_it') {
        result = await systemsIt(args.args || []);
      } else {
        result = { ok: false, error: 'unknown tool: ' + tool };
      }
      return { jsonrpc: '2.0', id, result: { content: [{ type: 'text', text: JSON.stringify(result, null, 2) }] } };
    } catch (e) {
      return { jsonrpc: '2.0', id, error: { code: -32000, message: e.message } };
    }
  }
  return { jsonrpc: '2.0', id, error: { code: -32601, message: 'method not found' } };
}

// ── HTTP bridge server ─────────────────────────────────────────────────────
function startBridgeServer() {
  const server = http.createServer(async (req, res) => {
    res.setHeader('Access-Control-Allow-Origin', '*');
    res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
    res.setHeader('Access-Control-Allow-Headers', 'Content-Type');
    if (req.method === 'OPTIONS') { res.writeHead(204); res.end(); return; }
    const url = new URL(req.url, `http://${req.headers.host}`);

    if (url.pathname === '/mcp') {
      let body = '';
      req.on('data', c => body += c);
      req.on('end', async () => {
        try {
          const j = JSON.parse(body);
          const resp = await handleMcp(j);
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify(resp));
        } catch (e) {
          res.writeHead(400, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ jsonrpc: '2.0', error: { code: -32700, message: e.message } }));
        }
      });
      return;
    }

    if (url.pathname === '/state' && req.method === 'GET') {
      await captureState();
      state.currentPersona = currentPersona;
      state.orchestrator = { lastWindowId: state.lastWindowId, lastMsg: lastOrchestratedMsg };
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(state, null, 2));
      return;
    }

    if (url.pathname === '/messages' && req.method === 'GET') {
      await captureState();
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(state.messages, null, 2));
      return;
    }

    if (url.pathname === '/clicks' && req.method === 'GET') {
      const q = await queryDb('SELECT ts, tag, element_id, class, text, x, y FROM clicks WHERE session_id = ? ORDER BY ts DESC LIMIT 100', [sessionId]);
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(q.rows || [], null, 2));
      return;
    }

    if (url.pathname === '/history' && req.method === 'GET') {
      const limit = parseInt(url.searchParams.get('limit') || '50', 10);
      const q = await queryDb('SELECT ts, role, text, source FROM messages WHERE session_id = ? ORDER BY ts DESC LIMIT ?', [sessionId, limit]);
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(q.rows || [], null, 2));
      return;
    }

    if (url.pathname === '/send' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c);
      req.on('end', async () => {
        try {
          const j = JSON.parse(body);
          const text = j.text || '';
          const domInfo = await captureState();
          if (domInfo.inputs?.length) {
            const input = domInfo.inputs.find(i => i.tag === 'TEXTAREA') || domInfo.inputs[0];
            if (input) {
              const sel = input.id ? `#${input.id}` : (input.class ? input.class.split(' ').join('.') : input.tag);
              await cdpEval(`document.querySelector('${sel}').focus()`);
            }
          }
          await cdpType(text);
          await cdpClient.Input.dispatchKeyEvent({ type: 'keyDown', key: 'Enter', code: 'Enter' });
          await cdpClient.Input.dispatchKeyEvent({ type: 'keyUp', key: 'Enter', code: 'Enter' });
          insertMessage('user', text, 'api');
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: true, sent: text }));
        } catch (e) {
          res.writeHead(500, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: false, error: e.message }));
        }
      });
      return;
    }

    if (url.pathname === '/eval' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c);
      req.on('end', async () => {
        try {
          const j = JSON.parse(body);
          const r = await cdpEval(j.js || '');
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: true, result: r.result.value }));
        } catch (e) {
          res.writeHead(500, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: false, error: e.message }));
        }
      });
      return;
    }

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
              const msgs = document.querySelectorAll('.msg, [class*="message"], [class*="bubble"]');
              if (${idx} < 0 || ${idx} >= msgs.length) return { ok: false, error: 'index out of range', count: msgs.length };
              const m = msgs[${idx}];
              const isAgent = m.classList.contains('a') || m.classList.contains('assistant') || m.classList.contains('agent');
              m.innerText = ${JSON.stringify(text)};
              return { ok: true, index: ${idx}, isAgent: isAgent, newText: ${JSON.stringify(text)} };
            })()
          `;
          const r = await cdpEval(js);
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: true, result: r.result.value }));
        } catch (e) {
          res.writeHead(500, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: false, error: e.message }));
        }
      });
      return;
    }

    if (url.pathname === '/click' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c);
      req.on('end', async () => {
        try {
          const j = JSON.parse(body);
          if (j.selector) await cdpEval(`document.querySelector('${j.selector.replace(/'/g, "\\'")}').click()`);
          else if (j.x != null && j.y != null) await cdpClick(j.x, j.y);
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: true }));
        } catch (e) {
          res.writeHead(500, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: false, error: e.message }));
        }
      });
      return;
    }

    if (url.pathname === '/systems_it' && req.method === 'POST') {
      let body = '';
      req.on('data', c => body += c);
      req.on('end', async () => {
        try {
          const j = JSON.parse(body);
          const result = await systemsIt(j.args || []);
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify(result));
        } catch (e) {
          res.writeHead(500, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ ok: false, error: e.message }));
        }
      });
      return;
    }

    if (url.pathname === '/scrollfix' && req.method === 'POST') {
      try {
        const r = await cdpEval(`
          (function(){
            if (window.__scrollFixed) return 'already fixed';
            const container = document.querySelector('.messages-container');
            if (!container) return 'no messages-container';
            const orig = Element.prototype.scrollIntoView;
            Element.prototype.scrollIntoView = function(opts) {
              const inChat = this.closest && this.closest('.messages-container');
              if (inChat) {
                const el = document.querySelector('.messages-container');
                const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight <= 150;
                if (!nearBottom) { console.log('[scroll-fix] blocked snap (user scrolled up)'); return; }
              }
              return orig.call(this, opts);
            };
            window.__scrollFixed = true;
            return 'scroll fix injected';
          })()
        `);
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ ok: true, result: r.result.value }));
      } catch (e) {
        res.writeHead(500, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ ok: false, error: e.message }));
      }
      return;
    }

    if (url.pathname === '/knowledge' && req.method === 'GET') {
      const knowledge = loadKnowledge();
      res.writeHead(200, { 'Content-Type': 'text/plain' });
      res.end(knowledge);
      return;
    }

    if (url.pathname === '/atlas/status' && req.method === 'GET') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(atlasStatus, null, 2));
      return;
    }

    res.writeHead(404, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ ok: false, error: 'unknown endpoint', endpoints: ['/state','/messages','/clicks','/history','/send','/eval','/edit','/click','/mcp','/systems_it','/knowledge'] }));
  });

  server.listen(BRIDGE_PORT, '127.0.0.1', () => {
    console.log(`[bridge] HTTP API live on http://127.0.0.1:${BRIDGE_PORT}`);
    console.log('  GET  /state     → full browser snapshot');
    console.log('  GET  /messages  → chat messages');
    console.log('  GET  /clicks    → recent button clicks');
    console.log('  GET  /history   → cached message history');
    console.log('  GET  /knowledge → system knowledge pre-prompt');
    console.log('  POST /send      → submit chat message');
    console.log('  POST /eval      → run JS in page');
    console.log('  POST /edit      → edit message by index');
    console.log('  POST /click     → click element');
    console.log('  POST /mcp       → JSON-RPC 2.0 MCP endpoint');
    console.log('  POST /systems_it → invoke ATLAS backend tool');
  });
}

// ── CDP connect-only (no Electron spawn) ───────────────────────────────────
function waitForCDP() {
  return new Promise((resolve, reject) => {
    let attempts = 0;
    const tryConnect = () => {
      http.get(`http://127.0.0.1:${CDP_PORT}/json/list`, (res) => {
        let data = '';
        res.on('data', c => data += c);
        res.on('end', () => {
          try {
            const tabs = JSON.parse(data);
            console.log('[bridge] CDP ready. Tabs:', tabs.length);
            resolve(tabs);
          } catch (e) { reject(e); }
        });
      }).on('error', () => {
        attempts++;
        if (attempts > 60) reject(new Error('CDP never came up'));
        else setTimeout(tryConnect, 500);
      });
    };
    tryConnect();
  });
}

// ── main ───────────────────────────────────────────────────────────────────
(async () => {
  try {
    await initDb();

    console.log('[bridge] Waiting for CDP on :' + CDP_PORT + '…');
    await waitForCDP();

    cdpClient = await CDP({ port: CDP_PORT });
    console.log('[bridge] CDP connected');
    await cdpClient.Page.enable();
    await cdpClient.Runtime.enable();
    await cdpClient.DOM.enable();

    console.log('[bridge] Navigating to', TARGET);
    await cdpClient.Page.navigate({ url: TARGET });
    await new Promise(r => setTimeout(r, 4000));

    await injectCapture();

    const domInfo = await captureState();
    await insertSession(TARGET, domInfo.title);
    console.log('[bridge] session', sessionId, 'started');

    // Initial ATLAS status poll
    await pollAtlasStatus();

    pollingTimer = setInterval(async () => {
      await captureState();
      const r = await cdpEval('(function(){ var c=window.__yabsClicks||[]; window.__yabsClicks=[]; return c; })()');
      const clicks = r.result.value || [];
      for (const c of clicks) { state.clicks.push(c); insertClick(c); }
      const m = await cdpEval('(function(){ var c=window.__yabsMutations||[]; window.__yabsMutations=[]; return c; })()');
      const muts = m.result.value || [];
      for (const mu of muts) { state.mutations.push(mu); insertMutation(mu); }
      // ── Route new user messages through orchestrator ──
      const userMsgs = state.messages.filter(msg => msg.role === 'user' && msg.text && msg.text !== lastOrchestratedMsg);
      if (userMsgs.length > 0) {
        const latest = userMsgs[userMsgs.length - 1];
        lastOrchestratedMsg = latest.text;
        const orchResult = await orchestrate(latest.text);
        if (orchResult.ok) {
          state.currentPersona = currentPersona;
          state.lastWindowId = orchResult.window_id;
        }
      }
      // Forward recent messages to ATLAS backend every ~10s (every 5th tick)
      if (state.messages.length > 0 && Date.now() % 10000 < 2500) {
        await ingestToAtlas(state.messages.slice(-5), clicks);
      }
      // Refresh ATLAS status every ~30s
      if (Date.now() % 30000 < 2500) {
        await pollAtlasStatus();
      }
    }, 2000);

    startBridgeServer();

    process.on('SIGINT', async () => {
      console.log('\n[bridge] shutting down…');
      if (pollingTimer) clearInterval(pollingTimer);
      await closeSession();
      await cdpClient.close();
      process.exit(0);
    });

  } catch (err) {
    console.error('[bridge] fatal:', err.message);
    process.exit(1);
  }
})();
