// Wave 6 agent 29/30 · WaveStatusCard.spec.jsx
// Sidebar widget mounted ABOVE CleanlyEventsFeed. Polls /api/atlas/wave_status
// every 30s. Renders one row per wave with complete/partial/blocked counts and
// a tiny progress bar (complete / agents). Click row → expand to show
// key_blockers + highlights. Cumulative totals at the bottom.
// Source JSON: intelligence/dashboard/wave_status.json
const WAVE_STATUS_INTERVAL_MS = 30000;
const WAVE_STATUS_URL = "/api/atlas/wave_status";

function WaveStatusCard() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [open, setOpen] = useState(null);
  const refresh = useCallback(() => {
    fetch(WAVE_STATUS_URL).then(r => r.json()).then(j => {
      if (j && j.ok) { setData(j.data); setErr(null); }
      else setErr((j && j.error) || "load failed");
    }).catch(e => setErr(String(e)));
  }, []);
  useEffect(() => { refresh(); const t = setInterval(refresh, WAVE_STATUS_INTERVAL_MS); return () => clearInterval(t); }, [refresh]);
  if (err) return <div className="wave-status" style={{ padding: 6, fontSize: 11, color: "#ff4d4d" }}>wave_status: {err}</div>;
  if (!data) return <div className="wave-status" style={{ padding: 6, fontSize: 11, color: "var(--muted)" }}>wave_status loading…</div>;
  const waves = data.waves || [];
  const cum = data.cumulative || {};
  return (
    <div className="wave-status" data-tour-id="sidebar-wave-status"
         style={{ margin: "8px 0", borderTop: "1px solid var(--line)", paddingTop: 6 }}>
      <div className="chat-list-group" style={{ display: "flex", alignItems: "center", gap: 6 }}>
        <span>🌊 Wave status</span>
        <span style={{ fontSize: 10, color: "var(--fg2)" }}>
          ({cum.agents_complete || 0}/{cum.agents_spawned || 0})
        </span>
      </div>
      <div style={{ maxHeight: "30vh", overflowY: "auto", fontSize: 11, lineHeight: 1.35 }}>
        {waves.map(w => {
          const pct = w.agents ? Math.round(100 * (w.complete || 0) / w.agents) : 0;
          const isOpen = open === w.n;
          const color = w.in_progress ? "#58a6ff" : w.blocked ? "#ff4d4d" : w.partial ? "#ffb347" : "#39ff14";
          return (
            <div key={w.n} onClick={() => setOpen(isOpen ? null : w.n)}
                 style={{ padding: "3px 6px", cursor: "pointer", borderLeft: `2px solid ${color}`,
                          background: isOpen ? "var(--panel2)" : "transparent" }}>
              <div style={{ display: "flex", gap: 6, alignItems: "baseline" }}>
                <span style={{ minWidth: 28, color: "var(--fg)" }}>W{w.n}</span>
                <span style={{ flex: 1, color: "var(--fg2)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={w.title}>{w.title}</span>
                <span style={{ color: "#39ff14", fontSize: 10 }}>{w.complete || 0}✓</span>
                {w.partial ? <span style={{ color: "#ffb347", fontSize: 10 }}>{w.partial}⏳</span> : null}
                {w.blocked ? <span style={{ color: "#ff4d4d", fontSize: 10 }}>{w.blocked}✗</span> : null}
                <span style={{ color: "var(--muted)", fontSize: 10, minWidth: 30, textAlign: "right" }}>{pct}%</span>
              </div>
              {isOpen && (
                <div style={{ paddingLeft: 30, color: "var(--fg2)", fontSize: 10, paddingTop: 3 }}>
                  {w.key_blockers && w.key_blockers.length > 0 && (
                    <div><b>blockers:</b><ul style={{ margin: "2px 0", paddingLeft: 14 }}>{w.key_blockers.slice(0, 5).map((b, i) => <li key={i}>{b}</li>)}</ul></div>
                  )}
                  {w.highlights && w.highlights.length > 0 && (
                    <div><b>highlights:</b><ul style={{ margin: "2px 0", paddingLeft: 14 }}>{w.highlights.slice(0, 4).map((h, i) => <li key={i}>{h}</li>)}</ul></div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
      <div style={{ padding: "4px 6px", fontSize: 10, color: "var(--muted)", borderTop: "1px dotted var(--line)", marginTop: 4 }}>
        cumulative: {cum.agents_complete || 0}✓ · {cum.agents_partial || 0}⏳ · {cum.agents_blocked || 0}✗ · {cum.agents_in_progress || 0}🔄 of {cum.agents_spawned || 0}
      </div>
    </div>
  );
}
