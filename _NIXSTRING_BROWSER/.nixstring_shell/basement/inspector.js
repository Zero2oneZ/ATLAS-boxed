// atlas-browser · inspector panel
// Live streams from main → renderer over IPC:
//   capture.onEvent      → { kind:'req_start'|'req_end'|'req_fail'|'storage', ... }
//   inspector.onEvent    → { stream:'muts'|'console', ... }  (DOM + console)
// We aggregate per view, cap the ring, filter, and render lazy rows.

(() => {
  const atlas = window.atlas; if (!atlas) return;
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];

  const VIEWS = ['captures', 'muts', 'console', 'storage', 'links', 'focus', 'smart'];
  const RING_CAP = 500;
  const rings = { captures: [], muts: [], console: [], storage: [], links: [], focus: [], smart: [] };
  let active = 'captures';
  let paused = false;
  let filter = '';
  let renderTimer = null;

  // ── UI wiring ─────────────────────────────────────────────────────
  document.body.classList.add('insp-closed');          // default: CLOSED — it's a dev tool (Ctrl-J to open)
  atlas.inspector?.setOpen?.(false).catch?.(() => {});

  $$('#insp-tabs .insp-tab').forEach(el => {
    el.addEventListener('click', () => {
      const v = el.dataset.view;
      active = v;
      $$('#insp-tabs .insp-tab').forEach(x => x.classList.toggle('active', x === el));
      $$('.insp-view').forEach(x => x.classList.toggle('active', x.dataset.view === v));
      scheduleRender();
    });
  });

  const elFilter = $('#insp-filter');
  if (elFilter) elFilter.addEventListener('input', (e) => { filter = e.target.value.toLowerCase(); scheduleRender(); });
  const elClear = $('#insp-clear');
  if (elClear) elClear.addEventListener('click', () => { rings[active].length = 0; updateBadges(); scheduleRender(); });
  const elPause = $('#insp-pause');
  if (elPause) elPause.addEventListener('click', (e) => {
    paused = !paused;
    e.target.textContent = paused ? 'resume' : 'pause';
  });
  const elClose = $('#insp-close');
  if (elClose) elClose.addEventListener('click', () => setOpen(false));

  window.addEventListener('keydown', (e) => {
    if (e.ctrlKey && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'j') {
      e.preventDefault();
      setOpen(document.body.classList.contains('insp-closed'));
    }
  });

  function setOpen(open) {
    document.body.classList.toggle('insp-closed', !open);
    atlas.inspector?.setOpen?.(open).catch?.(() => {});
    if (open) scheduleRender();
  }

  // ── ring helpers ──────────────────────────────────────────────────
  function push(stream, item) {
    const r = rings[stream]; if (!r) return;
    r.push(item);
    if (r.length > RING_CAP) r.splice(0, r.length - RING_CAP);
    if (!paused && stream === active) scheduleRender();
    updateBadges();
  }

  const badgeEls = Object.fromEntries(VIEWS.map(v => [v, document.getElementById('b-' + v)]));
  function updateBadges() {
    for (const v of VIEWS) if (badgeEls[v]) badgeEls[v].textContent = rings[v].length;
  }

  // ── render ───────────────────────────────────────────────────────
  function scheduleRender() {
    if (renderTimer) return;
    renderTimer = requestAnimationFrame(() => { renderTimer = null; render(); });
  }

  const RENDERERS = {
    captures(rows) {
      return rows.map(c => `
        <div class="insp-row captures" data-cid="${esc(c.capture_cid || '')}">
          <span class="ts">${fmtTs(c.ts_start || c.ts)}</span>
          <span class="meth">${esc(c.method || '')}</span>
          <span class="stat ${c.status && c.status >= 400 ? 'err' : ''}">${c.status ?? (c.failed ? 'ERR' : '—')}</span>
          <span class="url" title="${esc(c.url || '')}">${esc(c.url || '')}</span>
          <span class="mime">${esc(c.mime || '')}</span>
          <span class="sz">${fmtBytes(c.encoded_size ?? c.size ?? 0)}</span>
          <span class="cid">${(c.capture_cid || '').slice(0, 8)}</span>
        </div>`).join('');
    },
    muts(rows) {
      return rows.map(m => `
        <div class="insp-row muts">
          <span class="ts">${fmtTs(m.ts)}</span>
          <span class="op-${m.op || 'add'}">${esc(m.op || '')}</span>
          <span class="url">${esc(m.node?.sel || m.node?.k || '?')}</span>
          <span class="url">${esc(m.value ? '"' + m.value.slice(0,80) + '"' : '')}</span>
        </div>`).join('');
    },
    console(rows) {
      return rows.map(c => `
        <div class="insp-row console">
          <span class="ts">${fmtTs(c.ts_ms || c.ts)}</span>
          <span class="lvl-${c.level || 'log'}">${esc(c.level || 'log')}</span>
          <span class="url">${esc((c.text || '').slice(0, 500))}</span>
        </div>`).join('');
    },
    storage(rows) {
      return rows.map(s => `
        <div class="insp-row storage">
          <span class="ts">${fmtTs(s.ts)}</span>
          <span class="op-${(s.op || '').includes('remove') ? 'rem' : 'add'}">${esc(s.storage_kind || '')}·${esc(s.op || '')}</span>
          <span class="mime">${esc(s.key || '')}</span>
          <span class="url">${esc((s.new_value_preview || '').slice(0, 200))}</span>
        </div>`).join('');
    },
    links(rows) {
      return rows.map(l => `
        <div class="insp-row links">
          <span class="ts">${fmtTs(l.ts)}</span>
          <span class="url" title="${esc(l.from_url || '')}">${esc(l.from_url || '')}</span>
          <span class="url" title="${esc(l.to_url || '')}">→ ${esc(l.to_url || '')} <span class="mime">${esc((l.anchor_text || '').slice(0,40))}</span></span>
        </div>`).join('');
    },
    focus(rows) {
      return rows.map(c => `
        <div class="insp-row focus" data-cid="${esc(c.capture_cid || '')}">
          <span class="meth">HELD</span>
          <span class="stat">${c.status ?? '—'}</span>
          <span class="url" title="${esc(c.url || '')}">${esc(c.url || '')}</span>
          <span class="cid">${(c.capture_cid || '').slice(0, 12)}</span>
        </div>`).join('');
    },
    smart(rows) {
      return rows.map(s => `
        <div class="insp-row smart" data-url="${esc(s.url || '')}">
          <span class="ts">${fmtTs(s.ts)}</span>
          <span class="meth">${esc(s.chunk_type || '')}</span>
          <span class="stat">${(s.score || 0).toFixed(3)}</span>
          <span class="url" title="${esc(s.text || '')}">${esc((s.text || '').slice(0, 120))}</span>
          <span class="mime">${esc(s.title || '').slice(0, 40)}</span>
        </div>`).join('');
    },
  };

  function render() {
    const view = $(`.insp-view[data-view="${active}"]`); if (!view) return;
    let rows = rings[active] || [];
    if (filter) rows = rows.filter(r => matches(r, filter));
    const html = RENDERERS[active](rows.slice().reverse()); // newest on top
    view.innerHTML = html || `<div class="insp-empty">(no ${active} yet)</div>`;
  }

  function matches(obj, q) {
    // deep-ish string search across an object
    let s = '';
    try { s = JSON.stringify(obj); } catch { s = String(obj); }
    return s.toLowerCase().includes(q);
  }

  // ── plumbing ─────────────────────────────────────────────────────
  atlas.capture?.onEvent?.((ev) => {
    // capture stream sends: req_start / resp_head / req_end / req_fail / storage
    if (ev.kind === 'req_end') {
      // Enrich by querying the manifest — cheap, single row
      atlas.capture.query({ tab_id: ev.tab_id, limit: 1 })
        .then(r => {
          const row = (r?.captures || []).find(c => c.capture_cid === ev.capture_cid);
          if (row) push('captures', row);
        }).catch(() => {
          // Fallback: minimal row from the event
          push('captures', { capture_cid: ev.capture_cid, status: ev.status,
                             method: '?', url: '', mime: '', encoded_size: ev.size,
                             ts_start: Date.now() });
        });
    } else if (ev.kind === 'req_fail') {
      push('captures', { capture_cid: '', failed: true, status: 'ERR',
                         method: '?', url: '', mime: '', encoded_size: 0, ts_start: Date.now() });
    } else if (ev.kind === 'storage') {
      push('storage', ev);
    }
  });

  atlas.inspector?.onEvent?.((ev) => {
    if (ev.stream === 'muts')    for (const m of (ev.batch || [])) push('muts', { ...m, ts: ev.ts });
    else if (ev.stream === 'console') push('console', ev);
  });

  // Load current focus pool + recent links on demand when those tabs open.
  // Only poll while the inspector is actually open (avoids wasted IPC when closed).
  setInterval(() => {
    if (document.body.classList.contains('insp-closed')) return;
    if (active === 'focus') {
      atlas.capture?.query?.({ held: true, limit: 100 })?.then?.(r => {
        rings.focus = r?.captures || []; updateBadges(); scheduleRender();
      })?.catch?.(() => {});
    } else if (active === 'links') {
      atlas.link?.graph?.({ limit: 200 })?.then?.(r => {
        rings.links = r?.edges || []; updateBadges(); scheduleRender();
      })?.catch?.(() => {});
    }
  }, 2500);

  // Click on a captures row → hold it into focus
  const elBody = $('#insp-body');
  if (elBody) elBody.addEventListener('click', async (e) => {
    const row = e.target.closest('.insp-row.captures');
    if (!row || !row.dataset.cid) return;
    await atlas.capture.hold(row.dataset.cid).catch(() => {});
    row.style.background = 'oklch(30% 0.05 296)';
  });

  // ── Smart view: semantic search ──────────────────────────────────
  const smartSearchInput = document.createElement('input');
  smartSearchInput.type = 'text';
  smartSearchInput.placeholder = 'semantic search across all tabs…';
  smartSearchInput.id = 'insp-smart-search';
  smartSearchInput.style.cssText = 'width:100%;padding:6px 10px;margin-bottom:6px;background:var(--bg2);color:var(--fg);border:1px solid var(--line);border-radius:6px;outline:none;font:inherit;';
  const smartView = $('.insp-view[data-view="smart"]');
  if (smartView) {
    smartView.appendChild(smartSearchInput);
    smartSearchInput.addEventListener('keydown', async (e) => {
      if (e.key !== 'Enter') return;
      const q = e.target.value.trim(); if (!q) return;
      smartSearchInput.disabled = true;
      try {
        const r = await atlas.smart.query(q, { top_k: 10 });
        if (r.ok) {
          rings.smart = r.results || [];
          updateBadges();
          scheduleRender();
        }
      } catch (err) {
        rings.smart = [{ text: 'Query failed: ' + (err.message || String(err)), chunk_type: 'error', score: 0, ts: Date.now() }];
        updateBadges(); scheduleRender();
      }
      smartSearchInput.disabled = false;
    });
  }

  // Initial render
  scheduleRender();

  // ── ergonomics ───────────────────────────────────────────────────
  function fmtTs(ts) {
    if (!ts) return '';
    const d = new Date(ts);
    return `${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}:${String(d.getSeconds()).padStart(2,'0')}`;
  }
  function fmtBytes(n) {
    if (!n) return '0';
    if (n < 1024) return n + 'B';
    if (n < 1024*1024) return (n/1024).toFixed(1) + 'K';
    return (n/1024/1024).toFixed(1) + 'M';
  }
  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, c =>
      ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[c]));
  }
})();
