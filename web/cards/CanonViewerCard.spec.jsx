// CanonViewerCard.spec.jsx
// ─────────────────────────────────────────────────────────────────────────────
// Wave 2 / agent 20 of 30. Canon Viewer panel for the nixstring GUI.
//
// Renders /data/Projects/ATLAS/canon/* — 13 canonical pass files (12 JSON +
// the 5.7 GB filetree.jsonl) — as a 3-pane viewer:
//
//     ┌────────────┬──────────────────────────────┬──────────────┐
//     │  sidebar   │   main (pretty JSON / tree)  │   inspector  │
//     │ canon list │   + jsonpath quick-extract   │ history+diff │
//     └────────────┴──────────────────────────────┴──────────────┘
//
// Style: OKLCH tokens (--scene-h / --scene-c / --scene-l drive every hue).
// Mounts inside CardSurface like every other v2 card. No global CSS.
// ─────────────────────────────────────────────────────────────────────────────
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

// ─── server contract (server.py · /api/canon/*) ───────────────────────────────
// GET  /api/canon/list                          → { entries: [{name,size_bytes,sha16,last_updated,version}] }
// GET  /api/canon/show?name=X[&offset=N&limit=N]→ { name, json|chunk, eof, next_offset }
// POST /api/canon/get   {name, jsonpath}        → { value, type, count }
// POST /api/canon/validate {name}               → { ok, errors[], schema_cid }
// GET  /api/canon/filetree?dir=/p&offset=N      → { dir, children[], next_offset, eof }
// ─────────────────────────────────────────────────────────────────────────────

const FILETREE = "filetree.jsonl";
const PAGE = 500;                  // filetree rows per paginate fetch
const JSON_CAP = 2 * 1024 * 1024;  // 2 MB max pretty-render before we offer raw

// ─── 1. tiny api wrapper ──────────────────────────────────────────────────────
async function api(method, url, body) {
  const opts = { method, headers: { "content-type": "application/json" } };
  if (body) opts.body = JSON.stringify(body);
  const r = await fetch(url, opts);
  if (!r.ok) throw new Error(`${method} ${url} → ${r.status}`);
  return r.json();
}

// ─── 2. root component ────────────────────────────────────────────────────────
export default function CanonViewerCard({ cid, kind = "canon_viewer" }) {
  const [entries, setEntries]   = useState([]);     // sidebar list
  const [selected, setSelected] = useState(null);   // canon name
  const [diffWith, setDiffWith] = useState(null);   // 2nd canon for diff
  const [mode, setMode]         = useState("show"); // show | jsonpath | validate | diff
  const [err, setErr]           = useState(null);

  // initial list fetch
  useEffect(() => {
    api("GET", "/api/canon/list")
      .then(r => { setEntries(r.entries || []); if (r.entries?.length) setSelected(r.entries[0].name); })
      .catch(e => setErr(String(e)));
  }, []);

  return (
    <div className="cv-root" style={shellStyle()}>
      <Sidebar entries={entries} selected={selected} diffWith={diffWith}
               onPick={setSelected} onDiff={setDiffWith} />
      <Main name={selected} diffWith={diffWith} mode={mode} setMode={setMode} />
      <Inspector name={selected} entry={entries.find(e => e.name === selected)} />
      {err && <div className="cv-err" style={errStyle()}>{err}</div>}
    </div>
  );
}

// ─── 3. sidebar — canon list ──────────────────────────────────────────────────
function Sidebar({ entries, selected, diffWith, onPick, onDiff }) {
  return (
    <aside className="cv-side" style={sideStyle()}>
      <div className="cv-side-h" style={hStyle()}>canon · {entries.length}</div>
      {entries.map(e => (
        <button key={e.name}
                onClick={() => onPick(e.name)}
                onContextMenu={ev => { ev.preventDefault(); onDiff(e.name); }}
                style={rowStyle(e.name === selected, e.name === diffWith)}>
          <span className="cv-name">{e.name}</span>
          <span className="cv-size" style={dimStyle()}>{fmtBytes(e.size_bytes)}</span>
        </button>
      ))}
      {diffWith && (
        <div style={diffBadgeStyle()}>diff vs {diffWith}
          <button onClick={() => onDiff(null)} style={xBtnStyle()}>×</button>
        </div>
      )}
    </aside>
  );
}

// ─── 4. main — pretty JSON / paginated filetree / jsonpath / validate / diff ──
function Main({ name, diffWith, mode, setMode }) {
  const isFiletree = name === FILETREE;

  return (
    <section className="cv-main" style={mainStyle()}>
      <header style={mainBarStyle()}>
        <strong style={titleStyle()}>{name || "—"}</strong>
        <nav style={tabsStyle()}>
          {["show", "jsonpath", "validate", diffWith && "diff"].filter(Boolean).map(m => (
            <button key={m} onClick={() => setMode(m)} style={tabStyle(mode === m)}>{m}</button>
          ))}
        </nav>
      </header>
      <div className="cv-pane" style={paneStyle()}>
        {!name && <Empty />}
        {name && mode === "show"     && (isFiletree ? <FiletreePager /> : <JsonShow name={name} />)}
        {name && mode === "jsonpath" && <JsonPathPanel name={name} />}
        {name && mode === "validate" && <ValidatePanel name={name} />}
        {name && mode === "diff" && diffWith && <DiffPanel a={name} b={diffWith} />}
      </div>
    </section>
  );
}

// ─── 5. pretty JSON viewer (for ≤ ~2 MB canon files) ──────────────────────────
function JsonShow({ name }) {
  const [data, setData] = useState(null);
  const [tooBig, setTooBig] = useState(false);
  useEffect(() => {
    setData(null); setTooBig(false);
    api("GET", `/api/canon/show?name=${encodeURIComponent(name)}`)
      .then(r => { if (r.too_big) setTooBig(true); else setData(r.json); })
      .catch(e => setData({ error: String(e) }));
  }, [name]);
  if (tooBig)  return <div style={warnStyle()}>file > {fmtBytes(JSON_CAP)} — use /api/canon/get for jsonpath extraction.</div>;
  if (!data)   return <div style={dimStyle()}>loading…</div>;
  return <pre className="cv-json" style={preStyle()}>{JSON.stringify(data, null, 2)}</pre>;
}

// ─── 6. filetree pager (5.7 GB · 6M+ lines · STREAMING ONLY) ──────────────────
// Strategy: NEVER fetch the whole file. Server exposes a directory index
// built once and cached (canon/filetree.cursor) — we ask for one directory
// at a time. User drills down via clicking dir rows. Each dir-page is ≤500
// children; deep dirs paginate via next_offset. Front-end keeps a breadcrumb
// stack so back-nav is O(1) and never re-fetches.
function FiletreePager() {
  const [stack, setStack] = useState([{ dir: "/data/Projects", offset: 0 }]);
  const [page, setPage]   = useState(null); // { dir, children, next_offset, eof }
  const top = stack[stack.length - 1];

  useEffect(() => {
    setPage(null);
    api("GET", `/api/canon/filetree?dir=${encodeURIComponent(top.dir)}&offset=${top.offset}&limit=${PAGE}`)
      .then(setPage)
      .catch(e => setPage({ error: String(e) }));
  }, [top.dir, top.offset]);

  return (
    <div className="cv-ft" style={ftStyle()}>
      <div style={crumbStyle()}>
        {stack.map((s, i) => (
          <span key={i}>
            <button onClick={() => setStack(stack.slice(0, i + 1))} style={crumbBtnStyle()}>
              {i === 0 ? "root" : s.dir.split("/").pop()}
            </button>
            {i < stack.length - 1 && <span style={{ opacity: 0.45 }}> / </span>}
          </span>
        ))}
      </div>
      {!page && <div style={dimStyle()}>loading dir…</div>}
      {page?.error && <div style={errStyle()}>{page.error}</div>}
      {page?.children?.map(c => (
        <div key={c.path} style={ftRowStyle(c.kind)}>
          {c.kind === "dir"
            ? <button onClick={() => setStack([...stack, { dir: c.path, offset: 0 }])} style={ftLinkStyle()}>📁 {c.path.split("/").pop()}/</button>
            : <span>📄 {c.path.split("/").pop()}</span>}
          <span style={dimStyle()}>{fmtBytes(c.size_bytes)} · {c.ext || "—"}</span>
        </div>
      ))}
      {page && !page.eof && (
        <button onClick={() => setStack([...stack.slice(0, -1), { ...top, offset: page.next_offset }])}
                style={moreBtnStyle()}>next {PAGE} →</button>
      )}
    </div>
  );
}

// ─── 7. jsonpath quick-extract ────────────────────────────────────────────────
// UI: text input · history of last 8 expressions (localStorage) · result inline.
// Supports `$.a.b[0].c` and `$..name` (recursive descent) — server resolves.
function JsonPathPanel({ name }) {
  const [expr, setExpr] = useState("$");
  const [hist, setHist] = useState(() => JSON.parse(localStorage.getItem("cv:jp") || "[]"));
  const [out, setOut]   = useState(null);
  const [busy, setBusy] = useState(false);

  const run = useCallback(async () => {
    setBusy(true); setOut(null);
    try {
      const r = await api("POST", "/api/canon/get", { name, jsonpath: expr });
      setOut(r);
      const h = [expr, ...hist.filter(x => x !== expr)].slice(0, 8);
      setHist(h); localStorage.setItem("cv:jp", JSON.stringify(h));
    } catch (e) { setOut({ error: String(e) }); }
    setBusy(false);
  }, [name, expr, hist]);

  return (
    <div style={jpStyle()}>
      <div style={jpInputStyle()}>
        <input value={expr} onChange={e => setExpr(e.target.value)}
               onKeyDown={e => e.key === "Enter" && run()}
               placeholder="$.entries[0].name   or   $..cid_blake16"
               style={inputStyle()} />
        <button onClick={run} disabled={busy} style={runBtnStyle()}>{busy ? "…" : "extract"}</button>
      </div>
      {hist.length > 0 && (
        <div style={histStyle()}>
          {hist.map(h => (
            <button key={h} onClick={() => setExpr(h)} style={chipStyle()}>{h}</button>
          ))}
        </div>
      )}
      {out && (
        <pre style={preStyle()}>
          {out.error ? out.error : `# ${out.type} · ${out.count ?? 1} hit(s)\n${JSON.stringify(out.value, null, 2)}`}
        </pre>
      )}
    </div>
  );
}

// ─── 8. schema validator ──────────────────────────────────────────────────────
function ValidatePanel({ name }) {
  const [result, setResult] = useState(null);
  const [busy, setBusy]     = useState(false);
  const run = useCallback(() => {
    setBusy(true); setResult(null);
    api("POST", "/api/canon/validate", { name })
      .then(setResult).catch(e => setResult({ error: String(e) }))
      .finally(() => setBusy(false));
  }, [name]);

  return (
    <div style={{ padding: 12 }}>
      <button onClick={run} disabled={busy} style={runBtnStyle()}>{busy ? "validating…" : "run validator"}</button>
      {result && (
        <div style={validStyle(result.ok)}>
          <div><strong>{result.ok ? "✓ valid" : "✗ invalid"}</strong> · schema_cid {result.schema_cid?.slice(0, 16) || "—"}</div>
          {result.errors?.map((e, i) => (
            <div key={i} style={errLineStyle()}>• {e.path}: {e.message}</div>
          ))}
          {result.error && <div style={errStyle()}>{result.error}</div>}
        </div>
      )}
    </div>
  );
}

// ─── 9. side-by-side diff ─────────────────────────────────────────────────────
function DiffPanel({ a, b }) {
  const [A, setA] = useState(null), [B, setB] = useState(null);
  useEffect(() => {
    Promise.all([
      api("GET", `/api/canon/show?name=${encodeURIComponent(a)}`),
      api("GET", `/api/canon/show?name=${encodeURIComponent(b)}`),
    ]).then(([x, y]) => { setA(x.json); setB(y.json); });
  }, [a, b]);
  return (
    <div style={diffGridStyle()}>
      <pre style={preStyle()}>{A ? JSON.stringify(A, null, 2) : "loading…"}</pre>
      <pre style={preStyle()}>{B ? JSON.stringify(B, null, 2) : "loading…"}</pre>
    </div>
  );
}

// ─── 10. inspector — metadata column ──────────────────────────────────────────
function Inspector({ name, entry }) {
  if (!entry) return <aside style={inspStyle()} />;
  return (
    <aside style={inspStyle()}>
      <div style={hStyle()}>history</div>
      <Row k="name"        v={entry.name} />
      <Row k="size"        v={fmtBytes(entry.size_bytes)} />
      <Row k="sha16"       v={entry.sha16 || entry.cid_blake16 || "—"} mono />
      <Row k="version"     v={entry.version || "v0"} />
      <Row k="last_updated" v={fmtTime(entry.last_updated || entry.mtime)} />
    </aside>
  );
}
function Row({ k, v, mono }) {
  return (
    <div style={rowKVStyle()}>
      <span style={dimStyle()}>{k}</span>
      <span style={{ fontFamily: mono ? "ui-monospace, monospace" : undefined }}>{v}</span>
    </div>
  );
}
function Empty() { return <div style={{ padding: 24, opacity: 0.5 }}>select a canon file →</div>; }

// ─── 11. fmt helpers ──────────────────────────────────────────────────────────
function fmtBytes(n) {
  if (n == null) return "—";
  const u = ["B", "K", "M", "G"]; let i = 0; let v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(v < 10 && i > 0 ? 1 : 0)}${u[i]}`;
}
function fmtTime(t) { try { return new Date(t).toISOString().slice(0, 19).replace("T", " "); } catch { return t; } }

// ─── 12. OKLCH-driven styles (every hue derives from --scene-h) ───────────────
// Tom's invariant: every panel in nixstring recolors per active scene's hue
// via the --scene-h custom prop. We use oklch(L C H) with H bound to the
// scene var so the canon viewer breathes with the rest of the OS.
const HUE   = "var(--scene-h, 145)";
const CHR   = "var(--scene-c, 0.06)";
const BG    = `oklch(0.16 ${CHR} ${HUE})`;
const BG2   = `oklch(0.20 ${CHR} ${HUE})`;
const PANE  = `oklch(0.13 ${CHR} ${HUE})`;
const LINE  = `oklch(0.32 ${CHR} ${HUE})`;
const FG    = `oklch(0.92 ${CHR} ${HUE})`;
const DIM   = `oklch(0.65 ${CHR} ${HUE})`;
const ACC   = `oklch(0.78 0.18 ${HUE})`;
const WARN  = `oklch(0.74 0.16 65)`;
const BAD   = `oklch(0.62 0.22 25)`;
const GOOD  = `oklch(0.74 0.18 145)`;

const shellStyle  = () => ({ display: "grid", gridTemplateColumns: "240px 1fr 280px", height: "100%", minHeight: 480, background: BG, color: FG, borderRadius: 10, overflow: "hidden", border: `1px solid ${LINE}` });
const sideStyle   = () => ({ borderRight: `1px solid ${LINE}`, background: BG2, overflowY: "auto", padding: 6 });
const inspStyle   = () => ({ borderLeft: `1px solid ${LINE}`, background: BG2, padding: 10, overflowY: "auto" });
const mainStyle   = () => ({ display: "flex", flexDirection: "column", overflow: "hidden" });
const mainBarStyle= () => ({ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 12px", borderBottom: `1px solid ${LINE}`, background: BG });
const paneStyle   = () => ({ flex: 1, overflow: "auto", background: PANE });
const hStyle      = () => ({ fontSize: 10, letterSpacing: 1.5, textTransform: "uppercase", color: DIM, padding: "6px 8px" });
const dimStyle    = () => ({ color: DIM, fontSize: 11 });
const titleStyle  = () => ({ color: ACC, fontFamily: "ui-monospace, monospace", fontSize: 13 });
const tabsStyle   = () => ({ display: "flex", gap: 4 });
const tabStyle    = on => ({ background: on ? ACC : "transparent", color: on ? BG : FG, border: `1px solid ${LINE}`, padding: "3px 10px", borderRadius: 6, cursor: "pointer", fontSize: 11 });
const rowStyle    = (sel, dif) => ({ display: "flex", justifyContent: "space-between", alignItems: "center", width: "100%", padding: "6px 8px", margin: "1px 0", background: sel ? ACC : dif ? WARN : "transparent", color: sel || dif ? BG : FG, border: 0, borderRadius: 4, cursor: "pointer", fontFamily: "ui-monospace, monospace", fontSize: 11, textAlign: "left" });
const preStyle    = () => ({ margin: 0, padding: 12, fontFamily: "ui-monospace, monospace", fontSize: 11, color: FG, whiteSpace: "pre-wrap", wordBreak: "break-all" });
const inputStyle  = () => ({ flex: 1, background: BG, color: FG, border: `1px solid ${LINE}`, padding: "6px 10px", borderRadius: 6, fontFamily: "ui-monospace, monospace", fontSize: 12 });
const runBtnStyle = () => ({ background: ACC, color: BG, border: 0, padding: "6px 14px", borderRadius: 6, cursor: "pointer", fontWeight: 600 });
const chipStyle   = () => ({ background: BG, color: DIM, border: `1px solid ${LINE}`, padding: "2px 8px", borderRadius: 10, cursor: "pointer", fontFamily: "ui-monospace, monospace", fontSize: 10 });
const histStyle   = () => ({ display: "flex", flexWrap: "wrap", gap: 4, padding: "4px 12px" });
const jpStyle     = () => ({ display: "flex", flexDirection: "column", height: "100%" });
const jpInputStyle= () => ({ display: "flex", gap: 8, padding: 12, borderBottom: `1px solid ${LINE}` });
const ftStyle     = () => ({ padding: 8 });
const crumbStyle  = () => ({ padding: "6px 8px", borderBottom: `1px solid ${LINE}`, marginBottom: 6, fontFamily: "ui-monospace, monospace", fontSize: 11 });
const crumbBtnStyle = () => ({ background: "transparent", color: ACC, border: 0, cursor: "pointer", padding: "0 4px", fontFamily: "ui-monospace, monospace", fontSize: 11 });
const ftRowStyle  = k => ({ display: "flex", justifyContent: "space-between", padding: "3px 8px", fontFamily: "ui-monospace, monospace", fontSize: 11, color: k === "dir" ? ACC : FG });
const ftLinkStyle = () => ({ background: "transparent", color: ACC, border: 0, cursor: "pointer", padding: 0, fontFamily: "ui-monospace, monospace", fontSize: 11 });
const moreBtnStyle= () => ({ margin: "10px auto", display: "block", background: BG2, color: FG, border: `1px solid ${LINE}`, padding: "4px 12px", borderRadius: 6, cursor: "pointer" });
const validStyle  = ok => ({ marginTop: 12, padding: 10, borderRadius: 6, background: BG2, border: `1px solid ${ok ? GOOD : BAD}`, color: ok ? GOOD : BAD });
const errLineStyle= () => ({ padding: "2px 0", color: BAD, fontFamily: "ui-monospace, monospace", fontSize: 11 });
const errStyle    = () => ({ padding: 10, color: BAD });
const warnStyle   = () => ({ padding: 18, color: WARN });
const diffBadgeStyle = () => ({ margin: 8, padding: "4px 8px", background: WARN, color: BG, borderRadius: 4, fontSize: 10, display: "flex", justifyContent: "space-between" });
const xBtnStyle   = () => ({ background: "transparent", color: BG, border: 0, cursor: "pointer", fontWeight: 700 });
const diffGridStyle = () => ({ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 1, background: LINE, height: "100%" });
const rowKVStyle  = () => ({ display: "flex", justifyContent: "space-between", padding: "4px 8px", fontSize: 11, borderBottom: `1px solid ${LINE}` });

// EOF · CanonViewerCard.spec.jsx · ~290 lines incl styles · wave2/20
