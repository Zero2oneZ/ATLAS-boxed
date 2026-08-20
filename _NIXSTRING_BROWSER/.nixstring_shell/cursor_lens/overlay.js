// cursor_lens/overlay.js v5 — Maya hotbox + Power Glove for the web.
//
// TWO entry points, two modes:
//   ctrl+space  → HOTBOX (utility layer) — radial menu of valid actions
//   alt-hold    → POWER GLOVE (creative layer) — bidirectional AI communication
//
// Hotbox (ctrl+space):
//   hold ctrl+space        → level-1 ring of valid actions
//   move mouse             → highlight nearest wedge
//   wheel                  → cycle wedges
//   click center hub       → toggle level-2 modifier stack / design primitives
//   drag wedge downward    → execute pullback action (tab/chat/project/tray)
//   release ctrl+space     → execute highlighted action
//   level-2 search         → slide-out shelf, pre-prompted by mouse context
//
// Power Glove (alt-hold):
//   hold alt               → ARMED — particles collapse to cursor (atomic animation)
//   move mouse while armed → COLLECTING — shadow collects designs/fonts/functionality
//   left-drag while armed  → DRAWING — rectangle for text-to-image render
//   right-drag while armed → WIREFRAME — layer wireframe text output
//   dwell 2s while armed   → CONTEXT_MENU — workflow suggestions from collected context
//   release alt            → EXECUTE — run suggested workflow or inject render
//   double-alt             → TUTORIAL — persistent streaming guidance

(() => {
  'use strict';

  const NATIVE = !!window.cursorNative;
  const API = window.__ATLAS_BROWSER?.api
    ? window.__ATLAS_BROWSER.api.replace(/:7805\/?$/, '') + ':7000'
    : 'http://127.0.0.1:7000';

  const state = {
    active: false,
    menuOpen: false,
    level: 1,
    mouse: { x: 0, y: 0 },
    menu: { x: 0, y: 0, scale: 0 },
    edges: [],
    level2: [],
    pullback: [],
    tools: [],
    targets: [],
    activeTool: null,
    selectedIndex: 0,
    selectedRing: 'targets', // 'targets' | 'tools' | 'level1' | 'level2' | 'pullback'
    drag: null,
    dragMode: 'left', // 'left' | 'right'
    paint: [],
    strokes: [],
    particles: [],
    shelf: { open: false, query: '', results: [], kind: 'all' },
    lastTarget: null,
    lastFetch: 0,
    toolPreview: { color: '#ff6b6b', r: 10 },
    // Power Glove mode (2026-08-03)
    glove: {
      active: false,       // alt is held
      armed: false,        // ARMED state
      collecting: false,   // COLLECTING state
      drawing: false,      // DRAWING state
      wireframe: false,    // WIREFRAME state
      tutorial: false,     // TUTORIAL state
      dragBox: null,       // {x,y,w,h} of current drag
      contextEvents: [],   // collection events from backend
      lastAlt: 0,          // timestamp of last alt press (for double-alt detection)
    },
  };

  // Push tool color to the Three.js background layer if present.
  function syncThreeColor(hex) {
    if (typeof window.__cursorLensSetColor === 'function') {
      try { window.__cursorLensSetColor(hex); } catch (e) {}
    }
  }

  let canvas, ctx, overlay, shelfEl;
  let rafId = null;

  // ── helpers ──────────────────────────────────────────────────────────────
  function post(path, body) {
    return fetch(API + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    }).then(r => r.json()).catch(e => ({ ok: false, error: e.message }));
  }

  function activeProjectId() {
    try {
      return window.__ATLAS_ACTIVE_PROJECT__ || null;
    } catch (e) { return null; }
  }

  function sayShit() {
    try {
      if (window.speechSynthesis) {
        const u = new SpeechSynthesisUtterance('shit');
        u.rate = 1.4; u.pitch = 0.65; u.volume = 0.5;
        window.speechSynthesis.speak(u);
      }
    } catch (e) { /* ignore */ }
  }

  function playFire() {
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      const c = new Ctx();
      const o = c.createOscillator();
      const g = c.createGain();
      o.type = 'sawtooth';
      o.frequency.setValueAtTime(220, c.currentTime);
      o.frequency.exponentialRampToValueAtTime(55, c.currentTime + 0.18);
      g.gain.setValueAtTime(0.08, c.currentTime);
      g.gain.exponentialRampToValueAtTime(0.001, c.currentTime + 0.22);
      o.connect(g); g.connect(c.destination);
      o.start(); o.stop(c.currentTime + 0.22);
    } catch (e) { /* ignore */ }
  }

  function fireParticles(x, y, color) {
    for (let i = 0; i < 20; i++) {
      const a = Math.random() * Math.PI * 2;
      const v = 2 + Math.random() * 7;
      state.particles.push({ x, y, vx: Math.cos(a) * v, vy: Math.sin(a) * v, life: 1, color: color || '#00ffcc' });
    }
  }

  function rect(x1, y1, x2, y2) {
    return { x: Math.min(x1, x2), y: Math.min(y1, y2), w: Math.abs(x2 - x1), h: Math.abs(y2 - y1) };
  }

  // ── overlay DOM ──────────────────────────────────────────────────────────
  function ensureOverlay() {
    if (overlay) return;
    overlay = document.createElement('div');
    overlay.id = 'atlas-cursor-overlay';
    overlay.innerHTML = '<canvas id="atlas-cursor-canvas"></canvas><div id="atlas-cursor-shelf"></div>';
    document.body.appendChild(overlay);
    canvas = overlay.querySelector('#atlas-cursor-canvas');
    shelfEl = overlay.querySelector('#atlas-cursor-shelf');
    ctx = canvas.getContext('2d');
    resize();
    window.addEventListener('resize', resize);
    canvas.addEventListener('contextmenu', e => e.preventDefault());
  }

  function resize() {
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
  }

  function setOverlayPointerEvents(on) {
    if (!overlay) return;
    overlay.classList.toggle('active', on);
    overlay.style.pointerEvents = on ? 'auto' : 'none';
    if (NATIVE) {
      try { window.cursorNative.setPointerEvents(on); } catch (e) { /* ignore */ }
    }
  }

  // ── target inspection ─────────────────────────────────────────────────
  function inspectTarget(x, y) {
    const els = document.elementsFromPoint(x, y) || [];
    for (const el of els) {
      if (el.closest('#atlas-cursor-overlay')) continue;
      const tag = el.tagName.toLowerCase();
      const attrs = {};
      for (const a of ['id', 'class', 'href', 'src', 'alt', 'title', 'contenteditable']) {
        if (el.hasAttribute(a)) attrs[a] = el.getAttribute(a);
      }
      const id = attrs.id ? `#${attrs.id}` : '';
      const cls = (attrs.class || '').split(/\s+/).filter(Boolean);
      const selector = `${tag}${id}${cls.map(c => `.${c}`).join('')}`.slice(0, 200);
      return { tag, attrs, selector, text: (el.textContent || '').slice(0, 400) };
    }
    return null;
  }

  function regionText(box) {
    const found = new Set();
    const step = Math.max(6, Math.min(box.w, box.h) / 8);
    for (let x = box.x; x <= box.x + box.w; x += step) {
      for (let y = box.y; y <= box.y + box.h; y += step) {
        const els = document.elementsFromPoint(x, y) || [];
        for (const el of els) {
          if (el.closest('#atlas-cursor-overlay')) continue;
          found.add(el);
        }
      }
    }
    return Array.from(new Set(Array.from(found).map(e => (e.textContent || '').trim()).filter(Boolean))).join('\n');
  }

  function buildContext(extra = {}) {
    return {
      tenant: 'main',
      level: state.level,
      cx: state.mouse.x,
      cy: state.mouse.y,
      target: state.lastTarget,
      box: state.drag ? rect(state.drag.x1, state.drag.y1, state.drag.x2, state.drag.y2) : null,
      text: extra.text || '',
      url: location.href,
      active_tool: state.activeTool ? state.activeTool.key : null,
      project_id: (typeof window !== 'undefined' && window.__ATLAS_ACTIVE_PROJECT__) || null,
      context: (typeof window !== 'undefined' && ((window.__ATLAS_CONTEXT && window.__ATLAS_CONTEXT.gateway) || window.__ATLAS_ACTIVE_GATEWAY)) || '',
      ...extra,
    };
  }

  async function fetchActions(ctx) {
    const now = Date.now();
    if (now - state.lastFetch < 150) return;
    state.lastFetch = now;
    const r = await post('/api/cursor/lens/overlay', ctx);
    if (r.ok) {
      state.edges = r.edges || [];
      // P3 idle-inference merge (2026-08-17): top-2 predictions precomputed
      // while the user was idle — the menu is instant on open, never computed
      // on demand. Only merged when fresh (<10min) and for the current gateway.
      try {
        const s = window.__ATLAS_SUGGESTIONS;
        if (s && (s.items || []).length && s.gateway === (ctx.context || '') && (Date.now() - s.ts) < 10 * 60 * 1000) {
          const preds = s.items.slice(0, 2).map(i => ({ ...i, predicted: true }));
          const seen = new Set(preds.map(p => p.key));
          state.edges = [...preds, ...state.edges.filter(e => !seen.has(e.key))];
        }
      } catch {}
      state.level2 = (r.menu && r.menu.level2) || [];
      state.pullback = (r.menu && r.menu.pullback) || [];
      state.tools = (r.menu && r.menu.tools) || [];
      state.targets = (r.menu && r.menu.targets) || [];
      state.activeTool = r.active_tool || state.tools[0] || null;
      state.toolPreview.color = (state.activeTool && state.activeTool.color) || '#00ffcc';
      syncThreeColor(state.toolPreview.color);
      state.selectedIndex = 0;
      state.selectedRing = 'targets';
    }
  }

  // ── selection geometry ─────────────────────────────────────────────────
  function activeRing() {
    if (state.selectedRing === 'tools') return state.tools;
    if (state.selectedRing === 'targets') return state.targets;
    if (state.selectedRing === 'level2') return state.level2;
    if (state.selectedRing === 'pullback') return state.pullback;
    return state.edges;
  }

  function selectedEdge() {
    const ring = activeRing();
    return ring[state.selectedIndex] || ring[0] || null;
  }

  function updateSelection() {
    const mx = state.mouse.x, my = state.mouse.y;
    const cx = state.menu.x, cy = state.menu.y;
    const dist = Math.hypot(mx - cx, my - cy);

    // Pullback ring is below center; if mouse is low enough, select there.
    if (my - cy > 48 && state.pullback.length && dist < 120) {
      state.selectedRing = 'pullback';
      state.selectedIndex = _nearestWedge(mx, my, cx, cy + 18, state.pullback, Math.PI / 2);
      return;
    }

    // Inner tool ring when close to center.
    if (dist < 45 && state.tools.length) {
      state.selectedRing = 'tools';
      state.selectedIndex = _nearestWedge(mx, my, cx, cy, state.tools, -Math.PI / 2);
      return;
    }

    // Default: outer target ring.
    if (state.targets.length) {
      state.selectedRing = 'targets';
      state.selectedIndex = _nearestWedge(mx, my, cx, cy, state.targets, -Math.PI / 2);
    } else {
      // Fallback to legacy rings if no targets rendered.
      const ringName = state.level === 2 ? 'level2' : 'level1';
      state.selectedRing = ringName;
      state.selectedIndex = _nearestWedge(mx, my, cx, cy, state.selectedRing === 'level2' ? state.level2 : state.edges, -Math.PI / 2);
    }
  }

  function _nearestWedge(mx, my, cx, cy, edges, offsetAngle) {
    const count = edges.length || 1;
    const dx = mx - cx, dy = my - cy;
    const angle = Math.atan2(dy, dx);
    let best = 0, bestDiff = Infinity;
    for (let i = 0; i < count; i++) {
      const a = offsetAngle + (2 * Math.PI * i) / count;
      let diff = Math.abs(((angle - a + Math.PI) % (2 * Math.PI)) - Math.PI);
      if (diff < bestDiff) { bestDiff = diff; best = i; }
    }
    return best;
  }

  function isCenterHit(x, y) {
    return Math.hypot(x - state.menu.x, y - state.menu.y) < 22;
  }

  // ── input ──────────────────────────────────────────────────────────────
  async function rotateTool(direction) {
    const r = await post('/api/cursor/lens/tool', { direction });
    if (r.ok) {
      state.activeTool = r.tool;
      state.toolPreview.color = (r.tool && r.tool.color) || '#00ffcc';
      syncThreeColor(state.toolPreview.color);
      fireParticles(state.mouse.x, state.mouse.y, state.toolPreview.color);
    }
  }

  function onWheel(e) {
    if (!state.menuOpen) return;
    e.preventDefault();
    // Middle-mouse wheel (or any wheel while menu is open) rotates the active Tier-1 tool.
    // Aim selects the Tier-2 target.
    const dir = e.deltaY > 0 ? 1 : -1;
    rotateTool(dir);
  }

  // ── actions ────────────────────────────────────────────────────────────
  async function executeSelected() {
    // Tool ring selection: middle-click or center-hover + release sets the active tool.
    if (state.selectedRing === 'tools') {
      const tool = selectedEdge();
      if (tool) {
        const r = await post('/api/cursor/lens/tool', { key: tool.key });
        if (r.ok) {
          state.activeTool = r.tool || tool;
          state.toolPreview.color = state.activeTool.color || '#00ffcc';
          syncThreeColor(state.toolPreview.color);
          fireParticles(state.mouse.x, state.mouse.y, state.activeTool.color);
        }
      }
      return;
    }

    const target = selectedEdge();
    const tool = state.activeTool || state.tools[0];
    if (!tool) return;

    const ctx = buildContext({
      text: state.lastTarget?.text || (state.drag ? regionText(rect(state.drag.x1, state.drag.y1, state.drag.x2, state.drag.y2)) : ''),
    });

    let r;
    // Legacy single-edge execution still works for level1/level2 rings.
    if (state.selectedRing === 'level1' || state.selectedRing === 'level2') {
      const edge = target;
      if (!edge) return;
      const payload = { ...edge.payload, target: ctx.target, box: ctx.box, text: ctx.text, url: ctx.url };
      if (edge.verb === 'mouse.ingest') r = await post('/api/cursor/lens/ingest', payload);
      else if (edge.verb === 'mouse.command') r = await post('/api/cursor/lens/command', payload);
      else if (edge.verb === 'mouse.search') { openShelf(payload.query || ctx.text); return; }
      else if (edge.verb === 'mouse.primitive') { openShelf(payload.kind || 'all', payload.query || ctx.text); return; }
      else if (edge.verb === 'mouse.pen') {
        if (NATIVE) { try { window.cursorNative.setPenMode(true, { color: '#00ffcc', width: 2 }); } catch (e) {} }
        return;
      }
      else if (edge.suggest) {
        // Adjacency/prediction descriptor execution (P1-P5). do:gateway and
        // do:open_tab ride the app event bus; do:verb fires the dag runner
        // with the hovered element's src as input_image.
        const sg = edge.suggest;
        if (sg.do === 'gateway') { window.dispatchEvent(new CustomEvent('atlas:gateway', { detail: { id: sg.id } })); r = { ok: true }; }
        else if (sg.do === 'open_tab') { window.dispatchEvent(new CustomEvent('atlas:open-tab', { detail: { url: sg.url, title: sg.title } })); r = { ok: true }; }
        else if (sg.do === 'event') { window.dispatchEvent(new CustomEvent(sg.name, { detail: sg.detail || {} })); r = { ok: true }; }
        else if (sg.do === 'verb') {
          const src = (ctx.target && ctx.target.attrs && (ctx.target.attrs.src || ctx.target.attrs['data-src'])) || '';
          const body = { verb: sg.verb, ...(sg.payload || {}) };
          if (src && !body.input_image) body.input_image = src;
          if (!body.prompt && ctx.text) body.prompt = ctx.text;
          r = await post('/api/nixflix/run', body);
        } else r = { ok: true, note: `suggest ${sg.do} unknown` };
      }
      else r = { ok: true, note: `${edge.verb} not wired yet` };
    } else {
      // New tool × target resolver.
      const body = {
        tool: tool.key,
        target_key: target ? target.key : null,
        target: ctx.target,
        box: ctx.box,
        text: ctx.text,
        url: ctx.url,
        stack: ctx.stack,
        project_id: activeProjectId(),
      };
      r = await post('/api/cursor/lens/act', body);
    }

    if (r?.ok) {
      // P5 flywheel (2026-08-17): an executed suggestion is an accept — the
      // signal that trains the ranker. Logged with adjacent/predicted flags.
      try {
        const ek = target && target.key;
        if (ek) fetch('/api/atlas/trace', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ kind: 'suggest.accept', detail: { key: ek, adjacent: !!target.adjacent, predicted: !!target.predicted } }) });
      } catch {}
      fireParticles(state.mouse.x, state.mouse.y, (target || tool).color);
      playFire();
      sayShit();
      // Start native DOM watcher for monitor targets.
      if (target?.key === 'monitor' && r.watch_id && typeof window.__cursorLensWatchStart === 'function') {
        const selector = (ctx.target && ctx.target.selector) || '';
        window.__cursorLensWatchStart(r.watch_id, selector);
      }
    }
    if (typeof window.__cursorLensOnExecute === 'function') {
      try { window.__cursorLensOnExecute({ tool: tool.key, target: target?.key }, ctx, r); } catch (e) { console.warn('[cursor_lens] execute hook error', e); }
    }
    console.log('[cursor_lens]', tool.key, target?.key, r);
    return r;
  }

  function openMenu() {
    ensureOverlay();
    state.active = true;
    state.menuOpen = true;
    state.level = 1;
    state.menu.x = state.mouse.x;
    state.menu.y = state.mouse.y;
    state.menu.scale = 0;
    state.shelf.open = false;
    setOverlayPointerEvents(true);
    if (!rafId) loop();
    const ctx = buildContext();
    fetchActions(ctx);
  }

  function closeMenu(execute = false) {
    if (execute) executeSelected();
    state.menuOpen = false;
    state.menu.scale = 0;
    state.selectedRing = state.targets.length ? 'targets' : 'level1';
    if (!state.shelf.open && !state.paint.length) {
      state.active = false;
      setOverlayPointerEvents(false);
    }
  }

  function toggleLevel() {
    state.level = state.level === 1 ? 2 : 1;
    state.selectedIndex = 0;
    state.selectedRing = state.level === 2 ? 'level2' : 'level1';
  }

  // ── search shelf ───────────────────────────────────────────────────────
  async function openShelf(kind = 'all', query = '') {
    state.shelf.open = true;
    state.shelf.kind = kind;
    state.shelf.query = query;
    const ctx = buildContext();
    const r = await post('/api/cursor/lens/search', {
      kind, query,
      text: ctx.text,
      target: ctx.target,
      limit: 12,
    });
    state.shelf.results = r.sections || r.items || r.icons || [];
    renderShelf();
  }

  function renderShelf() {
    if (!shelfEl) return;
    if (!state.shelf.open) {
      shelfEl.innerHTML = '';
      return;
    }
    const sections = Array.isArray(state.shelf.results)
      ? (state.shelf.results[0]?.items ? state.shelf.results : [{ kind: state.shelf.kind, items: state.shelf.results }])
      : [];
    const html = [`<div class="shelf-head">🔍 ${state.shelf.query || state.shelf.kind}</div>`];
    for (const sec of sections) {
      html.push(`<div class="shelf-section">${sec.kind}</div>`);
      for (const item of (sec.items || []).slice(0, 8)) {
        const thumb = item.thumb || item.thumbnail_url || item.icon_url || item.url || '';
        const title = item.title || item.term || item.name || 'item';
        html.push(`<div class="shelf-item" data-url="${thumb || item.url || ''}">${thumb ? `<img src="${thumb}" loading="lazy">` : ''}<span>${title}</span></div>`);
      }
    }
    shelfEl.innerHTML = html.join('');
    shelfEl.querySelectorAll('.shelf-item').forEach(el => {
      el.addEventListener('click', () => {
        const url = el.dataset.url;
        if (url) console.log('[shelf pick]', url);
      });
    });
  }

  // ── rendering ───────────────────────────────────────────────────────────
  function loop() {
    rafId = requestAnimationFrame(loop);
    draw();
  }

  function draw() {
    const W = canvas.width, H = canvas.height;
    ctx.clearRect(0, 0, W, H);
    if (!state.active) return;

    // paint regions
    for (let i = state.paint.length - 1; i >= 0; i--) {
      const p = state.paint[i];
      p.life -= 0.015;
      if (p.life <= 0) { state.paint.splice(i, 1); continue; }
      ctx.strokeStyle = p.color;
      ctx.globalAlpha = p.life;
      ctx.lineWidth = 2;
      ctx.strokeRect(p.box.x, p.box.y, p.box.w, p.box.h);
      ctx.globalAlpha = 1;
    }

    if (state.drag) {
      const b = rect(state.drag.x1, state.drag.y1, state.drag.x2, state.drag.y2);
      ctx.strokeStyle = '#00ffcc';
      ctx.lineWidth = 2;
      ctx.setLineDash([6, 4]);
      ctx.strokeRect(b.x, b.y, b.w, b.h);
      ctx.setLineDash([]);
    }

    // ── Power Glove rendering (2026-08-03) ──
    if (state.glove.armed) {
      const mx = state.mouse.x, my = state.mouse.y;
      // Collection glow ring around cursor
      const glowColor = state.glove.drawing ? '#39ff14' : (state.glove.wireframe ? '#48dbfb' : '#f4a300');
      ctx.beginPath();
      ctx.arc(mx, my, 18, 0, Math.PI * 2);
      ctx.strokeStyle = glowColor;
      ctx.globalAlpha = 0.6 + Math.sin(Date.now() * 0.005) * 0.2;
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.globalAlpha = 1;

      // Inner dot
      ctx.beginPath();
      ctx.arc(mx, my, 4, 0, Math.PI * 2);
      ctx.fillStyle = glowColor;
      ctx.fill();

      // Drag box for drawing/wireframe
      if (state.glove.dragBox && (state.glove.drawing || state.glove.wireframe)) {
        const db = state.glove.dragBox;
        const bx = Math.min(db.x, db.x + db.w);
        const by = Math.min(db.y, db.y + db.h);
        const bw = Math.abs(db.w);
        const bh = Math.abs(db.h);
        ctx.strokeStyle = state.glove.drawing ? '#39ff14' : '#48dbfb';
        ctx.lineWidth = 2;
        ctx.setLineDash([4, 4]);
        ctx.strokeRect(bx, by, bw, bh);
        ctx.setLineDash([]);
        // Semi-transparent fill
        ctx.fillStyle = state.glove.drawing ? 'rgba(57,255,20,0.08)' : 'rgba(72,219,251,0.08)';
        ctx.fillRect(bx, by, bw, bh);
      }

      // Tutorial indicator
      if (state.glove.tutorial) {
        ctx.font = '11px monospace';
        ctx.fillStyle = '#39ff14';
        ctx.globalAlpha = 0.8;
        ctx.fillText('📡 tutorial active', mx + 24, my - 24);
        ctx.globalAlpha = 1;
      }
    }

    if (state.menuOpen) {
      state.menu.scale += (1 - state.menu.scale) * 0.22;
      drawMenu();
    }

    // Active tool preview under cursor (colored shadow)
    if (state.active && state.activeTool) {
      const t = state.activeTool;
      const mx = state.mouse.x, my = state.mouse.y;
      const grad = ctx.createRadialGradient(mx, my, 2, mx, my, 24);
      grad.addColorStop(0, t.color);
      grad.addColorStop(1, 'transparent');
      ctx.fillStyle = grad;
      ctx.globalAlpha = 0.35;
      ctx.beginPath();
      ctx.arc(mx, my, 24, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 1;
    }

    for (let i = state.particles.length - 1; i >= 0; i--) {
      const p = state.particles[i];
      p.x += p.vx; p.y += p.vy; p.vy += 0.25;
      p.life -= 0.035;
      if (p.life <= 0) { state.particles.splice(i, 1); continue; }
      ctx.beginPath();
      ctx.arc(p.x, p.y, 2 + p.life * 3, 0, Math.PI * 2);
      ctx.fillStyle = p.color;
      ctx.globalAlpha = p.life;
      ctx.fill();
      ctx.globalAlpha = 1;
    }
  }

  function drawMenu() {
    const cx = state.menu.x, cy = state.menu.y, sc = state.menu.scale;
    if (!sc) return;

    const level1 = state.edges;
    const level2 = state.level2;
    const pullback = state.pullback;
    const tools = state.tools;
    const targets = state.targets;
    const activeTool = state.activeTool;
    const level = state.level;

    // center hub shows active tool
    ctx.save();
    ctx.translate(cx, cy);
    ctx.scale(sc, sc);
    ctx.beginPath();
    ctx.arc(0, 0, 22, 0, Math.PI * 2);
    ctx.fillStyle = '#0b0f14';
    ctx.strokeStyle = activeTool ? activeTool.color : (level === 1 ? '#00ffcc' : '#ff9f43');
    ctx.lineWidth = 3;
    ctx.fill(); ctx.stroke();
    if (activeTool) {
      ctx.fillStyle = activeTool.color;
      ctx.font = '17px system-ui';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(activeTool.icon, 0, 1);
      ctx.font = '9px monospace';
      ctx.fillStyle = '#8a93a3';
      ctx.fillText(activeTool.label, 0, 34);
    } else {
      ctx.fillStyle = level === 1 ? '#00ffcc' : '#ff9f43';
      ctx.font = '15px system-ui';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(level === 1 ? '⬡' : '◀', 0, 1);
      ctx.font = '9px monospace';
      ctx.fillStyle = '#8a93a3';
      ctx.fillText(level === 1 ? 'more' : 'back', 0, 34);
    }
    ctx.restore();

    // Tier-1 tool ring (inner)
    if (tools.length) {
      drawToolRing(cx, cy, tools, 56, state.selectedRing === 'tools');
    } else {
      // legacy ring
      const activeEdges = level === 2 ? level2 : level1;
      const activeRadius = level === 2 ? 120 : 74;
      drawRing(cx, cy, activeEdges, activeRadius, -Math.PI / 2, state.selectedRing === (level === 2 ? 'level2' : 'level1'));
    }

    // Tier-2 target ring (outer)
    if (targets.length) {
      drawTargetRing(cx, cy, targets, 110, state.selectedRing === 'targets');
    }

    // pullback ring (always visible below)
    drawRing(cx, cy + 18, pullback, 54, Math.PI / 2, state.selectedRing === 'pullback');
  }

  function drawToolRing(cx, cy, edges, radius, ringActive) {
    const count = edges.length || 1;
    const activeTool = state.activeTool;
    for (let i = 0; i < count; i++) {
      const e = edges[i];
      const a = -Math.PI / 2 + (2 * Math.PI * i) / count;
      const wx = cx + radius * Math.cos(a);
      const wy = cy + radius * Math.sin(a);
      const isActive = activeTool && e.key === activeTool.key;
      const hovered = ringActive && i === state.selectedIndex;
      ctx.save();
      ctx.translate(wx, wy);
      ctx.scale(state.menu.scale * (isActive ? 1.25 : hovered ? 1.12 : 1), state.menu.scale * (isActive ? 1.25 : hovered ? 1.12 : 1));
      // hex shape via 6-arc approximation
      ctx.beginPath();
      for (let h = 0; h < 6; h++) {
        const ha = (Math.PI / 3) * h - Math.PI / 2;
        const hx = Math.cos(ha) * (isActive ? 20 : 16);
        const hy = Math.sin(ha) * (isActive ? 20 : 16);
        if (h === 0) ctx.moveTo(hx, hy); else ctx.lineTo(hx, hy);
      }
      ctx.closePath();
      ctx.fillStyle = e.color;
      ctx.globalAlpha = isActive ? 1 : hovered ? 0.95 : 0.65;
      ctx.fill();
      ctx.globalAlpha = 1;
      if (isActive) {
        ctx.strokeStyle = '#fff';
        ctx.lineWidth = 2;
        ctx.stroke();
      }
      ctx.fillStyle = '#fff';
      ctx.font = `${isActive ? 14 : 11}px system-ui`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(e.icon, 0, 1);
      if (isActive || hovered) {
        ctx.font = '9px monospace';
        ctx.fillStyle = e.color;
        ctx.fillText(e.label, 0, 28);
      }
      ctx.restore();
    }
  }

  function drawTargetRing(cx, cy, edges, radius, ringActive) {
    const count = edges.length || 1;
    for (let i = 0; i < count; i++) {
      const e = edges[i];
      const a = -Math.PI / 2 + (2 * Math.PI * i) / count;
      const wx = cx + radius * Math.cos(a);
      const wy = cy + radius * Math.sin(a);
      const active = ringActive && i === state.selectedIndex;
      ctx.save();
      ctx.translate(wx, wy);
      ctx.scale(state.menu.scale * (active ? 1.15 : 1), state.menu.scale * (active ? 1.15 : 1));
      ctx.beginPath();
      ctx.arc(0, 0, active ? 25 : 19, 0, Math.PI * 2);
      ctx.fillStyle = e.color;
      ctx.globalAlpha = active ? 1 : 0.55;
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.fillStyle = '#fff';
      ctx.font = `${active ? 13 : 10}px system-ui`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(e.icon, 0, 1);
      if (active) {
        ctx.font = '10px monospace';
        ctx.fillStyle = e.color;
        ctx.fillText(e.label, 0, 32);
        ctx.font = '10px sans-serif';
        ctx.fillStyle = '#cfe';
        ctx.fillText(e.describe, 0, 44);
      }
      ctx.restore();
    }
  }

  function drawRing(cx, cy, edges, radius, offsetAngle, ringActive) {
    const count = edges.length || 1;
    for (let i = 0; i < count; i++) {
      const e = edges[i];
      const a = offsetAngle + (2 * Math.PI * i) / count;
      const wx = cx + radius * Math.cos(a);
      const wy = cy + radius * Math.sin(a);
      const active = ringActive && i === state.selectedIndex;
      ctx.save();
      ctx.translate(wx, wy);
      ctx.scale(state.menu.scale * (active ? 1.15 : 1), state.menu.scale * (active ? 1.15 : 1));
      ctx.beginPath();
      ctx.arc(0, 0, active ? 25 : 19, 0, Math.PI * 2);
      ctx.fillStyle = e.color;
      ctx.globalAlpha = active ? 1 : 0.78;
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.fillStyle = '#fff';
      ctx.font = `${active ? 13 : 10}px system-ui`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(e.icon, 0, 1);
      if (active) {
        ctx.font = '10px monospace';
        ctx.fillStyle = e.color;
        ctx.fillText(e.label, 0, 32);
        ctx.font = '10px sans-serif';
        ctx.fillStyle = '#cfe';
        ctx.fillText(e.describe, 0, 44);
      }
      ctx.restore();
    }
  }

  // ── global hooks ────────────────────────────────────────────────────────
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      state.shelf.open = false;
      closeMenu(false);
      state.active = false;
      setOverlayPointerEvents(false);
      state.paint = [];
      // Cancel Power Glove
      if (state.glove.active) {
        post('/api/cursor/lens/power_glove', { action: 'cancel' });
        state.glove.active = false;
        state.glove.armed = false;
        state.glove.collecting = false;
        state.glove.drawing = false;
        state.glove.wireframe = false;
        state.glove.dragBox = null;
        syncThreeColor('#ff6b6b');
      }
      return;
    }
    if (e.code === 'Space' && e.ctrlKey && !state.menuOpen) {
      e.preventDefault();
      openMenu();
    }
    // ── Power Glove: alt-hold (2026-08-03) ──
    if (e.code === 'AltLeft' || e.code === 'AltRight') {
      if (e.repeat) return;
      e.preventDefault();
      const now = Date.now();
      // Double-alt → toggle tutorial
      if (now - state.glove.lastAlt < 400) {
        state.glove.tutorial = !state.glove.tutorial;
        post('/api/cursor/lens/power_glove', { action: 'toggle_tutorial' });
        state.glove.lastAlt = 0;
        return;
      }
      state.glove.lastAlt = now;
      state.glove.active = true;
      state.glove.armed = true;
      post('/api/cursor/lens/power_glove', { action: 'arm' });
      syncThreeColor('#39ff14'); // Power Glove green
      // Trigger collection pass
      post('/api/cursor/lens/collect', {}).then(r => {
        if (r?.ok) {
          fetch(API + '/api/cursor/lens/context').then(r2 => r2.json()).then(ctx => {
            if (ctx?.ok) {
              state.glove.contextEvents = ctx.context || {};
            }
          }).catch(() => {});
        }
      }).catch(() => {});
    }
  });

  document.addEventListener('keyup', (e) => {
    if (e.code === 'Space' && state.menuOpen && !e.ctrlKey) {
      e.preventDefault();
      if (isCenterHit(state.mouse.x, state.mouse.y)) {
        if (state.tools.length) {
          closeMenu(false);
        } else {
          toggleLevel();
        }
        return;
      }
      closeMenu(true);
    }
    // ── Power Glove: release alt → EXECUTE (2026-08-03) ──
    if ((e.code === 'AltLeft' || e.code === 'AltRight') && state.glove.active) {
      e.preventDefault();
      state.glove.active = false;
      state.glove.armed = false;
      state.glove.collecting = false;
      if (state.glove.dragBox) {
        // Finish any in-progress drag
        const box = state.glove.dragBox;
        post('/api/cursor/lens/power_glove', { action: 'drag_end', x: box.x + box.w, y: box.y + box.h });
        state.glove.dragBox = null;
        state.glove.drawing = false;
        state.glove.wireframe = false;
      }
      post('/api/cursor/lens/power_glove', { action: 'execute' });
      syncThreeColor('#ff6b6b'); // Back to default
    }
  });

  document.addEventListener('mousemove', (e) => {
    state.mouse.x = e.clientX;
    state.mouse.y = e.clientY;
    state.lastTarget = inspectTarget(e.clientX, e.clientY);
    if (state.menuOpen) updateSelection();
    if (state.drag) {
      state.drag.x2 = e.clientX;
      state.drag.y2 = e.clientY;
    }
    // ── Power Glove: move while armed → COLLECTING (2026-08-03) ──
    if (state.glove.armed && !state.menuOpen) {
      state.glove.collecting = true;
      post('/api/cursor/lens/power_glove', { action: 'move', cx: e.clientX, cy: e.clientY });
      // Update drag box if drawing/wireframe
      if (state.glove.dragBox && (state.glove.drawing || state.glove.wireframe)) {
        state.glove.dragBox.w = e.clientX - state.glove.dragBox.x;
        state.glove.dragBox.h = e.clientY - state.glove.dragBox.y;
      }
    }
  });

  // Drag outside the menu performs the active tool (left) or quick ingest (right).
  // Power Glove mode: left-drag = DRAWING, right-drag = WIREFRAME.
  document.addEventListener('mousedown', (e) => {
    if (state.menuOpen) return;
    // ── Power Glove drag (2026-08-03) ──
    if (state.glove.armed) {
      const button = e.button === 2 ? 'right' : 'left';
      state.glove.dragBox = { x: e.clientX, y: e.clientY, w: 0, h: 0 };
      if (button === 'left') {
        state.glove.drawing = true;
        state.glove.wireframe = false;
      } else {
        state.glove.wireframe = true;
        state.glove.drawing = false;
      }
      post('/api/cursor/lens/power_glove', { action: 'drag_start', x: e.clientX, y: e.clientY, button });
      setOverlayPointerEvents(true);
      return;
    }
    if (e.button === 0 || e.button === 2) {
      state.dragMode = e.button === 2 ? 'right' : 'left';
      state.drag = { x1: e.clientX, y1: e.clientY, x2: e.clientX, y2: e.clientY };
      setOverlayPointerEvents(true);
    }
  });

  async function executeDragTool(box) {
    const tool = state.activeTool || state.tools[0];
    if (!tool) return;
    const color = tool.color || '#00ffcc';
    state.paint.push({ box, color, life: 1.2, tool: tool.key });

    const text = regionText(box);
    const ctx = buildContext({ text });
    const body = {
      tool: tool.key,
      target_key: state.dragMode === 'right' ? 'database' : null,
      target: ctx.target,
      box,
      text: ctx.text,
      url: ctx.url,
      project_id: activeProjectId(),
    };
    const r = await post('/api/cursor/lens/act', body);
    if (r?.ok) {
      fireParticles((box.x + box.w / 2), (box.y + box.h / 2), color);
      playFire();
      sayShit();
    }
    console.log('[cursor_lens] drag', tool.key, r);
  }

  document.addEventListener('mouseup', (e) => {
    if (state.menuOpen) return;
    // ── Power Glove drag end (2026-08-03) ──
    if (state.glove.dragBox && (state.glove.drawing || state.glove.wireframe)) {
      const box = state.glove.dragBox;
      if (Math.abs(box.w) > 8 || Math.abs(box.h) > 8) {
        const normBox = {
          x: Math.min(box.x, box.x + box.w),
          y: Math.min(box.y, box.y + box.h),
          w: Math.abs(box.w),
          h: Math.abs(box.h),
        };
        post('/api/cursor/lens/power_glove', { action: 'drag_end', x: e.clientX, y: e.clientY });
        if (state.glove.drawing) {
          // DRAWING → render: fire particles at the box center
          fireParticles(normBox.x + normBox.w/2, normBox.y + normBox.h/2, '#39ff14');
          playFire();
          console.log('[power_glove] draw box', normBox);
        } else if (state.glove.wireframe) {
          // WIREFRAME → text output
          fireParticles(normBox.x + normBox.w/2, normBox.y + normBox.h/2, '#48dbfb');
          console.log('[power_glove] wireframe box', normBox);
        }
      }
      state.glove.dragBox = null;
      state.glove.drawing = false;
      state.glove.wireframe = false;
      setOverlayPointerEvents(false);
      return;
    }
    if (state.drag && (e.button === 0 || e.button === 2)) {
      const box = rect(state.drag.x1, state.drag.y1, state.drag.x2, state.drag.y2);
      if (box.w > 8 || box.h > 8) {
        executeDragTool(box);
      }
      state.drag = null;
    }
    if (!state.paint.length && !state.shelf.open) {
      state.active = false;
      setOverlayPointerEvents(false);
    }
  });

  document.addEventListener('contextmenu', (e) => {
    if (state.active) e.preventDefault();
  });

  window.atlasCursorLens = {
    enable: () => { ensureOverlay(); state.active = true; setOverlayPointerEvents(true); if (!rafId) loop(); },
    disable: () => { closeMenu(false); state.active = false; setOverlayPointerEvents(false); state.paint = []; state.shelf.open = false; },
    toggle: () => { if (state.active || state.menuOpen) window.atlasCursorLens.disable(); else window.atlasCursorLens.enable(); },
    isActive: () => state.active,
  };

  if (NATIVE) {
    try {
      window.cursorNative.onShow(() => {
        ensureOverlay();
        state.active = true;
        openMenu();
      });
      window.cursorNative.onHide(() => {
        closeMenu(false);
        state.active = false;
        state.paint = [];
        state.shelf.open = false;
        setOverlayPointerEvents(false);
      });
      console.log('[cursor_lens/overlay] native overlay bridge attached.');
    } catch (e) {
      console.warn('[cursor_lens/overlay] native bridge failed:', e.message || e);
    }
  }

  console.log('[cursor_lens/overlay] v4 Maya hotbox loaded. ctrl+space = menu.');
})();
