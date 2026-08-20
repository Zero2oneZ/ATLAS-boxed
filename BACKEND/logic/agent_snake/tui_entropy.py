"""OURO §13 Q2 — fork entropy H(s) derived from DCC claim divergence.

DCC is the entropy source: no planner change needed. When two or more agents
post intent/state claims on the same scope within a window, H rises; above
the threshold, the losers are auto-recorded as GHOST tape records (re-inflatable
from their DCC claims.body).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

try:
    from .dcc_bridge import snapshot as dcc_snapshot
    from .tui_tape import Tape, TAPE, Record, P3_AGENT
except ImportError:
    from dcc_bridge import snapshot as dcc_snapshot
    from tui_tape import Tape, TAPE, Record, P3_AGENT

STATE_PATH = Path("/data/Projects/ATLAS/passes/ouro_state_v0.json")


def _cfg() -> dict:
    try:
        return json.loads(STATE_PATH.read_text())
    except Exception:
        return {}


def _window_s() -> int:
    return int(_cfg().get("entropy", {}).get("window_s", 60))


def _threshold() -> float:
    return float(_cfg().get("entropy", {}).get("H_threshold", 0.6))


def _cap() -> int:
    return int(_cfg().get("ghosts", {}).get("cap_per_session", 256))


def _claims_in_window(scope: str, window_s: int) -> list[dict]:
    """DCC intent/state claims on scope within the last window_s seconds."""
    from dcc_bridge import _dcc_json  # type: ignore
    claims = _dcc_json(["claims"]) or []
    now_ns = time.time_ns()
    cutoff = now_ns - window_s * 1_000_000_000
    out = []
    for c in claims:
        if c.get("scope") != scope:
            continue
        if c.get("kind") not in ("intent", "state"):
            continue
        # ts is ISO; fall back to include if unparseable.
        try:
            import datetime
            ts = int(datetime.datetime.fromisoformat(c["ts"].replace("Z", "+00:00")).timestamp() * 1_000_000_000)
        except Exception:
            ts = now_ns
        if ts >= cutoff:
            out.append(c)
    return out


def H(scope: str, fleet_active: int | None = None) -> float:
    """Fork entropy for a scope, 0..1. 0 = one owner, 1 = every agent touched it."""
    snap = dcc_snapshot()
    if fleet_active is None:
        fleet_active = max(1, len(snap.get("active_agents", [])))
    claims = _claims_in_window(scope, _window_s())
    distinct = {c.get("agent_id") for c in claims if c.get("agent_id")}
    if len(distinct) <= 1 or fleet_active <= 1:
        return 0.0
    h = (len(distinct) - 1) / (fleet_active - 1)
    return max(0.0, min(1.0, h))


def record_ghosts_if_needed(scope: str, tape: Tape = TAPE) -> dict:
    """If H(scope) > threshold, record GHOST tape records for the non-primary
    agents' intent claims (the untaken branches). Returns what happened.
    Honors the per-session ghost cap (oldest evicted by the caller/v2 path)."""
    snap = dcc_snapshot()
    fleet = max(1, len(snap.get("active_agents", [])))
    h = H(scope, fleet)
    thr = _threshold()
    if h <= thr:
        return {"scope": scope, "H": h, "threshold": thr, "ghosts": 0, "recorded": False}

    claims = _claims_in_window(scope, _window_s())
    # primary = most-recent intent claimant; everyone else is a ghost branch.
    claims_sorted = sorted(claims, key=lambda c: c.get("ts", ""))
    if not claims_sorted:
        return {"scope": scope, "H": h, "threshold": thr, "ghosts": 0, "recorded": False}
    primary = claims_sorted[-1].get("agent_id")
    ghosts = [c for c in claims_sorted if c.get("agent_id") != primary]

    # cap
    existing_ghosts = sum(1 for r in tape.all_turns() if r.state == "GHOST")
    room = max(0, _cap() - existing_ghosts)
    recorded = 0
    parent = (tape.latest().turn_id if tape.latest() else 0)
    for c in ghosts[:room]:
        rec = Record(
            turn_id=0, parent_id=parent, ts_nanos=time.time_ns(),
            plane_mask=P3_AGENT, state="GHOST", entropy=h,
            blake3_prompt="", blake3_artifact="",
            mutation_pct=0.0, agent_bitmap=0, codie_ref="",
            scope=scope, agent_id=c.get("agent_id", ""), kind="ghost",
            note=str(c.get("body", ""))[:120],
        )
        tape.append(rec)
        parent = rec.turn_id
        recorded += 1
    return {"scope": scope, "H": h, "threshold": thr, "primary": primary,
            "ghosts": len(ghosts), "recorded": recorded, "capped": len(ghosts) > room}