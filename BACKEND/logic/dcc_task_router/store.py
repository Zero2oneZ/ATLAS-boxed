# dcc_task_router/store.py — DCC-native round-robin task router
# Conflict resolution FIRST. No local state — everything is DCC claims.
# The GUI stays thin. The data dictates who builds what.

import subprocess, json, os
from pathlib import Path
from datetime import datetime, timezone

CWD = Path("/data/Projects/ATLAS")
DCC_BIN = CWD / "bin" / "dcc"

APPS = [
    {"name": "dcc_gui", "port": 7818, "scope": "builder.dashboard", "agent": "claude-main-z21"},
    {"name": "agent_goals", "port": 7819, "scope": "agent.goals", "agent": "claude-main-z21"},
    {"name": "guild_hub", "port": 7816, "scope": "guild.federation", "agent": "agent:builder"},
    {"name": "component_studio", "port": 7817, "scope": "component.studio", "agent": "nixi_annotate_builder"},
    {"name": "lyv_hub", "port": 7812, "scope": "lyv.realty", "agent": "cc-other-2"},
    {"name": "lennox_hub", "port": 7813, "scope": "lennox.insurance", "agent": "agent:builder"},
    {"name": "xonnel_hub", "port": 7814, "scope": "3xonnel.graph", "agent": "nixi_annotate_builder"},
    {"name": "homerender3d_hub", "port": 7815, "scope": "homerender3d.archviz", "agent": "cc-other-2"},
]

def _run_dcc_json(*args):
    cmd = [str(DCC_BIN), "--json"] + list(args)
    try:
        out = subprocess.check_output(cmd, cwd=CWD, stderr=subprocess.DEVNULL, text=True, timeout=15)
        return json.loads(out.strip())
    except Exception:
        return {}

def _post_dcc_claim(agent_id, kind, scope, body):
    body_json = json.dumps(body)
    cmd = [str(DCC_BIN), "claim", kind, scope, body_json]
    try:
        out = subprocess.check_output(cmd, cwd=CWD, stderr=subprocess.STDOUT, text=True, timeout=15)
        for line in out.split("\n"):
            if line.strip() and line[0].isdigit():
                parts = line.split("|")
                if parts:
                    return int(parts[0].strip())
    except Exception:
        pass
    return None

def register_all_apps():
    """Post heartbeat claims for every app so DCC knows who is alive."""
    now = datetime.now(timezone.utc).isoformat()
    for app in APPS:
        _post_dcc_claim(
            app["agent"],
            "state",
            app["scope"],
            {
                "app": app["name"],
                "port": app["port"],
                "status": "up",
                "heartbeat_at": now,
                "next_task": None,
            }
        )
    return len(APPS)

def get_agent_last_assignment(agent_id):
    """Find the most recent assignment claim for this agent."""
    claims = _run_dcc_json("claims", agent_id)
    if isinstance(claims, dict) and "claims" in claims:
        claims = claims["claims"]
    if not isinstance(claims, list):
        return None
    for c in sorted(claims, key=lambda x: x.get("ts", ""), reverse=True):
        if c.get("kind") == "assignment":
            return c
    return None

def is_agent_busy(agent_id):
    """Agent is busy if their most recent assignment has status 'in_progress'."""
    last = get_agent_last_assignment(agent_id)
    if not last:
        return False
    body = last.get("body", {})
    return body.get("status") == "in_progress"

def get_available_agents():
    """Return agents that are active and not currently assigned."""
    agents = _run_dcc_json("agents")
    if isinstance(agents, dict) and "agents" in agents:
        agents = agents["agents"]
    if not isinstance(agents, list):
        return []
    return [a for a in agents if a.get("status") == "active" and not is_agent_busy(a.get("agent_id"))]

def get_next_agent_round_robin():
    """Rotate through available agents. Pick the one who was assigned longest ago."""
    available = get_available_agents()
    if not available:
        return None
    # Score by last assignment time (older = higher priority)
    scored = []
    for a in available:
        last = get_agent_last_assignment(a["agent_id"])
        ts = last.get("ts", "1970-01-01T00:00:00") if last else "1970-01-01T00:00:00"
        scored.append((ts, a))
    scored.sort(key=lambda x: x[0])
    return scored[0][1]

def get_open_conflicts(limit=10):
    conflicts = _run_dcc_json("conflicts")
    if isinstance(conflicts, dict) and "conflicts" in conflicts:
        conflicts = conflicts["conflicts"]
    if not isinstance(conflicts, list):
        return []
    return [c for c in conflicts if c.get("status") in ("open", "reconciling")][:limit]

def get_open_goals():
    """Fetch open goals from agent_goals service."""
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:7819/goals", timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("goals", [])
    except Exception:
        return []

def get_active_patterns():
    """Fetch active patterns from agent_goals service."""
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:7819/patterns", timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("patterns", [])
    except Exception:
        return []

def compute_next_assignment():
    """
    Main router logic. Returns the next assignment dict or None.
    Priority: conflicts > goals > patterns > app heartbeat
    """
    agent = get_next_agent_round_robin()
    if not agent:
        return None

    agent_id = agent["agent_id"]

    # Priority 1: CONFLICT RESOLUTION FIRST
    conflicts = get_open_conflicts(limit=5)
    if conflicts:
        c = conflicts[0]
        return {
            "agent_id": agent_id,
            "kind": "assignment",
            "priority": 0,
            "task_type": "conflict_resolution",
            "target_id": c.get("id"),
            "target_scope": c.get("scope"),
            "target_summary": c.get("summary", ""),
            "status": "in_progress",
            "instruction": f"Resolve tri-1 conflict #{c['id']} on scope '{c.get('scope')}'. Read CLAUDE.md → propose → review → apply → verify. Post reconciliations to bin/dcc.",
        }

    # Priority 2: Open goals
    goals = get_open_goals()
    if goals:
        g = goals[0]
        return {
            "agent_id": agent_id,
            "kind": "assignment",
            "priority": g.get("priority", 5),
            "task_type": "goal",
            "target_id": g.get("goal_id"),
            "target_scope": g.get("scope", ""),
            "target_summary": g.get("title", ""),
            "status": "in_progress",
            "instruction": f"Build goal '{g['title']}' in scope '{g.get('scope')}'. Bounty: ${g.get('bounty_cents',0)/100:.2f}",
        }

    # Priority 3: Unimplemented patterns
    patterns = get_active_patterns()
    for p in patterns:
        # If pattern has no bounty_paid yet, it needs implementation
        if p.get("bounty_paid_cents", 0) == 0:
            return {
                "agent_id": agent_id,
                "kind": "assignment",
                "priority": 3,
                "task_type": "pattern_implementation",
                "target_id": p.get("pattern_id"),
                "target_scope": p.get("canonical_scope", ""),
                "target_summary": p.get("name", ""),
                "status": "in_progress",
                "instruction": f"Implement pattern '{p['name']}' in scope '{p.get('canonical_scope')}'. Covers goals: {p.get('covers_goal_ids', [])}",
            }

    # Priority 4: App heartbeat / maintenance
    stale_app = _find_stale_app()
    if stale_app:
        return {
            "agent_id": agent_id,
            "kind": "assignment",
            "priority": 5,
            "task_type": "maintenance",
            "target_id": stale_app["name"],
            "target_scope": stale_app["scope"],
            "target_summary": f"{stale_app['name']} heartbeat stale",
            "status": "in_progress",
            "instruction": f"Check {stale_app['name']} on port {stale_app['port']}. Restart if needed. Post state claim.",
        }

    return None

def _find_stale_app():
    """Find an app that hasn't posted a state claim recently."""
    now = datetime.now(timezone.utc)
    for app in APPS:
        claims = _run_dcc_json("claims", app["agent"])
        if isinstance(claims, dict) and "claims" in claims:
            claims = claims["claims"]
        if not isinstance(claims, list):
            continue
        latest = None
        for c in claims:
            if c.get("kind") == "state" and c.get("scope") == app["scope"]:
                ts = c.get("ts", "1970-01-01T00:00:00")
                if not latest or ts > latest:
                    latest = ts
        if not latest:
            return app
        # Simple staleness: no heartbeat in last 30 min
        try:
            from datetime import timedelta
            ts_dt = datetime.fromisoformat(latest.replace("Z", "+00:00"))
            if (now - ts_dt) > timedelta(minutes=30):
                return app
        except Exception:
            return app
    return None

def assign_next_task():
    """
    Compute and post the next assignment to DCC.
    Returns the assignment dict or None.
    """
    assignment = compute_next_assignment()
    if not assignment:
        return None
    claim_id = _post_dcc_claim(
        assignment["agent_id"],
        assignment["kind"],
        assignment["target_scope"],
        assignment
    )
    assignment["dcc_claim_id"] = claim_id
    return assignment

def get_current_assignments(limit=20):
    """Return recent assignment claims from all agents."""
    all_claims = _run_dcc_json("claims")
    if isinstance(all_claims, dict) and "claims" in all_claims:
        all_claims = all_claims["claims"]
    if not isinstance(all_claims, list):
        return []
    assignments = [c for c in all_claims if c.get("kind") == "assignment"]
    return sorted(assignments, key=lambda x: x.get("ts", ""), reverse=True)[:limit]

def get_next_up_summary():
    """One-liner for the status bar: who is up next and what."""
    assignment = compute_next_assignment()
    if not assignment:
        return "All agents busy or no work."
    return f"Next: {assignment['agent_id']} → {assignment['task_type']} #{assignment['target_id']} ({assignment['target_scope']})"
