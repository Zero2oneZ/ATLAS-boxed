// AssetBrowserCard — nixstring GUI · Wave 2 agent #17
// ----------------------------------------------------------------------------
// Spec component. NOT wired into app.jsx yet — reviewable in isolation.
// Integration step: copy the AssetBrowserCard function + register kind
// "asset_browser" inside CARD_KIND_REGISTRY at web/app.jsx:487.
//
// Doctrine: NIXSTRING_PLAN_2026-06-23 §3 Wave 2 + §4 UI/UX conventions.
//   - CardSurface universal renderer (no new layout primitives)
//   - React + HTMX hybrid (this panel is pure-React, fetch-driven)
//   - OKLCH cascade via existing tokens: --surface, --accent, --ink,
//     --bg, --bg2, --fg, --fg2, --border  (no hardcoded hex outside fallbacks)
//   - Card class convention: ".card .card-asset_browser"
//   - L0 voice only in user-facing strings
//
// Backend (mounted by Wave 2 agent #11 at server.py:8973-9056):
//   POST /api/asset/list   { category?, model?, subject?, provenance? }
//        → { ok, data: { items: [{asset_cid, path, category, model,
//                                  provenance, subject, label, thumb_url? }] } }
//   POST /api/asset/trace  { asset_cid }
//        → { ok, data: { trace: [...lineage rows...], label: {...} } }
//   POST /api/asset/stats  { } → facet counts (used to populate dropdowns)
// ----------------------------------------------------------------------------

import React, { useEffect, useMemo, useState, useCallback } from "react";

// ── helpers ────────────────────────────────────────────────────────────────
const _shortCid = (cid) => (cid || "").slice(0, 12);
const _isImage  = (p) => /\.(png|jpe?g|webp|gif|avif|svg)$/i.test(p || "");
const _thumbSrc = (item) => item.thumb_url
                          || (_isImage(item.path) ? `/atlas/${item.path}` : null);

async function _postJson(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body || {}),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d.data || {};
}

// ── filter dropdown (single re-use across 3 axes) ──────────────────────────
function _Facet({label, value, options, onChange}) {
  return (
    <label style={{display:"flex", flexDirection:"column", fontSize:10,
                   color:"var(--fg2,#888)", textTransform:"uppercase",
                   letterSpacing:0.5}}>
      {label}
      <select value={value || ""} onChange={e => onChange(e.target.value || null)}
              style={{marginTop:2, padding:"4px 6px", fontSize:12,
                      fontFamily:"monospace",
                      background:"var(--bg,#000)", color:"var(--fg,#ddd)",
                      border:"1px solid var(--border,#2a2a2a)",
                      borderRadius:4}}>
        <option value="">all</option>
        {(options || []).map(o =>
          <option key={o.value} value={o.value}>
            {o.value}{o.count != null ? ` · ${o.count}` : ""}
          </option>
        )}
      </select>
    </label>
  );
}

// ── per-asset tile (grid cell) ─────────────────────────────────────────────
function _AssetTile({item, onOpen}) {
  const thumb = _thumbSrc(item);
  const tags  = Array.isArray(item.label?.tags) ? item.label.tags : [];
  return (
    <div className="card card-asset_browser asset-tile"
         data-asset-cid={item.asset_cid}
         onClick={() => onOpen(item)}
         style={{padding:8, borderRadius:8,
                 background:"var(--surface,var(--bg2,#111))",
                 border:"1px solid var(--border,#2a2a2a)",
                 cursor:"pointer", display:"flex", flexDirection:"column",
                 gap:6, transition:"border-color 120ms"}}>
      <div style={{aspectRatio:"1 / 1", overflow:"hidden", borderRadius:6,
                   background:"var(--bg,#000)", display:"flex",
                   alignItems:"center", justifyContent:"center"}}>
        {thumb
          ? <img src={thumb} alt={item.subject || ""}
                 style={{width:"100%", height:"100%", objectFit:"cover"}} />
          : <span style={{fontSize:10, color:"var(--fg2,#888)",
                          fontFamily:"monospace"}}>
              {(item.category || "asset").slice(0,12)}
            </span>}
      </div>
      <div style={{fontSize:11, fontFamily:"monospace",
                   color:"var(--ink,var(--fg,#ddd))", wordBreak:"break-all"}}>
        {_shortCid(item.asset_cid)}…
      </div>
      <div style={{fontSize:10, color:"var(--fg2,#888)",
                   display:"flex", flexWrap:"wrap", gap:4}}>
        <span>{item.category || "—"}</span>
        {item.model && <span>· {item.model}</span>}
        {item.provenance && <span>· {item.provenance}</span>}
      </div>
      {item.subject && (
        <div style={{fontSize:11, color:"var(--fg,#ddd)"}}>{item.subject}</div>
      )}
      {tags.length > 0 && (
        <div style={{display:"flex", flexWrap:"wrap", gap:3}}>
          {tags.slice(0,6).map((t,i) =>
            <span key={i} style={{fontSize:9, padding:"1px 5px",
                                  background:"var(--bg,#000)",
                                  color:"var(--accent,#39ff14)",
                                  border:"1px solid var(--accent,#39ff14)",
                                  borderRadius:3}}>{t}</span>)}
        </div>
      )}
    </div>
  );
}

// ── detail drawer (full label JSON + provenance trace) ─────────────────────
function _AssetDetail({item, onClose}) {
  const [trace, setTrace] = useState(null);
  const [err, setErr]     = useState(null);
  useEffect(() => {
    let alive = true;
    _postJson("/api/asset/trace", {asset_cid: item.asset_cid})
      .then(d => { if (alive) setTrace(d); })
      .catch(e => { if (alive) setErr(String(e)); });
    return () => { alive = false; };
  }, [item.asset_cid]);
  return (
    <div className="asset-detail" role="dialog"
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
            asset · {_shortCid(item.asset_cid)}…
          </strong>
          <button onClick={onClose}
                  style={{background:"transparent", border:0,
                          color:"var(--fg2,#888)", cursor:"pointer",
                          fontSize:14}}>×</button>
        </div>
        <section style={{marginBottom:12}}>
          <div style={{fontSize:10, textTransform:"uppercase",
                       color:"var(--fg2,#888)", marginBottom:4}}>label</div>
          <pre style={{fontSize:11, fontFamily:"monospace", margin:0,
                       padding:8, background:"var(--bg,#000)",
                       borderRadius:6, whiteSpace:"pre-wrap"}}>
{JSON.stringify(item.label || {}, null, 2)}
          </pre>
        </section>
        <section>
          <div style={{fontSize:10, textTransform:"uppercase",
                       color:"var(--fg2,#888)", marginBottom:4}}>
            provenance trace
          </div>
          {err && <div style={{color:"#e74c3c", fontSize:11}}>{err}</div>}
          {!err && !trace && <div style={{color:"var(--fg2)"}}>…</div>}
          {trace && (
            <ol style={{margin:0, paddingLeft:18, fontSize:11,
                        fontFamily:"monospace"}}>
              {(trace.trace || []).map((row,i) =>
                <li key={i} style={{marginBottom:4}}>
                  <span style={{color:"var(--accent,#39ff14)"}}>
                    {row.kind || row.event_type || "step"}
                  </span>
                  {row.workflow && <> · {row.workflow}</>}
                  {row.ts && <span style={{color:"var(--fg2,#888)"}}>
                    {" "}· {row.ts}
                  </span>}
                </li>)}
            </ol>
          )}
        </section>
      </div>
    </div>
  );
}

// ── main panel ─────────────────────────────────────────────────────────────
export default function AssetBrowserCard({initialFilters = {}} = {}) {
  const [filters, setFilters] = useState(initialFilters);
  const [items, setItems]     = useState([]);
  const [facets, setFacets]   = useState({category:[], model:[], provenance:[]});
  const [busy, setBusy]       = useState(false);
  const [err, setErr]         = useState(null);
  const [open, setOpen]       = useState(null);  // active asset for detail

  const setFacet = useCallback((k, v) =>
    setFilters(f => ({...f, [k]: v})), []);

  // facets: one stats call powers all 3 dropdowns
  useEffect(() => {
    _postJson("/api/asset/stats", {})
      .then(d => setFacets({
        category:   d.by_category   || [],
        model:      d.by_model      || [],
        provenance: d.by_provenance || [],
      }))
      .catch(() => {/* dropdowns degrade to free-list */});
  }, []);

  // list: refetches whenever filters change
  useEffect(() => {
    let alive = true;
    setBusy(true); setErr(null);
    _postJson("/api/asset/list", filters)
      .then(d => { if (alive) setItems(d.items || []); })
      .catch(e => { if (alive) setErr(String(e)); })
      .finally(() => { if (alive) setBusy(false); });
    return () => { alive = false; };
  }, [filters]);

  const count = items.length;
  return (
    <div className="card card-asset_browser"
         style={{padding:12, background:"var(--surface,var(--bg2,#111))",
                 border:"1px solid var(--border,#2a2a2a)",
                 borderRadius:10, color:"var(--ink,var(--fg,#ddd))"}}>
      <header style={{display:"flex", justifyContent:"space-between",
                      alignItems:"flex-end", marginBottom:10, gap:12,
                      flexWrap:"wrap"}}>
        <div>
          <strong style={{color:"var(--accent,#39ff14)", fontSize:13}}>
            Asset Browser
          </strong>
          <div style={{fontSize:10, color:"var(--fg2,#888)"}}>
            {busy ? "…" : `${count} asset${count === 1 ? "" : "s"}`}
            {err && <span style={{color:"#e74c3c"}}> · {err}</span>}
          </div>
        </div>
        <div style={{display:"flex", gap:10, flexWrap:"wrap"}}>
          <_Facet label="category"   value={filters.category}
                  options={facets.category}
                  onChange={v => setFacet("category", v)} />
          <_Facet label="model"      value={filters.model}
                  options={facets.model}
                  onChange={v => setFacet("model", v)} />
          <_Facet label="provenance" value={filters.provenance}
                  options={facets.provenance}
                  onChange={v => setFacet("provenance", v)} />
        </div>
      </header>
      <div style={{display:"grid",
                   gridTemplateColumns:"repeat(auto-fill,minmax(160px,1fr))",
                   gap:10}}>
        {items.map(it =>
          <_AssetTile key={it.asset_cid} item={it} onOpen={setOpen} />)}
        {!busy && count === 0 && !err && (
          <div style={{color:"var(--fg2,#888)", fontSize:11,
                       gridColumn:"1 / -1", padding:24, textAlign:"center"}}>
            no assets match the current filters.
          </div>
        )}
      </div>
      {open && <_AssetDetail item={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

// ── CARD_KIND_REGISTRY entry (paste into app.jsx) ──────────────────────────
// asset_browser: {
//   label: "Asset Browser",
//   fetch: ({ data }) => ({ kind: "asset-browser", filters: data || {} }),
//   render: (rec) => <AssetBrowserCard initialFilters={rec.filters} />,
// },
