#!/usr/bin/env node
/**
 * cdp_sweep.js — click every top-level control in the shell and report which
 * ones blank the window ("black screen") or throw.
 *
 * Reloads between clicks so each control is tested from a clean render.
 * Usage: node cdp_sweep.js [groupSelector ...]   (default: subtabs + topnav + rail)
 */
const CDP = require('chrome-remote-interface');

const PORT = parseInt(process.env.CDP_PORT || '9222', 10);
const GROUPS = process.argv.slice(2).length
  ? process.argv.slice(2)
  : ['.topnav button', '.subtab', '.side-app.rail-item'];

const HEALTH = `(() => {
  const root = document.getElementById('root');
  const txt = (document.body.innerText || '').trim();
  return {
    rootKids: root ? root.children.length : 0,
    textLen: txt.length,
    // a blanked React tree still has <div id=root> but nothing painted inside
    blank: !root || root.children.length === 0 || txt.length < 40,
  };
})()`;

async function main() {
  const client = await CDP({ port: PORT });
  const { Page, Runtime } = client;
  await Promise.all([Page.enable(), Runtime.enable()]);

  const errors = [];
  Runtime.exceptionThrown(({ exceptionDetails }) =>
    errors.push(exceptionDetails.exception?.description || exceptionDetails.text));

  const ev = async (expr) => {
    const { result, exceptionDetails } = await Runtime.evaluate({
      expression: expr, returnByValue: true, awaitPromise: true });
    if (exceptionDetails) throw new Error(exceptionDetails.text);
    return result.value;
  };
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const reload = async () => { await Page.reload({ ignoreCache: false }); await sleep(4500); };

  await reload();
  const baseline = await ev(HEALTH);
  console.log('baseline:', JSON.stringify(baseline));
  if (baseline.blank) { console.log('!! baseline already blank — aborting'); await client.close(); return; }

  const results = [];
  for (const sel of GROUPS) {
    const n = await ev(`document.querySelectorAll(${JSON.stringify(sel)}).length`);
    for (let i = 0; i < n; i++) {
      errors.length = 0;
      const label = await ev(
        `(document.querySelectorAll(${JSON.stringify(sel)})[${i}]?.innerText||'').replace(/\\n/g,' ').trim().slice(0,34)`);
      await ev(`document.querySelectorAll(${JSON.stringify(sel)})[${i}].click()`).catch(() => {});
      await sleep(1400);
      let h;
      try { h = await ev(HEALTH); } catch (e) { h = { blank: true, crashed: e.message }; }
      const rec = { sel, i, label, ...h, errors: errors.slice(0, 2) };
      results.push(rec);
      console.log(`${h.blank ? 'BLANK ' : '  ok  '} ${String(label).padEnd(34)} kids=${h.rootKids} text=${h.textLen}${errors.length ? '  ERR: ' + errors[0].split('\n')[0].slice(0, 80) : ''}`);
      await reload();
    }
  }

  console.log('\n=== BLANKING CONTROLS ===');
  const bad = results.filter(r => r.blank);
  console.log(bad.length ? JSON.stringify(bad, null, 2) : '(none — no control blanked the window)');
  await client.close();
}

main().catch(e => { console.error('sweep error:', e.message); process.exit(1); });
