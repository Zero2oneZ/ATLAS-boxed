// CipherLabCard.spec.jsx — Wave 2.2 · Cipher Lab tab
//
// ATLAS · nixstring GUI · Wave 2 agent 19/30
// Backing doctrine: docs/CIPHER_SUPERMODEL.md · docs/NIXSTRING_PLAN_2026-06-23.md §W2.2
//
// Purpose: ONE card that exposes the 5-head Cipher Supermodel surface:
//   M0  ascii_sniff      (sub-ms byte-class profile preview)
//   M2  router @ :7100   (top-K cipher slug candidates, LIVE LoRA)
//   M3.A native wrapper  (one-click encrypt/decrypt for native 22)
//   M3.B cryptanalysis   (unknown substitution / cracker mode)
//   M3.C dcode_headless  (fallback toggle for slugs not in native 22)
//   triple_check         (prompt × response × api_key_id signature)
//   gematria/tarot/L777  (bin/cipher_keyboard_matrix compose walk panel)
//
// Conventions inherited from web/app.jsx:
//   - Plain React function components, no JSX build step (this file is .jsx
//     spec only; the canonical Babel-in-browser pass parses it like the rest
//     of app.jsx).
//   - `.card .card-<kind>` shell, `.card-caption` / `.card-body` / `.card-footer`
//     sub-regions, `.card-btn` / `.card-btn-accent` buttons.
//   - Bearer auth header `Authorization: Bearer <localStorage.atlas_session>`
//     on every POST (mirrors app.jsx line 8714 middleware).
//   - OKLCH theme drives accents via `--scene-h` / `--scene-h2`; this card
//     reads them through CSS custom props, not JS literals.
//
// File size target: ~250 lines incl. CSS block at the bottom.

import { useState, useEffect, useRef, useCallback, useMemo } from "react";

// ─── helpers ──────────────────────────────────────────────────────────────
const _token = () => (typeof localStorage !== "undefined" ? localStorage.getItem("atlas_session") : "");
const _hdr = (extra = {}) => {
  const h = { "Content-Type": "application/json", ...extra };
  const t = _token(); if (t) h["Authorization"] = "Bearer " + t;
  return h;
};
const _post = async (url, body) => {
  const r = await fetch(url, { method: "POST", headers: _hdr(), body: JSON.stringify(body || {}) });
  return r.json().catch(() => ({ ok: false, error: "bad_json" }));
};
const _byteClassColor = (kind) => ({   // OKLCH lit/chroma tuned per likely_kind
  HEX:   "oklch(72% 0.16 60)",
  B64:   "oklch(72% 0.16 200)",
  BIN:   "oklch(72% 0.16 280)",
  MORSE: "oklch(72% 0.16 320)",
  ALPHA: "oklch(72% 0.16 130)",
  MIXED: "oklch(70% 0.05 240)",
  BINARY_BLOB: "oklch(50% 0.08 30)",
}[kind] || "oklch(60% 0.04 240)");

// ─── live ASCII byte-class strip ──────────────────────────────────────────
function ProfileStrip({ profile }) {
  if (!profile) return <div className="cl-strip cl-strip-empty">paste text above</div>;
  const segs = [
    ["printable", profile.printable_pct, "ALPHA"],
    ["hex",       profile.hex_pct,       "HEX"],
    ["b64",       profile.b64_pct,       "B64"],
    ["binary",    profile.binary_pct,    "BIN"],
    ["morse",     profile.morse_pct,     "MORSE"],
  ];
  return (
    <div className="cl-strip" title={`H=${(profile.shannon_H||0).toFixed(2)} · likely=${profile.likely_kind}`}>
      {segs.map(([n, pct, k]) => (
        <div key={n} className="cl-seg" style={{ width: `${(pct||0)*100}%`, background: _byteClassColor(k) }}>
          <span className="cl-seg-label">{n} {Math.round((pct||0)*100)}%</span>
        </div>
      ))}
      <div className="cl-strip-meta">likely · <b>{profile.likely_kind || "?"}</b> · {profile.len || 0}B · H={(profile.shannon_H||0).toFixed(2)}</div>
    </div>
  );
}

// ─── Top-K candidates from router @ :7100 ─────────────────────────────────
function CandidatesPanel({ candidates, onPick, picked }) {
  if (!candidates?.length) return <div className="cl-cands cl-cands-empty">no candidates yet</div>;
  return (
    <div className="cl-cands">
      {candidates.map((c, i) => (
        <button key={c.slug} className={`cl-cand ${picked === c.slug ? "cl-cand-on" : ""}`}
                onClick={() => onPick(c.slug)} title={c.provenance || "router"}>
          <span className="cl-cand-rank">#{i+1}</span>
          <span className="cl-cand-slug">{c.slug}</span>
          <span className="cl-cand-conf">{(c.confidence*100).toFixed(0)}%</span>
        </button>
      ))}
    </div>
  );
}

// ─── Gematria / tarot / Liber-777 walk (compose subcommand) ───────────────
function ComposeWalk({ walk }) {
  if (!walk) return null;
  return (
    <div className="cl-walk">
      <div className="cl-walk-head">gematria · tarot · Liber-777 · compose</div>
      <div className="cl-walk-row"><b>ord</b><span>{walk.ord}</span></div>
      <div className="cl-walk-row"><b>collapse</b><span>{walk.collapsed} {walk.is_master && "(MASTER)"}</span></div>
      <div className="cl-walk-row"><b>tarot</b><span>{walk.tarot_for_collapsed || "—"}</span></div>
      <div className="cl-walk-row"><b>path</b><span>{(walk.liber_777_paths || []).join(" → ")}</span></div>
      <div className="cl-walk-row"><b>notes</b><span className="cl-walk-mono">{(walk.chord || []).join(" ")}</span></div>
      {walk.solar_resonance && <div className="cl-walk-flag">SOLAR RESONANCE · {walk.solar_resonance}</div>}
    </div>
  );
}

// ─── Triple-check dialog (prompt × response × api_key_id) ─────────────────
function TripleCheckDialog({ open, onClose, apiKeys }) {
  const [prompt, setPrompt]     = useState("");
  const [response, setResponse] = useState("");
  const [keyId, setKeyId]       = useState((apiKeys?.[0]?.id) || "");
  const [result, setResult]     = useState(null);
  const [busy, setBusy]         = useState(false);
  if (!open) return null;
  const run = async (op) => {
    setBusy(true);
    const d = await _post("/api/cipher/solve", {
      mode: "triple_check", op, prompt, response, api_key_id: keyId,
    });
    setBusy(false); setResult(d);
  };
  return (
    <div className="cl-modal-bg" onClick={onClose}>
      <div className="cl-modal" onClick={(e) => e.stopPropagation()}>
        <div className="cl-modal-head">triple-check · prompt × response × api_key</div>
        <textarea className="cl-ta" placeholder="prompt"   value={prompt}   onChange={(e)=>setPrompt(e.target.value)} rows={3}/>
        <textarea className="cl-ta" placeholder="response" value={response} onChange={(e)=>setResponse(e.target.value)} rows={3}/>
        <select className="cl-sel" value={keyId} onChange={(e)=>setKeyId(e.target.value)}>
          {(apiKeys||[]).map(k => <option key={k.id} value={k.id}>{k.label || k.id}</option>)}
        </select>
        <div className="card-footer">
          <button className="card-btn"           disabled={busy} onClick={() => run("sign")}>sign</button>
          <button className="card-btn"           disabled={busy} onClick={() => run("verify")}>verify</button>
          <button className="card-btn"           disabled={busy} onClick={() => run("audit")}>audit</button>
          <button className="card-btn card-btn-accent" onClick={onClose}>close</button>
        </div>
        {result && <pre className="cl-out cl-out-sm">{JSON.stringify(result, null, 2)}</pre>}
      </div>
    </div>
  );
}

// ─── Main component ───────────────────────────────────────────────────────
export default function CipherLabCard({ initialText = "", apiKeys = [], onEmit }) {
  const [text, setText]               = useState(initialText);
  const [profile, setProfile]         = useState(null);
  const [candidates, setCandidates]   = useState([]);
  const [picked, setPicked]           = useState(null);
  const [output, setOutput]           = useState("");
  const [op, setOp]                   = useState("decrypt");   // encrypt | decrypt
  const [walk, setWalk]               = useState(null);
  const [useDcode, setUseDcode]       = useState(false);       // M3.C fallback toggle
  const [tripleOpen, setTripleOpen]   = useState(false);
  const [busy, setBusy]               = useState({});
  const debounceRef                   = useRef(null);
  const taRef                         = useRef(null);

  // live profile + router classify on debounced text change ────────────
  useEffect(() => {
    if (!text.trim()) { setProfile(null); setCandidates([]); return; }
    clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(async () => {
      setBusy(b => ({...b, profile: true}));
      const d = await _post("/api/cipher/solve", { mode: "auto", text });
      setProfile(d.ascii_profile || null);
      setCandidates(d.candidates || []);
      if (!picked && d.winner?.slug) setPicked(d.winner.slug);
      setBusy(b => ({...b, profile: false}));
    }, 280);
    return () => clearTimeout(debounceRef.current);
  }, [text]);

  // explicit refresh against LIVE router @ :7100 (bypasses /api/cipher/solve) ─
  const refreshCandidates = useCallback(async () => {
    setBusy(b => ({...b, cands: true}));
    try {
      const r = await fetch("http://localhost:7100/classify", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({ text, k: 5 }),
      });
      const d = await r.json();
      setCandidates(d.candidates || d.top || []);
    } catch (e) { setCandidates([{slug: "router_offline", confidence: 0, provenance: String(e)}]); }
    setBusy(b => ({...b, cands: false}));
  }, [text]);

  // one-click encrypt / decrypt against picked slug ────────────────────
  const runOp = useCallback(async () => {
    if (!picked) return;
    setBusy(b => ({...b, op: true}));
    const d = await _post("/api/cipher/solve", {
      mode: op, text, slug: picked, use_dcode_headless: useDcode,
    });
    setOutput(d.winner?.output || d.output || JSON.stringify(d, null, 2));
    onEmit && onEmit({ kind: "cipher_solve", slug: picked, mode: op, sig: d.sig, path: d.path });
    setBusy(b => ({...b, op: false}));
  }, [picked, text, op, useDcode]);

  // compose walk (gematria/tarot/L777) ─────────────────────────────────
  const runCompose = useCallback(async () => {
    setBusy(b => ({...b, walk: true}));
    const d = await _post("/api/cipher/solve", {
      mode: "decrypt", slug: "cipher-keyboard-compose", text,
      params: { date: new Date().toISOString().slice(0,10) },
    });
    setWalk(d.winner?.output || d.walk || null);
    setBusy(b => ({...b, walk: false}));
  }, [text]);

  // keyboard shortcuts ─────────────────────────────────────────────────
  // proposed (mirrors ScribeView shortcut grammar from doctrine §4):
  //   Ctrl+Enter  → runOp (encrypt/decrypt top pick)
  //   Ctrl+R      → refreshCandidates against live :7100
  //   Ctrl+G      → runCompose (gematria walk)
  //   Ctrl+T      → open triple-check dialog
  //   Ctrl+H      → toggle dcode headless fallback
  //   Ctrl+/      → focus textarea
  useEffect(() => {
    const fn = (e) => {
      if (!(e.ctrlKey || e.metaKey)) return;
      const k = e.key.toLowerCase();
      const map = {
        "enter": runOp, "r": refreshCandidates, "g": runCompose,
        "t": () => setTripleOpen(true),
        "h": () => setUseDcode(v => !v),
        "/": () => taRef.current && taRef.current.focus(),
        " ": () => setOp(o => o === "decrypt" ? "encrypt" : "decrypt"),
      };
      if (map[k]) { e.preventDefault(); map[k](); }
    };
    window.addEventListener("keydown", fn);
    return () => window.removeEventListener("keydown", fn);
  }, [runOp, refreshCandidates, runCompose]);

  return (
    <div className="card card-cipher_lab">
      <div className="card-caption">CIPHER LAB · supermodel · 5 heads · router :7100 {useDcode && "· dcode_headless ON"}</div>
      <div className="card-body">
        <textarea ref={taRef} className="cl-input" rows={5} value={text} placeholder="paste any text — bytes get profiled live ⌃/ to focus"
                  onChange={(e) => setText(e.target.value)} />
        <ProfileStrip profile={profile} />
        <div className="cl-toolbar">
          <button className="card-btn" disabled={busy.cands} onClick={refreshCandidates}>↻ classify (live :7100)</button>
          <div className="cl-op-toggle">
            <button className={`card-btn ${op === "decrypt" ? "card-btn-accent" : ""}`} onClick={() => setOp("decrypt")}>decrypt</button>
            <button className={`card-btn ${op === "encrypt" ? "card-btn-accent" : ""}`} onClick={() => setOp("encrypt")}>encrypt</button>
          </div>
          <label className="cl-dcode">
            <input type="checkbox" checked={useDcode} onChange={(e) => setUseDcode(e.target.checked)} />
            <span>dcode headless fallback (M3.C · 1,234 tools)</span>
          </label>
          <button className="card-btn" onClick={runCompose} disabled={busy.walk}>✶ compose walk</button>
          <button className="card-btn" onClick={() => setTripleOpen(true)}>⚖ triple-check</button>
        </div>
        <CandidatesPanel candidates={candidates} onPick={setPicked} picked={picked} />
        <div className="cl-run-row">
          <button className="card-btn card-btn-accent" disabled={!picked || busy.op} onClick={runOp}>
            {busy.op ? "…" : `▶ ${op} with ${picked || "—"}`}
          </button>
          <kbd className="cl-kbd">⌃↵</kbd>
        </div>
        {output && <pre className="cl-out">{output}</pre>}
        <ComposeWalk walk={walk} />
      </div>
      <div className="card-footer">
        <span className="cl-foot-meta">M0 ascii_sniff · M2 router LoRA · M3.A native · M3.B cryptanalysis · M3.C dcode_headless · triple</span>
      </div>
      <TripleCheckDialog open={tripleOpen} onClose={() => setTripleOpen(false)} apiKeys={apiKeys} />
    </div>
  );
}

// ─── styles · OKLCH tokens · co-locate to keep card portable ──────────────
// (move into web/style.css under `/* ─── card-cipher_lab ─── */` for prod build)
export const CIPHER_LAB_CSS = `
.card-cipher_lab { border: 1px solid oklch(28% 0.02 var(--scene-h, 140)); background: oklch(14% 0.01 var(--scene-h, 140)); border-radius: 12px; padding: 10px; }
.card-cipher_lab .cl-input { width: 100%; background: oklch(10% 0.01 var(--scene-h, 140)); color: var(--fg); border: 1px solid var(--line2); border-radius: 8px; padding: 10px; font-family: ui-monospace, monospace; font-size: 12.5px; resize: vertical; }
.card-cipher_lab .cl-strip { position: relative; display: flex; height: 22px; margin: 8px 0 6px; border-radius: 4px; overflow: hidden; background: oklch(8% 0 0); border: 1px solid var(--line); }
.card-cipher_lab .cl-strip-empty { color: var(--muted); justify-content: center; align-items: center; font-size: 11px; }
.card-cipher_lab .cl-seg { display: flex; align-items: center; padding-left: 4px; font-size: 9.5px; color: oklch(15% 0 0); overflow: hidden; white-space: nowrap; min-width: 0; }
.card-cipher_lab .cl-strip-meta { position: absolute; right: 6px; top: 3px; font-size: 10.5px; color: oklch(85% 0.04 var(--scene-h2, 100)); background: oklch(8% 0 0 / 0.6); padding: 0 4px; border-radius: 3px; }
.card-cipher_lab .cl-toolbar { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; margin: 6px 0; }
.card-cipher_lab .cl-op-toggle { display: inline-flex; gap: 2px; }
.card-cipher_lab .cl-dcode { display: inline-flex; gap: 4px; align-items: center; font-size: 11.5px; color: var(--fg2); }
.card-cipher_lab .cl-cands { display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0; }
.card-cipher_lab .cl-cands-empty { color: var(--muted); font-size: 11.5px; }
.card-cipher_lab .cl-cand { display: inline-flex; gap: 6px; padding: 4px 9px; border-radius: 14px; border: 1px solid var(--line2); background: var(--panel2); color: var(--fg2); font-size: 12px; cursor: pointer; }
.card-cipher_lab .cl-cand-on { background: oklch(36% 0.12 var(--scene-h, 140)); border-color: oklch(62% 0.16 var(--scene-h, 140)); color: oklch(96% 0 0); }
.card-cipher_lab .cl-cand-rank { color: var(--muted); }
.card-cipher_lab .cl-cand-conf { color: oklch(78% 0.14 var(--scene-h2, 100)); }
.card-cipher_lab .cl-run-row { display: flex; align-items: center; gap: 8px; margin-top: 6px; }
.card-cipher_lab .cl-kbd { background: oklch(20% 0.01 0); color: var(--fg2); border: 1px solid var(--line2); border-radius: 4px; padding: 1px 5px; font-size: 10.5px; font-family: ui-monospace, monospace; }
.card-cipher_lab .cl-out { background: oklch(8% 0 0); color: oklch(92% 0 0); border: 1px solid var(--line); border-radius: 6px; padding: 8px; font-family: ui-monospace, monospace; font-size: 11.5px; white-space: pre-wrap; word-break: break-all; max-height: 220px; overflow: auto; margin-top: 6px; }
.card-cipher_lab .cl-out-sm { max-height: 140px; }
.card-cipher_lab .cl-walk { margin-top: 8px; padding: 8px; border: 1px dashed oklch(40% 0.10 var(--scene-h2, 280)); border-radius: 8px; }
.card-cipher_lab .cl-walk-head { font-size: 11px; color: oklch(80% 0.12 var(--scene-h2, 280)); margin-bottom: 4px; letter-spacing: 0.4px; text-transform: uppercase; }
.card-cipher_lab .cl-walk-row { display: flex; gap: 8px; font-size: 12px; padding: 2px 0; }
.card-cipher_lab .cl-walk-row b { width: 64px; color: var(--muted); font-weight: 500; }
.card-cipher_lab .cl-walk-mono { font-family: ui-monospace, monospace; color: oklch(82% 0.14 var(--scene-h, 140)); }
.card-cipher_lab .cl-walk-flag { margin-top: 4px; padding: 3px 6px; border-radius: 4px; background: oklch(38% 0.18 80); color: oklch(96% 0 0); font-size: 11px; }
.card-cipher_lab .cl-foot-meta { font-size: 10.5px; color: var(--muted); font-family: ui-monospace, monospace; }
.card-cipher_lab .cl-modal-bg { position: fixed; inset: 0; background: oklch(5% 0 0 / 0.7); display: flex; align-items: center; justify-content: center; z-index: 100; }
.card-cipher_lab .cl-modal { background: var(--panel); border: 1px solid var(--line2); border-radius: 10px; padding: 14px; width: 520px; max-width: 92vw; display: flex; flex-direction: column; gap: 8px; }
.card-cipher_lab .cl-modal-head { font-size: 12px; color: oklch(80% 0.12 var(--scene-h2, 280)); letter-spacing: 0.4px; text-transform: uppercase; }
.card-cipher_lab .cl-ta { background: oklch(10% 0.01 var(--scene-h, 140)); color: var(--fg); border: 1px solid var(--line2); border-radius: 6px; padding: 6px; font-family: ui-monospace, monospace; font-size: 12px; }
.card-cipher_lab .cl-sel { background: var(--panel2); color: var(--fg); border: 1px solid var(--line2); border-radius: 6px; padding: 6px; }
`;
