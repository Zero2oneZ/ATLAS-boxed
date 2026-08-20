#!/usr/bin/env node
/**
 * cdp_page_text.js — extract title + body text from the shell's browsing tab.
 *
 * Companion to cdp_ctl.js: that tool shoots pixels, this reads text. It
 * attaches to the shell's CDP port and picks the FIRST page target whose URL
 * is NOT the app itself (the external site being browsed), optionally
 * narrowed by a URL substring argument.
 *
 * Usage:
 *   node cdp_page_text.js [url-substring] [max-chars]
 *
 * Env: CDP_PORT (default 9222)
 * Out: JSON {ok, url, title, text, chars} on stdout; {ok:false, error} otherwise.
 */
const CDP = require('/data/Projects/ATLAS/_NIXSTRING_BROWSER/electron/node_modules/chrome-remote-interface');

const PORT = parseInt(process.env.CDP_PORT || '9222', 10);
const needle = (process.argv[2] || '').toLowerCase();
const maxChars = parseInt(process.argv[3] || '6000', 10);
const APP_MARKERS = ['localhost:7000', '127.0.0.1:7000', 'localhost:7999', '127.0.0.1:7999', 'about:blank', 'devtools://'];

(async () => {
  const targets = await CDP.List({ port: PORT });
  const pages = targets.filter(t => t.type === 'page');
  const external = pages.filter(t => !APP_MARKERS.some(m => (t.url || '').startsWith(m) || (t.url || '').includes(m)));
  const target = (needle && external.find(t => (t.url || '').toLowerCase().includes(needle)))
              || external[0]
              || null;
  if (!target) {
    console.log(JSON.stringify({ ok: false, error: 'no external page target' }));
    process.exit(1);
  }
  const client = await CDP({ port: PORT, target });
  const { Runtime } = client;
  await Runtime.enable();
  const { result, exceptionDetails } = await Runtime.evaluate({
    expression: `(() => ({
      url: location.href,
      title: document.title,
      text: (document.body ? document.body.innerText : '').replace(/\\s{2,}/g, ' ').trim().slice(0, ${maxChars})
    }))()`,
    returnByValue: true,
    awaitPromise: true,
  });
  await client.close();
  if (exceptionDetails) {
    console.log(JSON.stringify({ ok: false, error: String(exceptionDetails.text || 'evaluate failed') }));
    process.exit(1);
  }
  console.log(JSON.stringify({ ok: true, url: result.value.url, title: result.value.title, text: result.value.text, chars: result.value.text.length }));
})().catch(e => {
  console.log(JSON.stringify({ ok: false, error: String(e && e.message || e).slice(0, 200) }));
  process.exit(1);
});
