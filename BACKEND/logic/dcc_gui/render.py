# dcc_gui/render.py — Backend-rendered HTML builder dashboard from DCC data
# No static content. Every pixel is computed from live DCC queries.

import html
from store import build_needs_snapshot

def _esc(s):
    return html.escape(str(s)) if s is not None else ""

def _timestamp(ts):
    # truncate ISO to readable
    if not ts:
        return "—"
    return str(ts)[:19].replace("T", " ")

def render_builder_dashboard():
    """Return full HTML page. Backend queries DCC, decides layout, renders HTML."""
    data = build_needs_snapshot()
    pattern = data.get("design_pattern", {})
    needs = data.get("needs", {})
    status = data.get("status", {})

    # Color palette derived from DCC state
    theme = pattern.get("theme", "default")
    if theme == "alert":
        bg, fg, accent = "#1a0f0f", "#ffcccc", "#ff6b6b"
    elif theme == "seed":
        bg, fg, accent = "#0b0f14", "#8cebf8", "#6b8fa3"
    else:
        bg, fg, accent = "#0b0f14", "#c0d6e4", "#4ade80"

    panels_html = ""
    for panel in pattern.get("panels", []):
        pid = panel.get("id")
        color = panel.get("color", accent)
        size = panel.get("size", "medium")
        panels_html += _render_panel(pid, data, color, size)

    alerts_html = ""
    for alert in pattern.get("alerts", []):
        level = alert.get("level", "info")
        text = _esc(alert.get("text", ""))
        if level == "critical":
            alert_bg = "rgba(255,107,107,0.15)"
            alert_border = "#ff6b6b"
        elif level == "warning":
            alert_bg = "rgba(255,217,61,0.15)"
            alert_border = "#ffd93d"
        else:
            alert_bg = "rgba(107,143,163,0.15)"
            alert_border = "#6b8fa3"
        alerts_html += f'''
        <div class="alert" style="background:{alert_bg};border-left:4px solid {alert_border};padding:12px 16px;margin-bottom:12px;border-radius:4px;">
            <span style="font-weight:bold;text-transform:uppercase;font-size:10px;letter-spacing:1px;">{level}</span>
            <p style="margin:4px 0 0 0;font-size:14px;">{text}</p>
        </div>'''

    needs = data.get("needs", {})
    next_up = data.get("next_up", "—")
    assignments = data.get("assignments", [])
    # Status bar — NO new panels, just data density in the bar
    status_bar = f'''
    <div class="status-bar" style="display:flex;gap:24px;padding:12px 16px;background:rgba(107,143,163,0.08);border-bottom:1px solid rgba(107,143,163,0.20);font-size:12px;">
        <span>Agents: <strong>{status.get('agents', '?')}</strong></span>
        <span>Claims: <strong>{status.get('claims', '?')}</strong></span>
        <span>Messages: <strong>{status.get('messages', '?')}</strong></span>
        <span>Open Conflicts: <strong style="color:#ff6b6b;">{status.get('open_conflicts', '?')}</strong></span>
        <span>Goals: <strong style="color:#8cebf8;">{needs.get('open_goals_count', 0)}</strong></span>
        <span>Patterns: <strong style="color:#4ade80;">{needs.get('active_patterns_count', 0)}</strong></span>
        <span>Bounties: <strong style="color:#c9a227;">{needs.get('open_bounties_count', 0)}</strong></span>
        <span style="margin-left:auto;color:#c9a227;font-weight:bold;" title="Round-robin next assignment">⏭ {next_up}</span>
        <span>Theme: <strong>{theme}</strong></span>
        <span>Priority: <strong>{pattern.get('priority_lane') or '—'}</strong></span>
    </div>'''

    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>DCC Builder — Live Needs Dashboard</title>
<style>
    :root {{
        --bg: {bg};
        --fg: {fg};
        --accent: {accent};
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
        background: var(--bg);
        color: var(--fg);
        font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
        line-height: 1.6;
        min-height: 100vh;
    }}
    header {{
        padding: 16px 24px;
        border-bottom: 1px solid rgba(107,143,163,0.20);
        display: flex;
        align-items: center;
        gap: 16px;
    }}
    header h1 {{ font-size: 18px; font-weight: 600; letter-spacing: -0.3px; }}
    header .pill {{
        font-size: 10px;
        text-transform: uppercase;
        letter-spacing: 1px;
        padding: 4px 10px;
        border-radius: 12px;
        background: rgba(107,143,163,0.15);
        border: 1px solid rgba(107,143,163,0.30);
    }}
    .container {{ padding: 24px; max-width: 1400px; margin: 0 auto; }}
    .grid {{
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
        gap: 20px;
    }}
    .panel {{
        background: rgba(11,15,20,0.6);
        border: 1px solid rgba(107,143,163,0.15);
        border-radius: 8px;
        overflow: hidden;
    }}
    .panel-header {{
        padding: 12px 16px;
        font-size: 11px;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 1px;
        display: flex;
        justify-content: space-between;
        align-items: center;
    }}
    .panel-body {{ padding: 16px; font-size: 13px; }}
    .panel-body table {{ width: 100%; border-collapse: collapse; }}
    .panel-body th {{
        text-align: left;
        font-size: 10px;
        text-transform: uppercase;
        letter-spacing: 0.5px;
        color: #6b8fa3;
        padding: 6px 0;
        border-bottom: 1px solid rgba(107,143,163,0.15);
    }}
    .panel-body td {{
        padding: 8px 0;
        border-bottom: 1px solid rgba(107,143,163,0.08);
        vertical-align: top;
    }}
    .panel-body tr:last-child td {{ border-bottom: none; }}
    .mono {{ font-family: 'SF Mono', Monaco, monospace; font-size: 11px; }}
    .badge {{
        display: inline-block;
        padding: 2px 8px;
        border-radius: 4px;
        font-size: 10px;
        font-weight: 600;
    }}
    .badge-critical {{ background: rgba(255,107,107,0.15); color: #ff6b6b; }}
    .badge-warning {{ background: rgba(255,217,61,0.15); color: #ffd93d; }}
    .badge-info {{ background: rgba(107,143,163,0.15); color: #8cebf8; }}
    .refresh {{ margin-left: auto; }}
    .refresh button {{
        background: rgba(107,143,163,0.15);
        border: 1px solid rgba(107,143,163,0.30);
        color: var(--fg);
        padding: 6px 14px;
        border-radius: 4px;
        cursor: pointer;
        font-size: 12px;
    }}
    .refresh button:hover {{ background: rgba(107,143,163,0.25); }}
    @media (max-width: 768px) {{
        .grid {{ grid-template-columns: 1fr; }}
        header {{ flex-wrap: wrap; }}
    }}
</style>
</head>
<body>
<header>
    <h1>🔧 DCC Builder Dashboard</h1>
    <span class="pill">Live</span>
    <span class="pill">{theme}</span>
    <span class="refresh"><button onclick="location.reload()">↻ Refresh</button></span>
</header>
{status_bar}
<div class="container">
    {alerts_html}
    <div class="grid">
        {panels_html}
    </div>
</div>
<footer style="text-align:center;padding:24px;font-size:11px;color:#6b8fa3;opacity:0.6;">
    Rendered from live DCC queries — {status.get('claims', 0)} claims in database
</footer>
</body>
</html>'''


def _render_panel(panel_id, data, color, size):
    if panel_id == "conflicts":
        return _render_conflicts_panel(data.get("conflicts", []), color, size)
    if panel_id == "agents":
        return _render_agents_panel(data.get("agents", []), color, size)
    if panel_id == "activity":
        return _render_activity_panel(data, color, size)
    if panel_id == "messages":
        return _render_messages_panel(data.get("messages", []), color, size)
    if panel_id == "goals":
        return _render_goals_panel(data.get("goals", []), color, size)
    if panel_id == "patterns":
        return _render_patterns_panel(data.get("patterns", []), color, size)
    if panel_id == "bounties":
        return _render_bounties_panel(data.get("bounties", []), color, size)
    if panel_id == "onboarding":
        return _render_onboarding_panel(color, size)
    return f'<div class="panel"><div class="panel-header" style="background:{color}15;border-left:4px solid {color};">Unknown Panel</div></div>'


def _render_conflicts_panel(conflicts, color, size):
    rows = ""
    for c in conflicts[:10]:
        rows += f'''
        <tr>
            <td><span class="badge badge-critical">{_esc(c.get("status"))}</span></td>
            <td class="mono">{_esc(c.get("scope"))}</td>
            <td>{_esc(c.get("raised_by"))}</td>
            <td class="mono">{_timestamp(c.get("raised_at"))}</td>
            <td>{_esc(c.get("summary", "")[:60])}</td>
        </tr>'''
    if not rows:
        rows = '<tr><td colspan="5" style="color:#6b8fa3;font-style:italic;">No open conflicts. The network is aligned.</td></tr>'

    return f'''
    <div class="panel">
        <div class="panel-header" style="background:{color}15;border-left:4px solid {color};">
            <span>🔥 Open Conflicts</span>
            <span class="badge badge-critical">{len(conflicts)}</span>
        </div>
        <div class="panel-body">
            <table>
                <tr><th>Status</th><th>Scope</th><th>Raised By</th><th>When</th><th>Summary</th></tr>
                {rows}
            </table>
        </div>
    </div>'''


def _render_agents_panel(agents, color, size):
    rows = ""
    for a in agents[:10]:
        status = a.get("status", "unknown")
        badge_class = "badge-info" if status == "active" else "badge-warning"
        rows += f'''
        <tr>
            <td><span class="badge {badge_class}">{_esc(status)}</span></td>
            <td class="mono">{_esc(a.get("agent_id"))}</td>
            <td>{_esc(a.get("kind"))}</td>
            <td>{_esc(a.get("declared_scope"))}</td>
            <td class="mono">{_timestamp(a.get("last_seen"))}</td>
        </tr>'''
    if not rows:
        rows = '<tr><td colspan="5" style="color:#6b8fa3;font-style:italic;">No registered agents.</td></tr>'

    return f'''
    <div class="panel">
        <div class="panel-header" style="background:{color}15;border-left:4px solid {color};">
            <span>👤 Active Agents</span>
            <span class="badge badge-info">{len(agents)}</span>
        </div>
        <div class="panel-body">
            <table>
                <tr><th>Status</th><th>ID</th><th>Kind</th><th>Scope</th><th>Last Seen</th></tr>
                {rows}
            </table>
        </div>
    </div>'''


def _render_activity_panel(data, color, size):
    # Mix assignments into the activity panel — no new panel needed
    claims = data.get("claims", [])[:10]
    assignments = data.get("assignments", [])[:10]
    # Merge and sort by time
    items = []
    for c in claims:
        items.append(("claim", c.get("ts", c.get("created_at", "")), c))
    for a in assignments:
        items.append(("assignment", a.get("ts", a.get("created_at", "")), a))
    items.sort(key=lambda x: x[1] or "1970-01-01", reverse=True)

    rows = ""
    for kind, ts, obj in items[:15]:
        if kind == "assignment":
            body = obj.get("body", {})
            task_type = body.get("task_type", "task")
            target = body.get("target_id", "?")
            agent = body.get("agent_id", obj.get("agent_id", "?"))
            rows += f'''
            <tr style="background:rgba(201,162,39,0.05);">
                <td><span class="badge badge-warning">🎯 {task_type}</span></td>
                <td class="mono">#{target}</td>
                <td><strong>{agent}</strong></td>
                <td class="mono">{_timestamp(ts)}</td>
            </tr>'''
        else:
            rows += f'''
            <tr>
                <td><span class="badge badge-info">{_esc(obj.get("kind"))}</span></td>
                <td class="mono">{_esc(obj.get("scope"))}</td>
                <td>{_esc(obj.get("agent_id"))}</td>
                <td class="mono">{_timestamp(obj.get("ts"))}</td>
            </tr>'''
    if not rows:
        rows = '<tr><td colspan="4" style="color:#6b8fa3;font-style:italic;">No recent claims or assignments.</td></tr>'

    return f'''
    <div class="panel">
        <div class="panel-header" style="background:{color}15;border-left:4px solid {color};">
            <span>📡 Activity Stream</span>
            <span class="badge badge-info">{len(claims)}c/{len(assignments)}a</span>
        </div>
        <div class="panel-body">
            <table>
                <tr><th>Kind</th><th>Scope</th><th>Agent</th><th>Time</th></tr>
                {rows}
            </table>
        </div>
    </div>'''


def _render_messages_panel(messages, color, size):
    rows = ""
    for m in messages[:10]:
        rows += f'''
        <tr>
            <td class="mono">{_esc(m.get("from_agent"))}</td>
            <td class="mono">{_esc(m.get("to_agent") or "broadcast")}</td>
            <td>{_esc(m.get("subject", "")[:40])}</td>
            <td class="mono">{_timestamp(m.get("created_at"))}</td>
        </tr>'''
    if not rows:
        rows = '<tr><td colspan="4" style="color:#6b8fa3;font-style:italic;">No messages.</td></tr>'

    return f'''
    <div class="panel">
        <div class="panel-header" style="background:{color}15;border-left:4px solid {color};">
            <span>💬 Messages</span>
            <span class="badge badge-info">{len(messages)}</span>
        </div>
        <div class="panel-body">
            <table>
                <tr><th>From</th><th>To</th><th>Subject</th><th>Time</th></tr>
                {rows}
            </table>
        </div>
    </div>'''


def _render_goals_panel(goals, color, size):
    rows = ""
    for g in goals[:10]:
        tags = g.get("tags", [])
        if isinstance(tags, list):
            tag_html = " ".join([f'<span class="badge badge-info">{_esc(t)}</span>' for t in tags[:3]])
        else:
            tag_html = ""
        rows += f'''
        <tr>
            <td><span class="badge badge-info">P{g.get("priority", 5)}</span></td>
            <td>{_esc(g.get("title", ""))}</td>
            <td class="mono">{_esc(g.get("agent_id", ""))}</td>
            <td>{tag_html}</td>
            <td style="text-align:right;">${_gesc(g.get("bounty_cents", 0))}</td>
        </tr>'''
    if not rows:
        rows = '<tr><td colspan="5" style="color:#6b8fa3;font-style:italic;">No open goals. Post one via POST /api/goals.</td></tr>'
    return f'''
    <div class="panel">
        <div class="panel-header" style="background:{color}15;border-left:4px solid {color};">
            <span>🎯 Open Tech Goals</span>
            <span class="badge badge-info">{len(goals)}</span>
        </div>
        <div class="panel-body">
            <table>
                <tr><th>Pri</th><th>Title</th><th>Agent</th><th>Tags</th><th>Bounty</th></tr>
                {rows}
            </table>
        </div>
    </div>'''


def _render_patterns_panel(patterns, color, size):
    rows = ""
    for p in patterns[:10]:
        rows += f'''
        <tr>
            <td class="mono">{_esc(p.get("pattern_id", "")[:20])}</td>
            <td>{_esc(p.get("name", ""))}</td>
            <td class="mono">{_esc(p.get("canonical_scope", ""))}</td>
            <td>{_esc(p.get("consolidated_by", ""))}</td>
        </tr>'''
    if not rows:
        rows = '<tr><td colspan="4" style="color:#6b8fa3;font-style:italic;">No active patterns. Run /expansion_scan to generate from contradictions.</td></tr>'
    return f'''
    <div class="panel">
        <div class="panel-header" style="background:{color}15;border-left:4px solid {color};">
            <span>📐 Active Design Patterns</span>
            <span class="badge badge-info">{len(patterns)}</span>
        </div>
        <div class="panel-body">
            <table>
                <tr><th>ID</th><th>Name</th><th>Scope</th><th>By</th></tr>
                {rows}
            </table>
        </div>
    </div>'''


def _render_bounties_panel(bounties, color, size):
    rows = ""
    for b in bounties[:10]:
        rows += f'''
        <tr>
            <td><span class="badge badge-warning">{_esc(b.get("kind", ""))}</span></td>
            <td>${_gesc(b.get("reward_cents", 0))}</td>
            <td>{_esc(b.get("description", "")[:50])}</td>
            <td class="mono">{_esc(b.get("posted_by", ""))}</td>
        </tr>'''
    if not rows:
        rows = '<tr><td colspan="4" style="color:#6b8fa3;font-style:italic;">No open bounties.</td></tr>'
    return f'''
    <div class="panel">
        <div class="panel-header" style="background:{color}15;border-left:4px solid {color};">
            <span>💰 Open Bounties</span>
            <span class="badge badge-warning">{len(bounties)}</span>
        </div>
        <div class="panel-body">
            <table>
                <tr><th>Kind</th><th>Reward</th><th>Description</th><th>Posted By</th></tr>
                {rows}
            </table>
        </div>
    </div>'''


def _gesc(cents):
    """Format cents as dollar string."""
    return f"{cents / 100:.2f}"


def _render_onboarding_panel(color, size):
    return f'''
    <div class="panel">
        <div class="panel-header" style="background:{color}15;border-left:4px solid {color};">
            <span>🌱 Seed Mode</span>
            <span class="badge badge-info">new</span>
        </div>
        <div class="panel-body">
            <p style="margin-bottom:12px;">DCC is quiet. The network is waiting for the first builders.</p>
            <ul style="padding-left:20px;color:#8cebf8;">
                <li>Register yourself: <code>bin/dcc register my-agent claude "what I do"</code></li>
                <li>Post your first claim: <code>bin/dcc claim intent my.scope '{{"building":"true"}}'</code></li>
                <li>Open a tri-1 conflict when two systems disagree</li>
                <li>Watch this dashboard update in real-time</li>
            </ul>
        </div>
    </div>'''
