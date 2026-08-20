#!/usr/bin/env node
/**
 * cdp_ctl.js — small CDP remote control for the nixstring shell window.
 *
 * Companion to yabs_bridge_daemon.js: that daemon *records* a session into
 * sqlite; this is a one-shot command so an agent (or a human) can inspect and
 * drive the live window without holding a session open.
 *
 * Requires main.js to have opened the CDP port (remote-debugging-port, 9222).
 *
 * Usage:
 *   node cdp_ctl.js shot <out.png>        screenshot the window
 *   node cdp_ctl.js eval '<js expr>'      evaluate in the page, print JSON
 *   node cdp_ctl.js text '<selector>'     innerText of first match
 *   node cdp_ctl.js click '<selector>'    click first match
 *   node cdp_ctl.js errors                console errors captured over 3s
 *   node cdp_ctl.js reload                hard reload (ignore cache)
 *
 * Environment:
 *   CDP_PORT — DevTools port (default 9222)
 */
const CDP = require('chrome-remote-interface');
const fs = require('fs');

const PORT = parseInt(process.env.CDP_PORT || '9222', 10);
const [, , cmd, arg] = process.argv;

async function main() {
  const client = await CDP({ port: PORT });
  const { Page, Runtime, DOM, Input } = client;
  await Promise.all([Page.enable(), Runtime.enable(), DOM.enable()]);

  const evaluate = async (expr) => {
    const { result, exceptionDetails } = await Runtime.evaluate({
      expression: expr,
      returnByValue: true,
      awaitPromise: true,
    });
    if (exceptionDetails) {
      throw new Error(exceptionDetails.text + ' ' + (exceptionDetails.exception?.description || ''));
    }
    return result.value;
  };

  switch (cmd) {
    case 'shot': {
      const out = arg || '/tmp/shell.png';
      const { data } = await Page.captureScreenshot({ format: 'png' });
      fs.writeFileSync(out, Buffer.from(data, 'base64'));
      console.log(JSON.stringify({ ok: true, path: out, bytes: fs.statSync(out).size }));
      break;
    }
    case 'eval': {
      console.log(JSON.stringify(await evaluate(arg), null, 2));
      break;
    }
    case 'text': {
      const v = await evaluate(
        `(() => { const e = document.querySelector(${JSON.stringify(arg)});
                  return e ? e.innerText : null; })()`);
      console.log(v === null ? '(no match)' : v);
      break;
    }
    case 'click': {
      // Click via the real input pipeline (not el.click()) so React synthetic
      // handlers and any pointer-capture logic behave as they do for a human.
      const box = await evaluate(
        `(() => { const e = document.querySelector(${JSON.stringify(arg)});
                  if (!e) return null;
                  e.scrollIntoView({block:'center'});
                  const r = e.getBoundingClientRect();
                  return { x: r.left + r.width/2, y: r.top + r.height/2,
                           label: (e.innerText||'').slice(0,60) }; })()`);
      if (!box) { console.log(JSON.stringify({ ok: false, error: 'no match for ' + arg })); break; }
      for (const type of ['mousePressed', 'mouseReleased']) {
        await Input.dispatchMouseEvent({
          type, x: box.x, y: box.y, button: 'left', clickCount: 1,
        });
      }
      console.log(JSON.stringify({ ok: true, clicked: arg, at: box }));
      break;
    }
    case 'errors': {
      const errs = [];
      Runtime.consoleAPICalled(({ type, args }) => {
        if (type === 'error' || type === 'warning') {
          errs.push(type + ': ' + args.map(a => a.value ?? a.description ?? a.type).join(' '));
        }
      });
      Runtime.exceptionThrown(({ exceptionDetails }) => {
        errs.push('EXCEPTION: ' + (exceptionDetails.exception?.description || exceptionDetails.text));
      });
      await new Promise(r => setTimeout(r, 3000));
      console.log(JSON.stringify({ ok: true, count: errs.length, errors: errs }, null, 2));
      break;
    }
    case 'reload': {
      await Page.reload({ ignoreCache: true });
      await new Promise(r => setTimeout(r, 4000));
      console.log(JSON.stringify({ ok: true, url: await evaluate('location.href') }));
      break;
    }
    default:
      console.log('commands: shot <out.png> | eval <js> | text <sel> | click <sel> | errors | reload');
  }
  await client.close();
}

main().catch(e => { console.error('cdp_ctl error:', e.message); process.exit(1); });
