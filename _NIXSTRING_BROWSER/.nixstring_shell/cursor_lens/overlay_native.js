// cursor_lens/overlay_native.js — bridge for the native overlay WebContentsView.
//
// This page runs inside a transparent WebContentsView that floats above the
// browser tabs.  It replaces document.elementsFromPoint with a synchronous proxy
// over the last DOM stack sampled from the active tab via IPC, then loads the
// shared overlay.js logic unchanged.

(() => {
  'use strict';

  if (!window.cursorNative) {
    console.warn('[cursor_lens_native] not running in native overlay; overlay.js will use DOM-only mode.');
    return;
  }

  window.__CURSOR_LENS_NATIVE = true;

  let stack = [];
  let rawStack = [];
  let lastX = 0;
  let lastY = 0;
  let pending = false;
  let frameTimer = null;

  function apiPost(path, body) {
    return fetch('http://127.0.0.1:7000' + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    }).then(r => r.json()).catch(e => ({ ok: false, error: e.message }));
  }

  function postFrame() {
    if (!rawStack.length) return;
    const body = {
      cx: lastX,
      cy: lastY,
      stack: rawStack,
      url: location.href,
    };
    apiPost('/api/cursor/lens/frame', body);
  }

  function scheduleFrame() {
    if (frameTimer) return;
    frameTimer = setTimeout(() => {
      frameTimer = null;
      postFrame();
    }, 250);
  }

  function makeProxy(item) {
    return {
      tagName: (item.tag || 'div').toUpperCase(),
      nodeType: 1,
      id: item.attrs?.id || '',
      className: item.attrs?.class || '',
      classList: {
        contains: (c) => (item.attrs?.class || '').split(/\s+/).includes(c),
        item: (i) => (item.attrs?.class || '').split(/\s+/)[i] || '',
      },
      getAttribute(name) {
        const attrs = item.attrs || {};
        if (name === 'href') return attrs.href || null;
        if (name === 'src') return attrs.src || null;
        if (name === 'alt') return attrs.alt || null;
        if (name === 'title') return attrs.title || null;
        if (name === 'aria-label') return attrs['aria-label'] || null;
        if (name === 'contenteditable') return attrs.contenteditable || null;
        return attrs[name] || null;
      },
      hasAttribute(name) {
        return this.getAttribute(name) !== null;
      },
      get textContent() { return item.text || ''; },
      getBoundingClientRect() {
        const r = item.rect || { x: 0, y: 0, w: 0, h: 0 };
        return { x: r.x, y: r.y, width: r.w, height: r.h, top: r.y, left: r.x, bottom: r.y + r.h, right: r.x + r.w };
      },
      closest(sel) {
        // Native overlay has no real DOM ancestry; approximate via selector match.
        if (!sel) return null;
        const parts = sel.split(/[\s>+~]+/).filter(Boolean);
        const last = parts[parts.length - 1] || sel;
        const hit = stack.find((it) => selectorMatches(it, last));
        return hit ? makeProxy(hit) : null;
      },
    };
  }

  function selectorMatches(item, sel) {
    const tag = (item.tag || '').toLowerCase();
    const id = item.attrs?.id || '';
    const cls = item.attrs?.class || '';
    if (sel.startsWith('#')) return id === sel.slice(1);
    if (sel.startsWith('.')) {
      const want = sel.slice(1).split('.').filter(Boolean);
      const have = cls.split(/\s+/).filter(Boolean);
      return want.every((w) => have.includes(w));
    }
    return tag === sel.toLowerCase();
  }

  async function refreshStack(x, y) {
    if (pending) return;
    pending = true;
    try {
      const r = await window.cursorNative.stack(x, y);
      if (r?.ok && Array.isArray(r.stack)) {
        rawStack = r.stack.filter((it) => it.tag !== 'html' && it.tag !== 'body');
        stack = rawStack.map(makeProxy);
      }
    } catch (e) {
      console.warn('[cursor_lens_native] stack failed:', e.message || e);
    } finally {
      pending = false;
    }
  }

  // Replace elementsFromPoint so the shared overlay.js reads our captured stack.
  const nativeEFP = document.elementsFromPoint.bind(document);
  document.elementsFromPoint = function (x, y) {
    lastX = x; lastY = y;
    // If the stack is stale or empty, fall back to the native empty-page result.
    if (!stack.length) return nativeEFP(x, y);
    // Filter out our own overlay elements (none exist in this isolated page).
    return stack.slice();
  };

  document.addEventListener('mousemove', (e) => {
    lastX = e.clientX;
    lastY = e.clientY;
    if (window.__cursorLensActive) scheduleFrame();
  }, { passive: true });

  // Throttled background refresh while the overlay may be active.
  setInterval(() => {
    if (window.__cursorLensActive || document.body?.classList.contains('atlas-mouse-active')) {
      refreshStack(lastX, lastY);
    }
  }, 120);

  window.addEventListener('message', (e) => {
    if (e.data && e.data.type === 'cursor:refresh-stack') {
      refreshStack(e.data.x, e.data.y);
    }
  });

  window.cursorNative.onShow(() => {
    document.body.classList.add('atlas-mouse-active');
    window.__cursorLensActive = true;
  });

  window.cursorNative.onHide(() => {
    document.body.classList.remove('atlas-mouse-active');
    window.__cursorLensActive = false;
  });

  // Capture every executed edge into the twin session + workbench when relevant.
  window.__cursorLensOnExecute = (edge, ctx, result) => {
    const frameBody = {
      cx: lastX,
      cy: lastY,
      stack: rawStack,
      url: ctx.url || location.href,
      active_edge: { key: edge.key, label: edge.label, verb: edge.verb, describe: edge.describe },
      action: { verb: edge.verb, key: edge.key, ok: result?.ok },
    };
    apiPost('/api/cursor/lens/frame', frameBody);

    if (edge.key === 'dom' || edge.key === 'style' || edge.key === 'label' || edge.key === 'znix' || edge.key === 'box_element') {
      const target = rawStack[0];
      if (target) {
        apiPost('/api/cursor/lens/workbench/node', {
          label: edge.label || edge.key,
          stack: rawStack,
          box: ctx.box,
          url: ctx.url || location.href,
          edit_history: [{ verb: edge.verb, key: edge.key, ts: Date.now() }],
        });
      }
    }
  };

  // Trusted eval proxy into the active browser tab.
  window.__cursorLensEval = async (expr, await_promise = true) => {
    try {
      return await window.cursorNative.eval(expr, await_promise);
    } catch (e) {
      return { ok: false, error: String(e && e.message || e) };
    }
  };

  // Lightweight DOM watcher: poll a selector and emit change snapshots.
  const _watchers = new Map();
  window.__cursorLensWatchStart = (watch_id, selector) => {
    if (_watchers.has(watch_id)) return;
    const sel = JSON.stringify(selector || '');
    const expr = `(function() {
      try {
        const el = document.querySelector(${sel});
        if (!el) return null;
        return {
          text: (el.innerText || '').slice(0, 5000),
          childCount: el.childElementCount,
          htmlHash: Array.from(el.children).slice(0, 20).map(c => c.tagName + (c.id || '')).join('|')
        };
      } catch (e) { return { error: String(e && e.message || e) }; }
    })()`;
    let last = null;
    const tick = async () => {
      if (!_watchers.has(watch_id)) return;
      const r = await window.__cursorLensEval(expr, true);
      const snap = r?.ok ? r.result : null;
      if (snap && JSON.stringify(snap) !== JSON.stringify(last)) {
        last = snap;
        apiPost('/api/cursor/lens/monitor', { action: 'change', watch_id, snapshot: snap });
      }
    };
    const timer = setInterval(tick, 1200);
    _watchers.set(watch_id, { selector, timer });
    tick();
  };
  window.__cursorLensWatchStop = (watch_id) => {
    const w = _watchers.get(watch_id);
    if (w) { clearInterval(w.timer); _watchers.delete(watch_id); }
  };
  window.__cursorLensWatchList = () => Array.from(_watchers.keys());

  // DEBUG: tint the overlay red for 4s on load so the user can verify z-order.
  window.addEventListener('load', () => {
    document.body.classList.add('debug-tint');
    setTimeout(() => document.body.classList.remove('debug-tint'), 4000);
    refreshStack(Math.round(window.innerWidth / 2), Math.round(window.innerHeight / 2));
  });
})();
