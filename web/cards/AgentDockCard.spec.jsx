// AgentDockCard.spec.jsx — Wave 2.3 · Agent Dock sidebar component
// nixstring GUI · sidebar dock at 260px width (per §4 UI conventions)
//
// Doctrine ties:
//   - §4 row 5 · "Sidebar 260px · Main flex · Chat max-w 760px"
//   - §4 row 6 · `.card .card-<kind>` · radius 8-14px · accent borders
//   - §4 row 7 · default accent #39ff14 lime · second accent per project (--scene-h)
//   - §4 row 2 · CardSurface universal renderer · symbolic dispatch on cids
//   - §5 row 4 · per-tenant scope · tenant=main default · _safe_tenant respected
//   - §5 row 7 · graceful degrade · every backend bin returns "missing dep"
//   - §6 W2.3 deps · /api/agent/{list,dispatch,status,scope_check} are NEW
//
// This file is a SPEC: declarative shape + the JSX skeleton.
// The compiled component goes into web/app.jsx CARD_TYPES["agent_dock"] = AgentDock.

import React, { useEffect, useState, useMemo, useCallback } from "react";

// ─── §1 · TEMPLATE PALETTE ──────────────────────────────────────────────────
// Color-coded by template (per spec point 6).  OKLCH so it composes with the
// per-tenant --scene-h cascade · each template gets a fixed hue · the L/C
// follow the active theme.  When a new orc kind is minted (e.g. heimdall,
// themis, hekate, hermes, daedalus) it auto-falls back to FALLBACK_HUE if
// not listed — log via console.warn so we know to extend this table.
export const TEMPLATE_HUES = {
  forge:   { h: 235, label: "blue",    role: "builder" },    // FORGE  · build / mint
  lurker:  { h: 140, label: "green",   role: "observer" },   // LURKER · watch / parse
  grub:    { h:  35, label: "orange",  role: "ingest" },     // GRUB   · ingest / chew
  grim:    { h: 285, label: "purple",  role: "moderator" },  // GRIM   · enforce / cull
  shader:  { h: 330, label: "pink",    role: "render" },     // SHADER · paint / age
  krak:    { h: 190, label: "teal",    role: "extract" },    // KRAK   · break / extract
  heimdall:{ h:  55, label: "gold",    role: "gatekeeper" }, // HEIMDALL · KYC
  themis:  { h:  10, label: "scarlet", role: "treasury" },   // THEMIS  · money
  hekate:  { h: 260, label: "indigo",  role: "materials" },  // HEKATE  · materials
  hermes:  { h:  85, label: "lime",    role: "temporal" },   // HERMES-CRONOS · time-media
  daedalus:{ h: 310, label: "magenta", role: "compositor" }, // DAEDALUS · stack-paint
  athena:  { h: 215, label: "azure",   role: "research" },   // ATHENA  · research
  janus:   { h:   0, label: "neutral", role: "auth" },       // JANUS   · cookies
  argus:   { h: 165, label: "mint",    role: "browser" },    // ARGUS   · browse
};
const FALLBACK_HUE = { h: 220, label: "slate", role: "unknown" };

// ─── §2 · STATUS GLYPHS ─────────────────────────────────────────────────────
// Status from /api/intel/list comes back as one of: live · idle · error · busy.
// Show a 6px dot + a single-glyph mark.  No emoji (per global doctrine).
const STATUS_STYLE = {
  live:  { dot: "#39ff14", glyph: "*",  label: "live (heartbeat <60s)" },
  busy:  { dot: "#ffaa00", glyph: "~",  label: "running task"          },
  idle:  { dot: "#888888", glyph: ".",  label: "no recent activity"    },
  error: { dot: "#ff3838", glyph: "!",  label: "last run errored"      },
};

// ─── §3 · PERMISSION BADGES (gate preview per spec point 7) ─────────────────
// Hover preview · driven by scope-check.  Three states:
//   ALLOWED       → action's args fall inside agent.scope_paths
//   REQUIRES_CONSENT → action's args touch a sibling scope (Tom-approval)
//   DENIED        → outside any tenant/scope · backend will reject
// The actual gate runs server-side via /api/agent/scope_check before dispatch.
const PERM_STYLE = {
  ALLOWED:          { bg: "rgba(57,255,20,0.12)",  fg: "#39ff14", border: "#2d7d24" },
  REQUIRES_CONSENT: { bg: "rgba(255,170,0,0.14)",  fg: "#ffaa00", border: "#9d6b00" },
  DENIED:           { bg: "rgba(255,56,56,0.14)",  fg: "#ff3838", border: "#7d1f1f" },
};

// ─── §4 · POLL INTERVAL (spec point 1) ──────────────────────────────────────
const POLL_MS = 10_000;

// ─── §5 · MAIN COMPONENT ────────────────────────────────────────────────────
export default function AgentDock({ tenant = "main", onDispatch }) {
  const [agents,     setAgents]     = useState([]);
  const [selected,   setSelected]   = useState(null);   // agent_cid
  const [outboxOpen, setOutboxOpen] = useState({});     // {agent_cid: bool}
  const [permCache,  setPermCache]  = useState({});     // {"<aid>:<bin>:<argsig>": "ALLOWED"|...}
  const [error,      setError]      = useState(null);

  // ─── 5a · poll /api/intel/list every 10s ───────────────────────────────────
  useEffect(() => {
    let stop = false;
    const tick = async () => {
      try {
        const r = await fetch(`/api/intel/list?tenant=${encodeURIComponent(tenant)}`);
        const j = await r.json();
        if (stop) return;
        if (j.ok === false) throw new Error(j.error || "intel/list failed");
        // Expected shape per Wave 2 agent #10:
        //   { ok, agents: [ { agent_cid, human_name, template, scope_paths[],
        //                     owned_bins[], status, last_seen_iso,
        //                     outbox: [ {ts, kind, summary, ok, path?} ... ] } ] }
        setAgents(j.agents || []);
        setError(null);
      } catch (e) { if (!stop) setError(String(e.message || e)); }
    };
    tick(); const id = setInterval(tick, POLL_MS);
    return () => { stop = true; clearInterval(id); };
  }, [tenant]);

  // ─── 5b · render ───────────────────────────────────────────────────────────
  return (
    <aside className="card card-agent-dock" data-kind="agent_dock" data-tenant={tenant}
           style={{ width: 260, /* §4 row 5 sidebar width */
                    borderRadius: 12, /* §4 row 6 */
                    borderLeft: "2px solid var(--scene-h, #39ff14)" /* §4 row 4 + 7 */ }}>
      <header className="agent-dock-head">
        <span className="agent-dock-title">AGENTS</span>
        <span className="agent-dock-count">{agents.length}</span>
        <button className="btn-runall" title="bin/atlas_agent runall daemon"
                onClick={() => fetch("/api/agent/runall", { method: "POST" })}>
          run all
        </button>
      </header>
      {error && <div className="agent-dock-err">! {error}</div>}

      <ul className="agent-dock-tiles">
        {agents.map(a => (
          <AgentTile key={a.agent_cid} agent={a}
                     hue={TEMPLATE_HUES[a.template] || FALLBACK_HUE}
                     expanded={selected === a.agent_cid}
                     outboxOpen={!!outboxOpen[a.agent_cid]}
                     onSelect={() => setSelected(selected === a.agent_cid ? null : a.agent_cid)}
                     onToggleOutbox={() => setOutboxOpen({ ...outboxOpen, [a.agent_cid]: !outboxOpen[a.agent_cid] })}
                     permCache={permCache}
                     setPermCache={setPermCache}
                     onDispatch={onDispatch}
                     tenant={tenant} />
        ))}
      </ul>
    </aside>
  );
}

// ─── §6 · TILE ──────────────────────────────────────────────────────────────
function AgentTile({ agent, hue, expanded, outboxOpen, onSelect,
                     onToggleOutbox, permCache, setPermCache, onDispatch, tenant }) {
  const status = STATUS_STYLE[agent.status] || STATUS_STYLE.idle;
  const tileStyle = useMemo(() => ({
    background: `oklch(0.18 0.04 ${hue.h})`,
    borderLeft: `3px solid oklch(0.70 0.18 ${hue.h})`,
    borderRadius: 10,
  }), [hue.h]);

  return (
    <li className={`agent-tile ${expanded ? "is-open" : ""}`} style={tileStyle}
        data-template={agent.template} data-status={agent.status}>
      <div className="agent-tile-row" onClick={onSelect} role="button" tabIndex={0}>
        <span className="agent-dot" style={{ background: status.dot }} title={status.label}>{status.glyph}</span>
        <span className="agent-name">{agent.human_name || agent.agent_cid.slice(0, 12)}</span>
        <span className="agent-tpl" style={{ color: `oklch(0.78 0.16 ${hue.h})` }}>{agent.template}</span>
      </div>
      <div className="agent-scope" title={(agent.scope_paths || []).join("\n")}>
        {(agent.scope_paths || [])[0] || "(no scope)"}
      </div>

      {expanded && (
        <DispatchForm agent={agent} hue={hue} tenant={tenant}
                      permCache={permCache} setPermCache={setPermCache}
                      onDispatch={onDispatch} />
      )}

      <button className="outbox-toggle" onClick={onToggleOutbox}>
        {outboxOpen ? "v" : ">"} outbox ({(agent.outbox || []).length})
      </button>
      {outboxOpen && (
        <ol className="outbox-list">
          {(agent.outbox || []).slice(0, 10).map((o, i) => (
            <li key={i} className={`outbox-row outbox-${o.ok ? "ok" : "err"}`}>
              <span className="outbox-ts">{(o.ts || "").slice(11, 19)}</span>
              <span className="outbox-kind">{o.kind}</span>
              <span className="outbox-sum">{o.summary}</span>
            </li>
          ))}
        </ol>
      )}
    </li>
  );
}

// ─── §7 · DISPATCH FORM (spec points 3 + 4 + 7) ─────────────────────────────
function DispatchForm({ agent, hue, tenant, permCache, setPermCache, onDispatch }) {
  const [bin,  setBin]  = useState((agent.owned_bins || [])[0] || "");
  const [args, setArgs] = useState("{}");        // raw JSON args
  const [busy, setBusy] = useState(false);
  const [perm, setPerm] = useState(null);        // hover preview state
  const [last, setLast] = useState(null);

  // 7a · live scope-check preview when bin or args change · debounced by hover
  const previewKey = `${agent.agent_cid}:${bin}:${args}`;
  const previewPerm = useCallback(async () => {
    if (permCache[previewKey]) { setPerm(permCache[previewKey]); return; }
    try {
      const r = await fetch("/api/agent/scope_check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ agent_cid: agent.agent_cid, bin, args: safeParse(args), tenant }),
      });
      const j = await r.json();
      const v = j.allowed ? "ALLOWED" : (j.requires_consent ? "REQUIRES_CONSENT" : "DENIED");
      setPermCache({ ...permCache, [previewKey]: v });
      setPerm(v);
    } catch { setPerm("DENIED"); }
  }, [previewKey, args, bin, agent.agent_cid, tenant, permCache, setPermCache]);

  // 7b · actual dispatch · POST /api/intel/route
  const fire = async () => {
    setBusy(true);
    try {
      const r = await fetch("/api/intel/route", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          agent_cid: agent.agent_cid,
          template: agent.template,
          task: { bin, args: safeParse(args) },
          tenant,
        }),
      });
      const j = await r.json();
      setLast(j);
      if (onDispatch) onDispatch(j);
    } catch (e) { setLast({ ok: false, error: String(e) }); }
    setBusy(false);
  };

  const permVisual = perm ? PERM_STYLE[perm] : null;

  return (
    <div className="agent-dispatch" style={{ borderTop: `1px dashed oklch(0.40 0.10 ${hue.h})` }}>
      <label className="agent-lbl">tool</label>
      <select value={bin} onChange={e => setBin(e.target.value)} className="agent-bin">
        {(agent.owned_bins || []).map(b => <option key={b} value={b}>{b}</option>)}
      </select>

      <label className="agent-lbl">args (JSON)</label>
      <textarea value={args} onChange={e => setArgs(e.target.value)}
                className="agent-args" rows={3} spellCheck={false}
                placeholder='{"path": "...", "mode": "..."}' />

      <div className="agent-fire-row" onMouseEnter={previewPerm}>
        {permVisual && (
          <span className="perm-badge" style={{
            background: permVisual.bg, color: permVisual.fg,
            border: `1px solid ${permVisual.border}`,
            padding: "2px 6px", borderRadius: 4, fontSize: 10, marginRight: 6,
          }} title={`scope-check → ${perm}`}>{perm}</span>
        )}
        <button className="btn-dispatch" onClick={fire} disabled={busy || perm === "DENIED"}>
          {busy ? "dispatching…" : "DISPATCH"}
        </button>
      </div>

      {last && (
        <pre className={`agent-result agent-result-${last.ok ? "ok" : "err"}`}>
          {JSON.stringify(last, null, 2).slice(0, 320)}
        </pre>
      )}
    </div>
  );
}

// ─── §8 · UTIL ──────────────────────────────────────────────────────────────
function safeParse(s) { try { return JSON.parse(s); } catch { return { _raw: s }; } }

// ─── §9 · CARD_TYPES REGISTRATION (host app wires this) ─────────────────────
// In web/app.jsx (right after CARD_TYPES is declared near line ~1928):
//
//   import AgentDock from "./cards/AgentDockCard.spec.jsx";
//   CARD_TYPES["agent_dock"] = AgentDock;
//
// The dock mounts once in the sidebar (not per-message); it's a SURFACE card
// rather than a chat card.  Treat it like the existing sidebar nav: a single
// stable instance per tenant.
//
// ─── §10 · ENDPOINT CONTRACTS (server.py · NEW per §6 W2.3 deps) ────────────
//
//   GET  /api/intel/list?tenant=<t>
//        → { ok, agents: [ { agent_cid, human_name, template, scope_paths[],
//                            owned_bins[], status, last_seen_iso, outbox[] } ] }
//
//   POST /api/agent/scope_check
//        body: { agent_cid, bin, args, tenant }
//        → { ok, allowed: bool, requires_consent: bool, reason?: string }
//
//   POST /api/intel/route
//        body: { agent_cid, template, task: { bin, args }, tenant }
//        → { ok, task_id, started_at, status_url } | { ok:false, error }
//
//   POST /api/agent/runall
//        → { ok, started: int, daemon_pid }
//
// All endpoints: respect Bearer atk_* middleware (server.py line ~8714) and
// the 256KB POST cap (line ~8748).  Audit-emit via:
//   bin/atlas_log emit --bin atlas_agent --kind agent_dispatch --workflow agent_dock
