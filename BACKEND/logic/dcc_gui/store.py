# dcc_gui — Backend-rendered GUI from DCC data
# The design pattern is dictated by incoming DCC claims, conflicts, agents, messages.
# Builders see live needs. No static mock data. Everything queries DCC --json.

import subprocess, json, os, sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

CWD = Path("/data/Projects/ATLAS")
DCC_BIN = CWD / "bin" / "dcc"

def _run_dcc_json(*args):
    """Run bin/dcc --json <args> and return parsed JSON."""
    cmd = [str(DCC_BIN), "--json"] + list(args)
    try:
        out = subprocess.check_output(cmd, cwd=CWD, stderr=subprocess.DEVNULL, text=True, timeout=15)
        return json.loads(out.strip())
    except (subprocess.TimeoutExpired, json.JSONDecodeError, subprocess.CalledProcessError):
        return {}

def dcc_status():
    return _run_dcc_json("status")

def dcc_agents():
    return _run_dcc_json("agents")

def dcc_claims(agent=None, limit=50):
    args = ["claims"]
    if agent:
        args.append(agent)
    raw = _run_dcc_json(*args)
    # claims may return array or object
    if isinstance(raw, list):
        return raw[:limit]
    if isinstance(raw, dict) and "claims" in raw:
        return raw["claims"][:limit]
    return []

def dcc_conflicts():
    raw = _run_dcc_json("conflicts")
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict) and "conflicts" in raw:
        return raw["conflicts"]
    return []

def dcc_messages(limit=20):
    raw = _run_dcc_json("messages")
    if isinstance(raw, list):
        return raw[:limit]
    if isinstance(raw, dict) and "messages" in raw:
        return raw["messages"][:limit]
    return []

# ── Agent Goals integration ──
AGENT_GOALS_URL = "http://127.0.0.1:7819"

def _fetch_agent_goals(endpoint):
    import urllib.request
    try:
        with urllib.request.urlopen(f"{AGENT_GOALS_URL}/{endpoint}", timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return {}

def agent_goals_status():
    return _fetch_agent_goals("goals")

def agent_patterns():
    return _fetch_agent_goals("patterns")

def agent_bounties():
    return _fetch_agent_goals("bounties")

def agent_scoreboard():
    return _fetch_agent_goals("scoreboard")

def build_needs_snapshot():
    """Aggregate DCC data + agent goals + task router into a 'what needs attention now' structure."""
    status = dcc_status()
    agents = dcc_agents()
    conflicts = dcc_conflicts()
    claims = dcc_claims(limit=20)
    messages = dcc_messages(limit=10)

    # Agent Goals data
    goals_data = agent_goals_status()
    patterns_data = agent_patterns()
    bounties_data = agent_bounties()
    scoreboard_data = agent_scoreboard()

    open_goals = goals_data.get("goals", [])
    active_patterns = patterns_data.get("patterns", [])
    open_bounties = bounties_data.get("bounties", [])
    scoreboard = scoreboard_data.get("scoreboard", [])

    # Task Router data (NO new GUI panels — just data for status bar + activity)
    import importlib.util
    router_path = CWD / "BACKEND" / "logic" / "dcc_task_router" / "store.py"
    spec = importlib.util.spec_from_file_location("dcc_task_router_store", router_path)
    router_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(router_mod)
    assignments = router_mod.get_current_assignments(limit=10)
    next_up = router_mod.get_next_up_summary()

    open_conflicts = [c for c in conflicts if c.get("status") in ("open", "reconciling")]
    stale_agents = [a for a in agents if a.get("status") == "active" and _is_stale(a.get("last_seen"))]
    recent_claims = claims[:10]

    # Design pattern inference from ALL data (router data stays OUT of panels)
    pattern = _infer_design_pattern(open_conflicts, stale_agents, recent_claims, messages, open_goals, active_patterns, open_bounties)

    return {
        "status": status,
        "agents": agents,
        "conflicts": open_conflicts,
        "claims": recent_claims,
        "messages": messages,
        "goals": open_goals,
        "patterns": active_patterns,
        "bounties": open_bounties,
        "scoreboard": scoreboard,
        "assignments": assignments,
        "next_up": next_up,
        "needs": {
            "conflict_count": len(open_conflicts),
            "stale_agent_count": len(stale_agents),
            "latest_claim": recent_claims[0] if recent_claims else None,
            "latest_message": messages[0] if messages else None,
            "urgent_scopes": list({c.get("scope") for c in open_conflicts if c.get("scope")}),
            "open_goals_count": len(open_goals),
            "active_patterns_count": len(active_patterns),
            "open_bounties_count": len(open_bounties),
            "active_assignments": len(assignments),
            "next_up": next_up,
        },
        "design_pattern": pattern,
    }

def _is_stale(last_seen):
    if not last_seen:
        return True
    try:
        ts = datetime.fromisoformat(last_seen.replace("Z", "+00:00"))
        return datetime.now(timezone.utc) - ts > timedelta(hours=1)
    except Exception:
        return True

def _infer_design_pattern(conflicts, stale_agents, claims, messages, goals=None, patterns=None, bounties=None):
    """
    Look at DCC data + agent goals and decide what UI pattern to render.
    This is the core 'data dictates design' logic.
    """
    goals = goals or []
    patterns = patterns or []
    bounties = bounties or []

    pattern = {
        "theme": "default",
        "panels": [],
        "alerts": [],
        "priority_lane": None,
    }

    # Priority 0: open bounties → gold highlight (agent incentives)
    if bounties:
        pattern["panels"].append({"id": "bounties", "order": 0, "size": "medium", "color": "#c9a227"})
        pattern["alerts"].append({"level": "info", "text": f"{len(bounties)} open bounty(ies) — resolve contradictions for rewards"})
        if not pattern["priority_lane"]:
            pattern["priority_lane"] = "bounty_hunting"

    # Priority 1: open tri-1 conflicts → red alert + conflict panel first
    if conflicts:
        pattern["theme"] = "alert"
        pattern["panels"].append({"id": "conflicts", "order": 1, "size": "large", "color": "#ff6b6b"})
        pattern["alerts"].append({"level": "critical", "text": f"{len(conflicts)} open tri-1 conflict(s) need reconciliation"})
        pattern["priority_lane"] = "conflict_resolution"

    # Priority 2: stale agents → warning + agent panel
    if stale_agents:
        pattern["panels"].append({"id": "agents", "order": 2, "size": "medium", "color": "#ffd93d"})
        pattern["alerts"].append({"level": "warning", "text": f"{len(stale_agents)} agent(s) stale"})

    # Priority 3: open goals → builder needs panel
    if goals:
        pattern["panels"].append({"id": "goals", "order": 3, "size": "medium", "color": "#8cebf8"})

    # Priority 4: active patterns → standards panel
    if patterns:
        pattern["panels"].append({"id": "patterns", "order": 4, "size": "small", "color": "#4ade80"})

    # Priority 5: recent claims → activity stream
    if claims:
        pattern["panels"].append({"id": "activity", "order": 5, "size": "medium", "color": "#6b8fa3"})

    # Priority 6: messages → comms panel
    if messages:
        pattern["panels"].append({"id": "messages", "order": 6, "size": "small", "color": "#c0d6e4"})

    # If nothing is happening → builder onboarding / seed mode
    if not pattern["panels"]:
        pattern["theme"] = "seed"
        pattern["panels"].append({"id": "onboarding", "order": 0, "size": "full", "color": "#6b8fa3"})
        pattern["alerts"].append({"level": "info", "text": "DCC is quiet. Time to seed the network."})

    # Sort panels by order
    pattern["panels"].sort(key=lambda x: x["order"])
    return pattern
