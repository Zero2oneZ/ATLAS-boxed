// CleanlyRollupCard — nixstring GUI · Wave 4 agent 05/30
// ----------------------------------------------------------------------------
// Spec component. NOT wired into app.jsx yet — reviewable in isolation.
// Integration step: copy CleanlyRollupCard function + register kind
// "cleanly_rollup" inside CARD_KIND_REGISTRY at web/app.jsx:487 (see footer).
//
// Doctrine: NIXSTRING_PLAN_2026-06-23 §3 Wave 4 + ATLAS L0 §"folder-tree = GUI".
//   - CardSurface universal renderer (no new layout primitives)
//   - Pure-SVG sparkline + CSS-grid kind breakdown — zero new deps (no D3,
//     no recharts) consistent with CleanlyGraphCard.spec.jsx sibling.
//   - OKLCH cascade via existing tokens: --surface, --accent, --ink,
//     --bg, --bg2, --fg, --fg2, --border  (no hardcoded hex outside fallbacks)
//   - Card class convention: ".card .card-cleanly_rollup"
//   - L0 voice in user-facing strings ("today's churn · what changed where")
//
// Backend (added in same Wave 4 ticket at server.py /api/cleanly/ block):
//   GET /api/cleanly/rollup?by=kind|folder|hour|day[&since=…][&limit=N][&no_cache=1]
//        → { ok, by, since, limit, total, n_buckets,
//             buckets: {<key>: <count>, …},       // unordered map
//             top:     [{key, count}, …],         // count-desc (kind/folder)
//                                                  // chronological (hour/day)
//             recipe_cid, _cache_hit, _cache_age_s? }
//   Cached 60s in stores/events.sqlite:recipes (recipe_cid keyed on by+since+limit).
//   --no-cache / ?no_cache=1 bypasses both read+write.
//
// UX:
//   - Top strip: total + cache badge (hit=green age in s, miss=amber).
//   - Left col: sparkline of `--by hour --since 24h` (24-bucket histogram).
//   - Right col: kind breakdown — horizontal bar list, count-desc, top 10.
//   - Toggle row: switch the right-col panel to top-folder breakdown
//     (?by=folder&limit=10) on demand.
//   - Auto-refresh every 60s (matches server-side cache TTL).
// ----------------------------------------------------------------------------

import React, {
  useEffect, useMemo, useState, useCallback, useRef,
} from "react";

// ── helpers ────────────────────────────────────────────────────────────────
const _shortPath = (p) => {
  if (!p) return "";
  const s = String(p).replace(/^\/data\/Projects\//, "");
  return s.length > 32 ? "…" + s.slice(-29) : s;
};

async function _getJson(url) {
  const r = await fetch(url);
  const d = await r.json().catch(() => ({}));
  if (!r.ok && !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
}

// Deterministic per-kind hue so the same bar color follows the same kind.
function _hue(s) {
  let h = 5381;
  for (let i = 0; i < (s || "").length; i++) {
    h = ((h << 5) + h) ^ s.charCodeAt(i);
  }
  return Math.abs(h) % 360;
}
const _kindColor = (k) => `oklch(70% 0.16 ${_hue(k)})`;

// ── sparkline ──────────────────────────────────────────────────────────────
// 24-bucket histogram from `--by hour --since 1day` → small SVG polyline.
// Missing buckets are filled with zero so spacing reflects real time.
function _SparkLine({hourly, width = 320, height = 70}) {
  if (!hourly || !hourly.length) {
    return <div style={{height, display:"flex", alignItems:"center",
                        justifyContent:"center", fontSize:10,
                        color:"var(--fg2,#888)"}}>no activity in window</div>;
  }
  const maxN = Math.max(1, ...hourly.map(b => b.count));
  // Build polyline points
  const dx = width / Math.max(1, hourly.length - 1);
  const points = hourly.map((b, i) =>
    `${(i * dx).toFixed(1)},${(height - 4 - (b.count / maxN) * (height - 10)).toFixed(1)}`
  ).join(" ");
  const areaPts = `0,${height} ${points} ${width},${height}`;
  return (
    <svg viewBox={`0 0 ${width} ${height}`} width="100%" height={height}
         preserveAspectRatio="none"
         style={{display:"block"}}>
      <polygon points={areaPts}
               fill="var(--accent,#39ff14)" fillOpacity="0.12"/>
      <polyline points={points}
                fill="none" stroke="var(--accent,#39ff14)"
                strokeWidth="1.5"/>
      {hourly.map((b, i) => {
        const cx = i * dx;
        const cy = height - 4 - (b.count / maxN) * (height - 10);
        return (
          <g key={i}>
            <circle cx={cx} cy={cy} r="1.6"
                    fill="var(--accent,#39ff14)"/>
            <title>{b.key} · {b.count}</title>
          </g>
        );
      })}
    </svg>
  );
}

// ── horizontal bar list ────────────────────────────────────────────────────
function _BarList({rows, maxCount, fmtKey = (k) => k}) {
  if (!rows || !rows.length) {
    return <div style={{fontSize:10, color:"var(--fg2,#888)", padding:8}}>
      no buckets
    </div>;
  }
  return (
    <ol style={{listStyle:"none", margin:0, padding:0,
                display:"grid", gap:4}}>
      {rows.map((r, i) => {
        const pct = Math.max(2, Math.round((r.count / Math.max(1, maxCount)) * 100));
        return (
          <li key={r.key + i}
              style={{display:"grid",
                      gridTemplateColumns:"minmax(110px, 38%) 1fr 48px",
                      gap:8, alignItems:"center",
                      fontSize:11, fontFamily:"monospace"}}>
            <span title={r.key}
                  style={{color:"var(--ink,var(--fg,#ddd))",
                          overflow:"hidden", textOverflow:"ellipsis",
                          whiteSpace:"nowrap"}}>
              {fmtKey(r.key)}
            </span>
            <span style={{height:8, background:"var(--bg,#000)",
                          border:"1px solid var(--border,#2a2a2a)",
                          borderRadius:3, overflow:"hidden"}}>
              <span style={{display:"block", height:"100%",
                            width:`${pct}%`,
                            background:_kindColor(r.key),
                            transition:"width 200ms ease-out"}}/>
            </span>
            <span style={{textAlign:"right",
                          color:"var(--fg2,#888)",
                          fontVariantNumeric:"tabular-nums"}}>
              {r.count.toLocaleString()}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

// ── cache badge ────────────────────────────────────────────────────────────
function _CacheBadge({hit, ageS, busy}) {
  const style = {
    fontSize:9, padding:"1px 6px", borderRadius:3, fontFamily:"monospace",
    textTransform:"uppercase", letterSpacing:0.5,
  };
  if (busy) {
    return <span style={{...style, background:"var(--bg2,#111)",
                         color:"var(--fg2,#888)"}}>…</span>;
  }
  if (hit) {
    return <span style={{...style, background:"oklch(28% 0.08 145)",
                         color:"oklch(85% 0.18 145)"}}>
      cache · {Math.round(ageS || 0)}s
    </span>;
  }
  return <span style={{...style, background:"oklch(28% 0.08 60)",
                       color:"oklch(85% 0.18 60)"}}>
    fresh · 60s ttl
  </span>;
}

// ── main panel ─────────────────────────────────────────────────────────────
export default function CleanlyRollupCard({
  initialSince = "1day",
  refreshMs    = 60_000,    // matches server-side cache TTL
} = {}) {
  const [breakdownMode, setBreakdownMode] = useState("kind"); // kind | folder
  const [since,    setSince]    = useState(initialSince);
  const [kindData, setKindData] = useState(null);
  const [hourData, setHourData] = useState(null);
  const [folderData, setFolderData] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err,  setErr]  = useState(null);
  const tickRef = useRef(0);

  const _refresh = useCallback(async () => {
    setBusy(true); setErr(null);
    const myTick = ++tickRef.current;
    const sinceQ = since ? `&since=${encodeURIComponent(since)}` : "";
    try {
      const [k, h, f] = await Promise.all([
        _getJson(`/api/cleanly/rollup?by=kind${sinceQ}`),
        _getJson(`/api/cleanly/rollup?by=hour${sinceQ}`),
        _getJson(`/api/cleanly/rollup?by=folder${sinceQ}&limit=10`),
      ]);
      if (myTick !== tickRef.current) return;  // stale
      setKindData(k);
      setHourData(h);
      setFolderData(f);
    } catch (e) {
      if (myTick === tickRef.current) setErr(String(e.message || e));
    } finally {
      if (myTick === tickRef.current) setBusy(false);
    }
  }, [since]);

  useEffect(() => {
    _refresh();
    if (!refreshMs) return undefined;
    const id = setInterval(_refresh, refreshMs);
    return () => clearInterval(id);
  }, [_refresh, refreshMs]);

  const total = kindData?.total ?? 0;
  const cacheHit = !!kindData?._cache_hit;
  const cacheAge = kindData?._cache_age_s;

  const kindTop  = useMemo(() => (kindData?.top || []).slice(0, 10),  [kindData]);
  const folderTop = useMemo(() => (folderData?.top || []).slice(0, 10), [folderData]);
  const hourly   = useMemo(() => hourData?.top || [], [hourData]);
  const maxKind  = useMemo(
    () => Math.max(1, ...kindTop.map(r => r.count)),
    [kindTop]
  );
  const maxFolder = useMemo(
    () => Math.max(1, ...folderTop.map(r => r.count)),
    [folderTop]
  );

  const rightRows = breakdownMode === "kind" ? kindTop : folderTop;
  const rightMax  = breakdownMode === "kind" ? maxKind : maxFolder;
  const rightFmt  = breakdownMode === "kind"
    ? (k) => k
    : (k) => _shortPath(k);

  return (
    <div className="card card-cleanly_rollup"
         style={{padding:12, background:"var(--surface,var(--bg2,#111))",
                 border:"1px solid var(--border,#2a2a2a)",
                 borderRadius:10, color:"var(--ink,var(--fg,#ddd))"}}>
      <header style={{display:"flex", justifyContent:"space-between",
                      alignItems:"flex-end", marginBottom:10, gap:12,
                      flexWrap:"wrap"}}>
        <div>
          <strong style={{color:"var(--accent,#39ff14)", fontSize:13}}>
            Cleanly Rollup
          </strong>
          <div style={{fontSize:10, color:"var(--fg2,#888)",
                       fontFamily:"monospace"}}>
            {busy && !kindData ? "loading…"
              : `${total.toLocaleString()} changes · since ${since || "all"}` }
            {err && <span style={{color:"#e74c3c"}}> · {err}</span>}
          </div>
        </div>
        <div style={{display:"flex", gap:8, alignItems:"flex-end"}}>
          <_CacheBadge hit={cacheHit} ageS={cacheAge} busy={busy && !kindData}/>
          <label style={{display:"flex", flexDirection:"column", fontSize:10,
                         color:"var(--fg2,#888)", textTransform:"uppercase",
                         letterSpacing:0.5}}>
            window
            <select value={since}
                    onChange={e => setSince(e.target.value)}
                    style={{background:"var(--bg,#000)",
                            color:"var(--fg,#ddd)",
                            border:"1px solid var(--border,#2a2a2a)",
                            borderRadius:3, padding:"2px 6px",
                            fontSize:11, fontFamily:"monospace"}}>
              <option value="1h">last hour</option>
              <option value="24h">24 hours</option>
              <option value="1day">1 day</option>
              <option value="7day">7 days</option>
              <option value="30day">30 days</option>
              <option value="">all time</option>
            </select>
          </label>
        </div>
      </header>

      <div style={{display:"grid",
                   gridTemplateColumns:"minmax(280px, 1fr) minmax(280px, 1.4fr)",
                   gap:14}}>
        {/* sparkline panel */}
        <section style={{border:"1px solid var(--border,#2a2a2a)",
                         borderRadius:6, padding:10,
                         background:"var(--bg,#000)"}}>
          <div style={{fontSize:10, textTransform:"uppercase",
                       color:"var(--fg2,#888)", letterSpacing:0.5,
                       marginBottom:6}}>
            hourly · {hourly.length} bucket{hourly.length === 1 ? "" : "s"}
          </div>
          <_SparkLine hourly={hourly}/>
          <div style={{marginTop:6, fontSize:9, color:"var(--fg2,#888)",
                       fontFamily:"monospace",
                       display:"flex", justifyContent:"space-between"}}>
            <span>{hourly[0]?.key?.slice(11, 16) || "—"}</span>
            <span>{hourly[hourly.length - 1]?.key?.slice(11, 16) || "—"}</span>
          </div>
        </section>

        {/* breakdown panel */}
        <section style={{border:"1px solid var(--border,#2a2a2a)",
                         borderRadius:6, padding:10,
                         background:"var(--bg,#000)"}}>
          <div style={{display:"flex", justifyContent:"space-between",
                       marginBottom:8, alignItems:"center"}}>
            <div style={{fontSize:10, textTransform:"uppercase",
                         color:"var(--fg2,#888)", letterSpacing:0.5}}>
              top {breakdownMode === "kind" ? "kinds" : "folders"}
            </div>
            <div role="tablist" style={{display:"flex", gap:0,
                                        border:"1px solid var(--border,#2a2a2a)",
                                        borderRadius:4, overflow:"hidden"}}>
              {["kind","folder"].map(m => (
                <button key={m}
                        onClick={() => setBreakdownMode(m)}
                        role="tab"
                        aria-selected={breakdownMode === m}
                        style={{background: breakdownMode === m
                                            ? "var(--accent,#39ff14)"
                                            : "transparent",
                                color: breakdownMode === m
                                       ? "var(--bg,#000)"
                                       : "var(--fg2,#888)",
                                border:0, padding:"2px 8px",
                                fontSize:10, cursor:"pointer",
                                textTransform:"uppercase",
                                letterSpacing:0.5,
                                fontFamily:"monospace"}}>
                  {m}
                </button>
              ))}
            </div>
          </div>
          <_BarList rows={rightRows} maxCount={rightMax} fmtKey={rightFmt}/>
        </section>
      </div>

      <footer style={{marginTop:8, fontSize:9, color:"var(--fg2,#888)",
                      fontFamily:"monospace", display:"flex",
                      justifyContent:"space-between"}}>
        <span>auto-refresh · {Math.round((refreshMs || 0) / 1000)}s</span>
        <span>{kindData?.recipe_cid && `cid ${kindData.recipe_cid.slice(0,12)}`}</span>
      </footer>
    </div>
  );
}

// ── CARD_KIND_REGISTRY entry (paste into app.jsx near line 487) ────────────
// cleanly_rollup: {
//   label: "Cleanly Rollup",
//   fetch: ({ data }) => ({
//     kind: "cleanly-rollup",
//     since: data?.since || "1day",
//     refreshMs: data?.refreshMs ?? 60_000,
//   }),
//   render: (rec) => (
//     <CleanlyRollupCard initialSince={rec.since}
//                        refreshMs={rec.refreshMs}/>
//   ),
// },
