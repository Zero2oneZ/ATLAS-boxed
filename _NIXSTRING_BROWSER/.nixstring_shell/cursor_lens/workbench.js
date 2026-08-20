// cursor_lens/workbench.js — 2nd native plane: labels + freehand doodles above tabs.

(() => {
  'use strict';

  const API = 'http://127.0.0.1:7000';
  const nodesEl = document.getElementById('nodes');
  const svg = document.getElementById('surface');

  let drawing = false;
  let currentPath = null;
  let strokesGroup = null;
  let penColor = '#00ffcc';
  let penWidth = 2;

  function ensureSvgGroups() {
    if (!strokesGroup) {
      strokesGroup = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      strokesGroup.setAttribute('id', 'strokes');
      svg.appendChild(strokesGroup);
    }
  }

  async function apiPost(path, body) {
    try {
      const r = await fetch(API + path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body || {}),
      });
      return await r.json();
    } catch (e) {
      return { ok: false, error: e.message };
    }
  }

  async function loadWorkbench() {
    try {
      const r = await fetch(API + '/api/cursor/lens/workbench?limit=50');
      const data = await r.json();
      if (!data.ok) return;
      nodesEl.innerHTML = '';
      strokesGroup.innerHTML = '';
      for (const node of data.nodes || []) {
        renderNode(node);
      }
      for (const stroke of data.strokes || []) {
        renderStroke(stroke);
      }
    } catch (e) {
      console.warn('[cursor_lens/workbench] load failed', e);
    }
  }

  function renderNode(node) {
    const box = node.box || {};
    const el = document.createElement('div');
    el.className = 'node-label';
    el.textContent = node.label || 'capture';
    el.style.left = (box.x || 0) + 'px';
    el.style.top = Math.max(0, (box.y || 0) - 22) + 'px';
    el.title = node.stack?.map((s) => s.selector).join(' ≫ ') || '';
    nodesEl.appendChild(el);
  }

  function renderStroke(stroke) {
    ensureSvgGroups();
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', stroke.path);
    path.setAttribute('stroke', stroke.color || '#00ffcc');
    path.setAttribute('stroke-width', stroke.width || 2);
    path.setAttribute('fill', 'none');
    path.setAttribute('stroke-linecap', 'round');
    path.setAttribute('stroke-linejoin', 'round');
    strokesGroup.appendChild(path);
  }

  function pointsToPath(points) {
    if (!points.length) return '';
    return 'M' + points.map((p) => `${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' L');
  }

  function startStroke(e) {
    if (!window.__cursorLensPenMode) return;
    drawing = true;
    currentPath = [];
    currentPath.push({ x: e.clientX, y: e.clientY });
  }

  function moveStroke(e) {
    if (!drawing) return;
    currentPath.push({ x: e.clientX, y: e.clientY });
    const temp = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    temp.setAttribute('d', pointsToPath(currentPath));
    temp.setAttribute('stroke', penColor);
    temp.setAttribute('stroke-width', penWidth);
    temp.setAttribute('fill', 'none');
    temp.setAttribute('stroke-linecap', 'round');
    ensureSvgGroups();
    const old = strokesGroup.lastElementChild;
    if (old && old.id === 'temp-stroke') old.remove();
    temp.id = 'temp-stroke';
    strokesGroup.appendChild(temp);
  }

  async function endStroke() {
    if (!drawing) return;
    drawing = false;
    const d = pointsToPath(currentPath);
    const temp = document.getElementById('temp-stroke');
    if (temp) temp.remove();
    if (currentPath.length > 2) {
      renderStroke({ path: d, color: penColor, width: penWidth });
      await apiPost('/api/cursor/lens/workbench/stroke', { path: d, color: penColor, width: penWidth });
    }
    currentPath = [];
  }

  // IPC-driven pen mode toggle from main process.
  if (typeof window.cursorNative !== 'undefined') {
    window.cursorNative.onPen = (cb) => {
      window.addEventListener('message', (e) => {
        if (e.data && e.data.type === 'workbench:pen') cb(e.data);
      });
    };
  }

  document.addEventListener('mousedown', startStroke);
  document.addEventListener('mousemove', moveStroke);
  document.addEventListener('mouseup', endStroke);

  window.setPenMode = (on, opts = {}) => {
    window.__cursorLensPenMode = on;
    penColor = opts.color || '#00ffcc';
    penWidth = opts.width || 2;
    document.body.style.pointerEvents = on ? 'auto' : 'none';
  };

  window.addWorkbenchNode = (node) => {
    renderNode(node);
  };

  window.refreshWorkbench = loadWorkbench;

  ensureSvgGroups();
  loadWorkbench();

  // Poll for new nodes/strokes every few seconds.
  setInterval(loadWorkbench, 4000);

  console.log('[cursor_lens/workbench] 2nd plane loaded');
})();
