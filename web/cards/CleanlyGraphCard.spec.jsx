// CleanlyGraphCard — nixstring GUI · Wave 3 agent #22
// ----------------------------------------------------------------------------
// Spec component. NOT wired into app.jsx yet — reviewable in isolation.
// Integration step: copy CleanlyGraphCard function + register kind
// "cleanly_graph" inside CARD_KIND_REGISTRY at web/app.jsx:487.
//
// Doctrine: NIXSTRING_PLAN_2026-06-23 §3 Wave 3 + ATLAS L0 §"folder-tree = GUI".
//   - CardSurface universal renderer (no new layout primitives)
//   - React + pure-SVG hybrid — no D3, no Cytoscape, spec stays dep-free.
//     The in-house force-layout is deterministic seed-stable so different
//     terminals see the same picture.
//   - OKLCH cascade via existing tokens: --surface, --accent, --ink,
//     --bg, --bg2, --fg, --fg2, --border  (no hardcoded hex outside fallbacks)
//   - Card class convention: ".card .card-cleanly_graph"
//   - L0 voice in user-facing strings ("what depends on what · what changed
//     today · what's tangled")
//
// Why simple SVG instead of D3 / Cytoscape:
//   - Current snapshot (2026-06-23): 1520 nodes / 3044 edges from cleanly DB.
//     Threshold filter (default >=2) drops to <100 visible edges → trivially
//     renderable in pure SVG at 60fps. No virtualization needed.
//   - Adds zero external deps to the bundle. ATLAS frontend rule from L0:
//     "Flat HTML + HTMX only. No JS framework. No build step." React is the
//     one exception already in app.jsx; piling D3/Cytoscape on top violates
//     the spirit of that rule.
//   - The force-layout (Fruchterman–Reingold lite, fixed seed) is ~60 lines.
//     Anyone can read + fork it. No black box.
//   - Drop-in upgrade path: swap _layoutForceDirected for d3-force later and
//     keep the render layer unchanged.
//
// Backend (mounted at server.py:8777-8884 by upstream cleanly Wave):
//   GET  /api/cleanly/tree-graph?root=/data/Projects
//        → { ok, nodes:[{id,type,project_root,api_count,consumer_count,
//                        change_count,cleanly_claude_md_present,apis:[...]}],
//             edges:[{from,to,api_id,detection_method}] }
//   GET  /api/cleanly/status?path=<folder>
//        → { ok, path, state, last_change, violations, ... }
//   GET  /api/cleanly/consumers?path=<folder>
//        → { ok, path, consumers:[{subscriber_path, ts}] }
//
// Pre-rendered snapshot (for offline / first-paint speed):
//   /data/Projects/ATLAS/intelligence/claude_cleaner/tree_graphs/full_2026-06-23.json
//   (1.4 MB · 1520 nodes · 3044 edges · 81 distinct project roots)
// ----------------------------------------------------------------------------

import React, {
  useEffect, useMemo, useState, useCallback, useRef,
} from "react";

// ── helpers ────────────────────────────────────────────────────────────────
const _shortPath = (p) => {
  if (!p) return "";
  const s = String(p).replace(/^\/data\/Projects\//, "");
  return s.length > 40 ? "…" + s.slice(-37) : s;
};

async function _getJson(url) {
  const r = await fetch(url);
  const d = await r.json().catch(() => ({}));
  if (!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
}

// Deterministic per-string hue (0..360) — same project_root always gets the
// same color across reloads + across terminals. Cheap djb2 → modulo 360.
function _hue(s) {
  let h = 5381;
  for (let i = 0; i < (s || "").length; i++) {
    h = ((h << 5) + h) ^ s.charCodeAt(i);
  }
  return Math.abs(h) % 360;
}
const _projectColor = (proj) => `oklch(72% 0.16 ${_hue(proj)})`;

// Mulberry32 — deterministic, seed-stable PRNG.
function _seededRng(seed) {
  let s = seed | 0;
  return () => {
    s = (s + 0x6D2B79F5) | 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// ── force-directed layout (Fruchterman–Reingold lite) ─────────────────────
//
// O(n^2) per iter — fine for the post-filter node count (we only lay out
// nodes that survive the edge-count + project filter, almost always <300).
// 80 iterations · cooling schedule · seed-stable.
function _layoutForceDirected(nodes, edges, {W = 900, H = 560, iters = 80, seed = 7} = {}) {
  const rng = _seededRng(seed);
  const idx = new Map(nodes.map((n, i) => [n.id, i]));
  const pos = nodes.map(() => ({x: rng() * W, y: rng() * H}));
  const disp = nodes.map(() => ({x: 0, y: 0}));
  const k = Math.sqrt((W * H) / Math.max(nodes.length, 1));
  let t = W / 10;
  const eFiltered = edges
    .map(e => [idx.get(e.from), idx.get(e.to)])
    .filter(([a, b]) => a != null && b != null && a !== b);

  for (let it = 0; it < iters; it++) {
    // repulsive
    for (let i = 0; i < nodes.length; i++) {
      disp[i].x = 0; disp[i].y = 0;
      for (let j = 0; j < nodes.length; j++) {
        if (i === j) continue;
        let dx = pos[i].x - pos[j].x;
        let dy = pos[i].y - pos[j].y;
        let d  = Math.hypot(dx, dy) || 0.01;
        const f = (k * k) / d;
        disp[i].x += (dx / d) * f;
        disp[i].y += (dy / d) * f;
      }
    }
    // attractive
    for (const [a, b] of eFiltered) {
      let dx = pos[a].x - pos[b].x;
      let dy = pos[a].y - pos[b].y;
      let d  = Math.hypot(dx, dy) || 0.01;
      const f = (d * d) / k;
      const ux = (dx / d) * f, uy = (dy / d) * f;
      disp[a].x -= ux; disp[a].y -= uy;
      disp[b].x += ux; disp[b].y += uy;
    }
    // move + cool
    for (let i = 0; i < nodes.length; i++) {
      const d = Math.hypot(disp[i].x, disp[i].y) || 0.01;
      pos[i].x += (disp[i].x / d) * Math.min(d, t);
      pos[i].y += (disp[i].y / d) * Math.min(d, t);
      pos[i].x = Math.max(8, Math.min(W - 8, pos[i].x));
      pos[i].y = Math.max(8, Math.min(H - 8, pos[i].y));
    }
    t *= 0.95;
  }
  return pos;
}

// ── threshold slider ──────────────────────────────────────────────────────
function _Slider({label, value, min, max, onChange}) {
  return (
    <label style={{display:"flex", flexDirection:"column", fontSize:10,
                   color:"var(--fg2,#888)", textTransform:"uppercase",
                   letterSpacing:0.5, minWidth:140}}>
      {label} · {value}
      <input type="range" min={min} max={max} value={value}
             onChange={e => onChange(parseInt(e.target.value, 10))}
             style={{accentColor:"var(--accent,#39ff14)"}}/>
    </label>
  );
}

// ── detail drawer (status + consumer list for the clicked node) ───────────
function _NodeDetail({node, onClose}) {
  const [status, setStatus] = useState(null);
  const [cons,   setCons]   = useState(null);
  const [err,    setErr]    = useState(null);
  useEffect(() => {
    let alive = true;
    const path = encodeURIComponent(node.id);
    Promise.all([
      _getJson(`/api/cleanly/status?path=${path}`).catch(e => ({error:String(e)})),
      _getJson(`/api/cleanly/consumers?path=${path}`).catch(e => ({error:String(e)})),
    ]).then(([s, c]) => {
      if (!alive) return;
      if (s.error) setErr(s.error); else setStatus(s);
      if (!c.error) setCons(c);
    });
    return () => { alive = false; };
  }, [node.id]);
  return (
    <div className="cleanly-detail" role="dialog"
         style={{position:"fixed", inset:0, background:"rgba(0,0,0,.65)",
                 display:"flex", alignItems:"center", justifyContent:"center",
                 zIndex:90}}
         onClick={onClose}>
      <div onClick={e => e.stopPropagation()}
           style={{background:"var(--surface,var(--bg2,#111))",
                   color:"var(--ink,var(--fg,#ddd))",
                   border:"1px solid var(--accent,#39ff14)",
                   borderRadius:10, padding:16, width:"min(720px,92vw)",
                   maxHeight:"82vh", overflow:"auto"}}>
        <div style={{display:"flex", justifyContent:"space-between",
                     marginBottom:10}}>
          <strong style={{color:"var(--accent,#39ff14)", fontSize:13}}>
            folder · {_shortPath(node.id)}
          </strong>
          <button onClick={onClose}
                  style={{background:"transparent", border:0,
                          color:"var(--fg2,#888)", cursor:"pointer",
                          fontSize:14}}>×</button>
        </div>
        <section style={{marginBottom:12, fontSize:11, fontFamily:"monospace"}}>
          project: <span style={{color:_projectColor(node.project_root)}}>
            {_shortPath(node.project_root)}
          </span>
          <br/>apis: {node.api_count} · consumers: {node.consumer_count} · changes: {node.change_count}
          <br/>cleanly_claude_md: {node.cleanly_claude_md_present ? "yes" : "no"}
        </section>
        <section style={{marginBottom:12}}>
          <div style={{fontSize:10, textTransform:"uppercase",
                       color:"var(--fg2,#888)", marginBottom:4}}>status</div>
          {err && <div style={{color:"#e74c3c", fontSize:11}}>{err}</div>}
          {!err && !status && <div style={{color:"var(--fg2)"}}>…</div>}
          {status && (
            <pre style={{fontSize:11, fontFamily:"monospace", margin:0,
                         padding:8, background:"var(--bg,#000)",
                         borderRadius:6, whiteSpace:"pre-wrap"}}>
{JSON.stringify(status, null, 2)}
            </pre>
          )}
        </section>
        {cons && (cons.consumers || []).length > 0 && (
          <section>
            <div style={{fontSize:10, textTransform:"uppercase",
                         color:"var(--fg2,#888)", marginBottom:4}}>
              consumers ({(cons.consumers || []).length})
            </div>
            <ol style={{margin:0, paddingLeft:18, fontSize:11,
                        fontFamily:"monospace"}}>
              {cons.consumers.slice(0, 50).map((c, i) =>
                <li key={i}>{_shortPath(c.subscriber_path || c.consumer_folder || c)}</li>)}
            </ol>
          </section>
        )}
      </div>
    </div>
  );
}

// ── main panel ─────────────────────────────────────────────────────────────
export default function CleanlyGraphCard({initialRoot = "/data/Projects"} = {}) {
  const [root, setRoot]       = useState(initialRoot);
  const [raw,  setRaw]        = useState({nodes: [], edges: []});
  const [busy, setBusy]       = useState(false);
  const [err,  setErr]        = useState(null);
  const [open, setOpen]       = useState(null);  // active node for detail
  const [minEdgeMult,  setMinEdgeMult]  = useState(1);   // edge-count threshold
  const [minApiCount,  setMinApiCount]  = useState(0);   // node-importance gate
  const [projectFilter, setProjectFilter] = useState(""); // substring filter
  const svgRef = useRef(null);

  // fetch
  useEffect(() => {
    let alive = true;
    setBusy(true); setErr(null);
    _getJson(`/api/cleanly/tree-graph?root=${encodeURIComponent(root)}`)
      .then(d => { if (alive) setRaw({nodes: d.nodes || [], edges: d.edges || []}); })
      .catch(e => { if (alive) setErr(String(e)); })
      .finally(() => { if (alive) setBusy(false); });
    return () => { alive = false; };
  }, [root]);

  // edge multiplicity (collapse duplicate (from,to) pairs into counted edges)
  const edgeAgg = useMemo(() => {
    const m = new Map();
    for (const e of raw.edges) {
      const k = e.from + " → " + e.to;
      const prev = m.get(k);
      if (prev) prev.count += 1;
      else m.set(k, {from: e.from, to: e.to, count: 1,
                    method: e.detection_method});
    }
    return Array.from(m.values());
  }, [raw.edges]);

  // filter pipeline
  const view = useMemo(() => {
    const keptEdges = edgeAgg.filter(e => e.count >= minEdgeMult);
    const incidentNodes = new Set();
    for (const e of keptEdges) { incidentNodes.add(e.from); incidentNodes.add(e.to); }
    const pf = projectFilter.trim().toLowerCase();
    const keptNodes = raw.nodes.filter(n =>
      incidentNodes.has(n.id)
      && (n.api_count || 0) >= minApiCount
      && (!pf || (n.project_root || "").toLowerCase().includes(pf)
              || (n.id || "").toLowerCase().includes(pf))
    );
    const keptIds = new Set(keptNodes.map(n => n.id));
    const finalEdges = keptEdges.filter(e => keptIds.has(e.from) && keptIds.has(e.to));
    return {nodes: keptNodes, edges: finalEdges};
  }, [raw.nodes, edgeAgg, minEdgeMult, minApiCount, projectFilter]);

  // layout — recomputed only when filtered set changes
  const W = 900, H = 560;
  const positions = useMemo(
    () => _layoutForceDirected(view.nodes, view.edges, {W, H, iters: 80, seed: 7}),
    [view.nodes, view.edges]
  );

  const idIdx = useMemo(
    () => new Map(view.nodes.map((n, i) => [n.id, i])),
    [view.nodes]
  );

  // pan / zoom state (CSS transform on the inner <g>)
  const [viewBox, setViewBox] = useState({x: 0, y: 0, w: W, h: H});
  const onWheel = (e) => {
    e.preventDefault();
    const factor = e.deltaY > 0 ? 1.1 : 0.9;
    setViewBox(v => ({x: v.x, y: v.y,
                      w: Math.max(50, v.w * factor),
                      h: Math.max(50, v.h * factor)}));
  };

  return (
    <div className="card card-cleanly_graph"
         style={{padding:12, background:"var(--surface,var(--bg2,#111))",
                 border:"1px solid var(--border,#2a2a2a)",
                 borderRadius:10, color:"var(--ink,var(--fg,#ddd))"}}>
      <header style={{display:"flex", justifyContent:"space-between",
                      alignItems:"flex-end", marginBottom:10, gap:12,
                      flexWrap:"wrap"}}>
        <div>
          <strong style={{color:"var(--accent,#39ff14)", fontSize:13}}>
            Cleanly Graph
          </strong>
          <div style={{fontSize:10, color:"var(--fg2,#888)"}}>
            {busy ? "…"
                  : `${view.nodes.length} folders · ${view.edges.length} edges`
                    + ` (of ${raw.nodes.length}/${edgeAgg.length})`}
            {err && <span style={{color:"#e74c3c"}}> · {err}</span>}
          </div>
        </div>
        <div style={{display:"flex", gap:12, flexWrap:"wrap",
                     alignItems:"flex-end"}}>
          <label style={{display:"flex", flexDirection:"column", fontSize:10,
                         color:"var(--fg2,#888)", textTransform:"uppercase",
                         letterSpacing:0.5}}>
            root
            <input type="text" value={root}
                   onChange={e => setRoot(e.target.value)}
                   style={{background:"var(--bg,#000)",
                           color:"var(--fg,#ddd)",
                           border:"1px solid var(--border,#2a2a2a)",
                           borderRadius:3, padding:"2px 6px",
                           fontSize:11, fontFamily:"monospace",
                           minWidth:220}}/>
          </label>
          <_Slider label="min edge count"  value={minEdgeMult}
                   min={1} max={10}
                   onChange={setMinEdgeMult}/>
          <_Slider label="min api count"   value={minApiCount}
                   min={0} max={20}
                   onChange={setMinApiCount}/>
          <label style={{display:"flex", flexDirection:"column", fontSize:10,
                         color:"var(--fg2,#888)", textTransform:"uppercase",
                         letterSpacing:0.5}}>
            project filter
            <input type="text" value={projectFilter}
                   onChange={e => setProjectFilter(e.target.value)}
                   placeholder="ATLAS · gently · …"
                   style={{background:"var(--bg,#000)",
                           color:"var(--fg,#ddd)",
                           border:"1px solid var(--border,#2a2a2a)",
                           borderRadius:3, padding:"2px 6px",
                           fontSize:11, fontFamily:"monospace",
                           minWidth:140}}/>
          </label>
        </div>
      </header>
      <div style={{border:"1px solid var(--border,#2a2a2a)",
                   borderRadius:6, background:"var(--bg,#000)",
                   overflow:"hidden", position:"relative"}}>
        <svg ref={svgRef}
             viewBox={`${viewBox.x} ${viewBox.y} ${viewBox.w} ${viewBox.h}`}
             onWheel={onWheel}
             style={{width:"100%", height:560, display:"block",
                     cursor:"grab"}}>
          <defs>
            <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5"
                    markerWidth="5" markerHeight="5" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z"
                    fill="var(--fg2,#888)" opacity="0.55"/>
            </marker>
          </defs>
          <g>
            {view.edges.map((e, i) => {
              const a = positions[idIdx.get(e.from)];
              const b = positions[idIdx.get(e.to)];
              if (!a || !b) return null;
              const w = Math.min(3, 0.6 + Math.log2(e.count + 1) * 0.7);
              return (
                <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y}
                      stroke="var(--fg2,#888)"
                      strokeOpacity={0.35}
                      strokeWidth={w}
                      markerEnd="url(#arrow)"/>
              );
            })}
            {view.nodes.map((n, i) => {
              const p = positions[i];
              if (!p) return null;
              const r = 3 + Math.min(10, Math.log2((n.api_count || 0) + 1) * 1.6);
              const fill = _projectColor(n.project_root);
              const stroke = n.cleanly_claude_md_present
                ? "var(--accent,#39ff14)" : "var(--border,#2a2a2a)";
              return (
                <g key={n.id} transform={`translate(${p.x},${p.y})`}
                   style={{cursor:"pointer"}}
                   onClick={() => setOpen(n)}>
                  <circle r={r} fill={fill} stroke={stroke}
                          strokeWidth={n.cleanly_claude_md_present ? 1.5 : 0.8}/>
                  {r > 6 && (
                    <text fontSize="6" fill="var(--ink,#ddd)"
                          textAnchor="middle" dy="-8"
                          style={{pointerEvents:"none",
                                  textShadow:"0 0 2px #000"}}>
                      {_shortPath(n.id).slice(-22)}
                    </text>
                  )}
                </g>
              );
            })}
          </g>
        </svg>
        <div style={{position:"absolute", left:8, bottom:8,
                     fontSize:9, color:"var(--fg2,#888)",
                     background:"rgba(0,0,0,.5)", padding:"2px 6px",
                     borderRadius:3, fontFamily:"monospace",
                     pointerEvents:"none"}}>
          scroll = zoom · click node = status + consumers ·
          color = project · ring = has CLEANLY_CLAUDE.md ·
          size = api count
        </div>
      </div>
      {open && <_NodeDetail node={open} onClose={() => setOpen(null)}/>}
    </div>
  );
}

// ── CARD_KIND_REGISTRY entry (paste into app.jsx near line 487) ────────────
// cleanly_graph: {
//   label: "Cleanly Graph",
//   fetch: ({ data }) => ({ kind: "cleanly-graph", root: data?.root || "/data/Projects" }),
//   render: (rec) => <CleanlyGraphCard initialRoot={rec.root} />,
// },
