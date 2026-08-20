#!/usr/bin/env node
// cdp_yabs_auto.js — NON-INTERACTIVE version.
// Launches Electron → navigates to /yabs → reads chat → sends a message → reads again → exits.

const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');
const http = require('http');
const CDP = require('chrome-remote-interface');

const TARGET = 'http://localhost:7000/dashboard';
const CDP_PORT = 9222;

let cdpClient = null;
let scanLog = [];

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

function launchElectron() {
  return new Promise((resolve, reject) => {
    console.log('[launcher] Starting Electron with CDP :' + CDP_PORT + '…');
    const child = spawn('/run/current-system/sw/bin/nix', [
      'shell', 'nixpkgs#electron',
      '--command', 'electron', '.',
      '--no-sandbox',
      `--remote-debugging-port=${CDP_PORT}`
    ], {
      cwd: path.dirname(__filename),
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

// ── main ───────────────────────────────────────────────────────────────────
(async () => {
  try {
    const { child } = await launchElectron();

    cdpClient = await CDP({ port: CDP_PORT });
    console.log('[cdp] Connected');
    await cdpClient.Page.enable();
    await cdpClient.Runtime.enable();
    await cdpClient.DOM.enable();
    await cdpClient.Input.enable();

    console.log('[cdp] Navigating to', TARGET);
    await cdpClient.Page.navigate({ url: TARGET });
    await new Promise(r => setTimeout(r, 4000));

    // ── STEP 1: Read initial DOM ────────────────────────────────────────
    console.log('\n── STEP 1: read initial chat DOM ──');
    let domInfo = await cdpGetDom();
    console.log('  title:', domInfo.title);
    console.log('  messages:', domInfo.messageCount);
    console.log('  input:', domInfo.inputSelector || 'none');
    console.log('  send:', domInfo.sendSelector || 'none');
    scanLog.push({ ts: Date.now(), kind: 'dom_read', ...domInfo });

    // ── STEP 2: Send a message ──────────────────────────────────────────
    console.log('\n── STEP 2: send test message ──');
    const testMsg = 'hello from wasm scanner ' + new Date().toISOString().slice(11, 19);
    if (domInfo.inputSelector) {
      await cdpEval(`document.querySelector('${domInfo.inputSelector.replace(/'/g, "\\'")}').focus()`);
    }
    await cdpType(testMsg);
    if (domInfo.sendSelector) {
      await cdpEval(`document.querySelector('${domInfo.sendSelector.replace(/'/g, "\\'")}').click()`);
    } else {
      await cdpClient.Input.dispatchKeyEvent({ type: 'keyDown', key: 'Enter', code: 'Enter' });
      await cdpClient.Input.dispatchKeyEvent({ type: 'keyUp', key: 'Enter', code: 'Enter' });
    }
    console.log('  sent:', testMsg);
    scanLog.push({ ts: Date.now(), kind: 'send', text: testMsg });

    await new Promise(r => setTimeout(r, 3000));

    // ── STEP 3: Read updated DOM ────────────────────────────────────────
    console.log('\n── STEP 3: read updated chat DOM ──');
    domInfo = await cdpGetDom();
    console.log('  messages now:', domInfo.messageCount);
    console.log('  last 3:', domInfo.messages?.slice(-3).map(m => `[${m.role}] ${m.text.substring(0, 60)}`));
    scanLog.push({ ts: Date.now(), kind: 'dom_read_after', ...domInfo });

    // ── STEP 4: Screenshot ────────────────────────────────────────────
    console.log('\n── STEP 4: screenshot ──');
    try {
      const { data } = await cdpClient.Page.captureScreenshot({ format: 'png' });
      const pngPath = path.join(__dirname, '..', 'shell', 'wasm', 'yabs_screenshot.png');
      fs.writeFileSync(pngPath, Buffer.from(data, 'base64'));
      console.log('  saved to', pngPath);
    } catch (e) {
      console.log('  screenshot skipped:', e.message);
    }

    // ── Cleanup ───────────────────────────────────────────────────────
    console.log('\n── DONE ──');
    const outPath = path.join(__dirname, '..', 'shell', 'wasm', 'yabs_scanner_report.json');
    fs.writeFileSync(outPath, JSON.stringify(scanLog, null, 2));
    console.log('Report saved to', outPath);

    await cdpClient.close();
    child.kill();
    process.exit(0);

  } catch (err) {
    console.error('[launcher] fatal:', err.message);
    process.exit(1);
  }
})();
