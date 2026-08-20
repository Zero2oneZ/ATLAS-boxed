"""OURO §13 Q4 — the EditZone ↔ DCC contract.

An EditZone opening is a DCC intent claim (a soft lock). A concurrent agent
edit on the same scope opens a tri-1 conflict — it does NOT overwrite. An
EditZone commit is a `proposed` reconciliation step if a tri-1 is open, else
an applied+checkpoint. Last-writer-wins is forbidden; auto-fork preserves both
edits as separate branches.
"""
from __future__ import annotations

import json
import time
from typing import Any

try:
    from .dcc_bridge import (
        post_claim as dcc_post_claim, open_conflict as dcc_open_conflict,
        reconcile as dcc_reconcile, register as dcc_register, claims_for_scope,
        message as dcc_message, resolve as dcc_resolve,
    )
    from .tui_tape import (
        TAPE, Record, P2_MUTATION, P0_CONTROL,
        flag_turn as tui_flag_turn, resolve_turn as tui_resolve_turn,
        BODIES,
    )
except ImportError:
    from dcc_bridge import (
        post_claim as dcc_post_claim, open_conflict as dcc_open_conflict,
        reconcile as dcc_reconcile, register as dcc_register, claims_for_scope,
        message as dcc_message, resolve as dcc_resolve,
    )
    from tui_tape import (
        TAPE, Record, P2_MUTATION, P0_CONTROL,
        flag_turn as tui_flag_turn, resolve_turn as tui_resolve_turn,
        BODIES,
    )


def _ensure_agent(agent_id: str):
    """An agent that edits files is a DCC participant — register it if absent
    (idempotent) so FK constraints on claims/conflicts hold."""
    if not agent_id:
        return
    dcc_register(agent_id, "agent", f"auto-registered by ouro ({agent_id})")


def _open_conflicts_on(scope: str) -> list[dict]:
    """Open tri-1 conflicts whose scope matches (from bin/dcc conflicts --json)."""
    from dcc_bridge import _dcc_json  # type: ignore
    conflicts = _dcc_json(["conflicts"]) or []
    return [c for c in conflicts if c.get("scope") == scope and c.get("status") in ("open", "reconciling")]


def _recent_intent_by_other(scope: str, agent_id: str, window_s: int = 60) -> list[dict]:
    """Intent claims on scope by agents other than `agent_id` in the last window.
    Used to detect a concurrent agent already holding a soft lock."""
    import datetime
    from dcc_bridge import _dcc_json  # type: ignore
    claims = _dcc_json(["claims"]) or []
    cutoff = time.time() - window_s
    out = []
    for c in claims:
        if c.get("scope") != scope or c.get("kind") != "intent":
            continue
        if c.get("agent_id") == agent_id:
            continue
        try:
            ts = datetime.datetime.fromisoformat(c["ts"].replace("Z", "+00:00")).timestamp()
        except Exception:
            ts = time.time()
        if ts >= cutoff:
            out.append(c)
    return out


# ── EditZone lifecycle ─────────────────────────────────────────────────────
def open_zone(scope: str, agent_id: str, zone: str = "PATCH") -> dict[str, Any]:
    """Open = claim. Posts a DCC intent claim on the scope (soft lock)."""
    _ensure_agent(agent_id)
    res = dcc_post_claim("intent", scope,
                         {"zone": zone, "by": agent_id, "action": "open"},
                         agent=agent_id)
    # local tape record
    parent = TAPE.latest().turn_id if TAPE.latest() else 0
    TAPE.append(Record(
        turn_id=0, parent_id=parent, ts_nanos=time.time_ns(),
        plane_mask=P0_CONTROL, state="RUN", entropy=0.0,
        blake3_prompt="", blake3_artifact="", mutation_pct=0.0,
        agent_bitmap=0, codie_ref="", scope=scope, agent_id=agent_id,
        kind="zone_open", note=f"{zone} opened",
    ))
    return res


def concurrent_edit_detected(scope: str, agent_id: str, file: str) -> dict[str, Any]:
    """An agent touched a file in `scope` while a human zone is open on it.
    Opens a tri-1 conflict instead of overwriting. (auto-fork: both persist.)
    The colliding agent is auto-registered with DCC if absent — an agent that
    edits is a coordination participant."""
    _ensure_agent(agent_id)
    summary = f"PATCH zone vs agent:{agent_id} on {file}"
    res = dcc_open_conflict(scope, summary, agent=agent_id)
    parent = TAPE.latest().turn_id if TAPE.latest() else 0
    TAPE.append(Record(
        turn_id=0, parent_id=parent, ts_nanos=time.time_ns(),
        plane_mask=P2_MUTATION, state="FLAG", entropy=0.0,
        blake3_prompt="", blake3_artifact="", mutation_pct=0.0,
        agent_bitmap=0, codie_ref="", scope=scope, agent_id=agent_id,
        kind="tri1_open", note=summary,
    ))
    return res


def commit_zone(scope: str, agent_id: str, body: dict | str, zone: str = "PATCH") -> dict[str, Any]:
    """Commit = propose OR apply.

    - If an open tri-1 conflict exists on scope → record as a `proposed`
      reconciliation step (NOT an overwrite); edit is staged but not applied.
    - Else → apply: post a checkpoint claim and an applied tape record.
    """
    if isinstance(body, str):
        try:
            body_obj = json.loads(body)
        except Exception:
            body_obj = {"text": body}
    else:
        body_obj = body

    conflicts = _open_conflicts_on(scope)
    parent = TAPE.latest().turn_id if TAPE.latest() else 0

    if conflicts:
        cid = conflicts[0].get("id")
        note = json.dumps(body_obj)[:300]
        res = dcc_reconcile(int(cid), "proposed", note, agent=agent_id)
        TAPE.append(Record(
            turn_id=0, parent_id=parent, ts_nanos=time.time_ns(),
            plane_mask=P2_MUTATION, state="FLAG", entropy=0.0,
            blake3_prompt="", blake3_artifact="", mutation_pct=0.0,
            agent_bitmap=0, codie_ref="", scope=scope, agent_id=agent_id,
            kind="zone_proposed", note=f"proposed for conflict {cid}",
        ))
        return {"mode": "proposed", "conflict_id": cid, "reconcile": res,
                "applied": False, "note": "tri-1 open — edit staged as a proposal; "
                                          "reconcile via the CLAUDE.md process."}

    # no conflict → apply
    res = dcc_post_claim("checkpoint", scope,
                         {"applied": True, "zone": zone, "by": agent_id, "body": body_obj},
                         agent=agent_id)
    TAPE.append(Record(
        turn_id=0, parent_id=parent, ts_nanos=time.time_ns(),
        plane_mask=P2_MUTATION, state="DONE", entropy=0.0,
        blake3_prompt="", blake3_artifact="", mutation_pct=0.0,
        agent_bitmap=0, codie_ref="", scope=scope, agent_id=agent_id,
        kind="zone_applied", note="committed",
    ))
    return {"mode": "applied", "claim": res, "applied": True}


def status(scope: str) -> dict[str, Any]:
    """Pre-flight for the UI: are we clear to commit, or is a tri-1 open?"""
    conflicts = _open_conflicts_on(scope)
    return {
        "scope": scope,
        "open_conflict": conflicts[0] if conflicts else None,
        "can_commit_clean": not conflicts,
    }


# ── per-piece flag / resolve (the roadmap conflict notification) ──────────────
def flag_piece(turn_id: int, reason: str, agent_id: str = "human-tom") -> dict[str, Any]:
    """Flag a chain piece red. Opens a DCC tri-1 on the piece's scope (same path as
    concurrent_edit_detected) and sets the tape flag overlay (the tape itself is
    never mutated). Returns the conflict_id."""
    rec = TAPE.read(int(turn_id))
    if rec is None:
        return {"ok": False, "error": f"turn {turn_id} not found"}
    _ensure_agent(agent_id)
    summary = (reason or f"flag on piece #{turn_id}")[:200]
    res = dcc_open_conflict(rec.scope, summary, agent=agent_id)
    # find the conflict id we just opened on this scope
    conflict_id = None
    conflicts = _open_conflicts_on(rec.scope)
    if conflicts:
        conflict_id = conflicts[0].get("id")
    tui_flag_turn(int(turn_id), reason=summary, conflict_id=conflict_id, agent=agent_id)
    # a visible FLAG record on the tape so other lanes/agents see the flag too
    parent = TAPE.latest().turn_id if TAPE.latest() else 0
    TAPE.append(Record(
        turn_id=0, parent_id=parent, ts_nanos=time.time_ns(),
        plane_mask=P2_MUTATION, state="FLAG", entropy=0.0,
        blake3_prompt="", blake3_artifact="", mutation_pct=0.0,
        agent_bitmap=0, codie_ref="", scope=rec.scope, agent_id=agent_id,
        kind="tri1_open", note=summary,
    ))
    return {"ok": res.get("ok", False), "conflict_id": conflict_id, "open": res}


def resolve_piece(turn_id: int, note: str, agent_id: str = "human-tom") -> dict[str, Any]:
    """Resolve a flagged piece green. Reconciles the linked DCC tri-1 through the
    CLAUDE.md process (applied → verified → resolve) and clears the overlay flag +
    appends a green `kind=resolved` DONE record (the chain grows a resolution node)."""
    rec = TAPE.read(int(turn_id))
    if rec is None:
        return {"ok": False, "error": f"turn {turn_id} not found"}
    _ensure_agent(agent_id)
    out = {}
    conflicts = _open_conflicts_on(rec.scope)
    if conflicts:
        cid = int(conflicts[0].get("id"))
        dcc_reconcile(cid, "applied", note[:300], agent=agent_id)
        dcc_reconcile(cid, "verified", note[:300], agent=agent_id)
        out["resolve"] = dcc_resolve(cid, {"resolution": note, "by": agent_id}, agent=agent_id)
        out["conflict_id"] = cid
    res = tui_resolve_turn(int(turn_id), note=note, agent=agent_id)
    out["ok"] = True
    out.update(res)
    return out


# ── swarm fanout — selected pieces → aligned agent swarm (the capstone) ─────
def _piece_bodies(piece_ids: list[int]) -> list[dict]:
    out = []
    for pid in piece_ids:
        rec = TAPE.read(int(pid))
        if rec is None:
            continue
        body = BODIES.get(int(pid)) or {}
        out.append({
            "turn_id": int(pid), "scope": rec.scope, "kind": rec.kind,
            "prompt": (body.get("prompt") or "")[:1200],
            "response": (body.get("response") or "")[:1200],
        })
    return out


def _build_swarm_manifest(goal: str, pieces: list[dict], to_agents: list[str],
                          from_agent: str) -> str:
    """Build an <atlas:IDENTITY> swarm manifest: shared goal + pieces in
    <atlas:CODE>/<atlas:PROMPT>, one nested sub-jurisdiction per target agent each
    carrying one step + one piece. Canonical tags per bin/atlas_xmlc."""
    import html as _html
    esc = _html.escape

    pieces_xml = "\n".join(
        f"    <!-- piece #{p['turn_id']} scope={p['scope']} -->\n"
        f"    <atlas:CODE language=\"text\" optional=\"true\">piece #{p['turn_id']} "
        f"[{esc(p['scope'])}]:\nPROMPT: {esc(p['prompt'])}\nRESPONSE: {esc(p['response'])}"
        f"</atlas:CODE>"
        for p in pieces
    ) or "    <atlas:CODE language=\"text\" optional=\"true\"/>"

    sub = "\n".join(
        f"    <atlas:IDENTITY jurisdiction=\"{esc(a)}\" authority=\"delegate\" status=\"draft\">"
        f"\n      <atlas:ID level=\"governor\" agent=\"{esc(a)}\" scope=\"{esc(goal)}\"/>"
        f"\n      <atlas:CLAUDE model=\"local\" role=\"step\">"
        f"\n        <atlas:AGENT name=\"{esc(a)}\" type=\"swarm\"/>"
        f"\n        <atlas:BEHAVIOR>carry one piece of the shared goal; stay on task</atlas:BEHAVIOR>"
        f"\n        <atlas:PROMPT><![CDATA[goal: {goal}\nstep for {a}. "
        f"Use only your assigned piece as context; do not pull in the rest of the chain.]]></atlas:PROMPT>"
        f"\n      </atlas:CLAUDE>\n    </atlas:IDENTITY>"
        for a in to_agents
    ) or ""

    piece_labels = ", ".join("#" + str(p["turn_id"]) for p in pieces) or "(none)"
    agent_list = ", ".join(to_agents)
    return (
        f'<atlas:IDENTITY xmlns:atlas="urn:atlas:agent:1.0" jurisdiction="{esc(goal)}" '
        f'authority="assume" status="active">\n'
        f'  <atlas:ID level="governor" agent="{esc(from_agent)}" scope="{esc(goal)}">\n'
        f'    <atlas:SESSION id="swarm-{int(time.time())}" started="{time.time()}">\n'
        f'      <atlas:CLAUDE model="local" role="swarm-governor">\n'
        f'        <atlas:AGENT name="{esc(from_agent)}" type="swarm"/>\n'
        f'        <atlas:BEHAVIOR>align N agents to one shared goal; each carries one piece</atlas:BEHAVIOR>\n'
        f'{pieces_xml}\n'
        f'        <atlas:PROMPT><![CDATA[shared goal: {goal}\n'
        f'selected pieces: {piece_labels}\n'
        f'target agents: {agent_list}]]></atlas:PROMPT>\n'
        f'      </atlas:CLAUDE>\n'
        f'    </atlas:SESSION>\n'
        f'  </atlas:ID>\n'
        f'{sub}\n'
        f'</atlas:IDENTITY>\n'
    )


def fan_out_swarm(piece_ids: list[int], to_agents: list[str], goal: str,
                   from_agent: str = "human-tom") -> dict[str, Any]:
    """The capstone: fan selected pieces out as a swarm aligned to one shared goal.

    Builds an <atlas:IDENTITY> swarm manifest carrying the pieces, mints/routes it
    via the existing bin/atlas_xmlc (falls back to a local cid if the compiler is
    unavailable), persists the manifest under stores/agent_tui_swarms/, posts a DCC
    message to each target agent, and appends a red `kind=swarm` FLAG tape record on
    each target agent's lane (carrying the manifest cid as codie_ref). Each agent
    then carries only its piece — context never blows up."""
    import hashlib
    from pathlib import Path

    pieces = _piece_bodies([int(p) for p in piece_ids])
    if not to_agents or not goal:
        return {"ok": False, "error": "to_agents and goal are required"}
    manifest = _build_swarm_manifest(goal, pieces, to_agents, from_agent)
    cid = hashlib.sha256(manifest.encode()).hexdigest()[:32]

    swarm_dir = Path("/data/Projects/ATLAS/stores/agent_tui_swarms")
    swarm_dir.mkdir(parents=True, exist_ok=True)
    mpath = swarm_dir / f"{cid}.xml"
    mpath.write_text(manifest)

    # try the real compiler; fall back gracefully if it's not wired / DCC offline
    routed = False
    compile_out = ""
    try:
        import subprocess as _sp
        r = _sp.run(["/data/Projects/ATLAS/bin/atlas_xmlc", "compile", str(mpath)],
                    capture_output=True, text=True, timeout=20)
        compile_out = (r.stdout + r.stderr).strip()[-300:]
        if r.returncode == 0:
            routed = True
            _sp.run(["/data/Projects/ATLAS/bin/atlas_xmlc", "route", str(mpath)],
                    capture_output=True, text=True, timeout=20)
    except Exception as e:
        compile_out = f"xmlc unavailable: {e}"

    _ensure_agent(from_agent)
    posted = []
    for a in to_agents:
        dcc_message(a, "swarm", f"{from_agent} aligned you to goal: {goal}", agent=from_agent)
        parent = TAPE.latest().turn_id if TAPE.latest() else 0
        rec = TAPE.append(Record(
            turn_id=0, parent_id=parent, ts_nanos=time.time_ns(),
            plane_mask=P2_MUTATION, state="FLAG", entropy=0.0,
            blake3_prompt="", blake3_artifact="", mutation_pct=0.0,
            agent_bitmap=0, codie_ref=cid, scope=goal, agent_id=a,
            kind="swarm", note=f"{from_agent}: {goal}"[:160],
        ))
        posted.append({"agent": a, "turn_id": rec.turn_id})

    return {"ok": True, "cid": cid, "manifest_path": str(mpath),
            "routed": routed, "compile_out": compile_out,
            "pieces": [p["turn_id"] for p in pieces],
            "to_agents": to_agents, "goal": goal, "posted": posted}