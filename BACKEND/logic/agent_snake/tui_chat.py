"""OURO chat — prompt an agent, grow the <>-<>-<> chain by one turn.

The grid IS the chain: each prompt→response appends a new <> segment (OURO §2:
"eat → grow, task closes → body +1"). Conflicts render as [ ]. Default route is
local ollama (zero-budget rule); route_api :7100 /v1/chat/completions is the
cloud fallback. Every prompt+response is logged to the tape AND posted to DCC
(prompt = a claim, response = a checkpoint claim), so other agents see it.
"""
from __future__ import annotations

import json
import time
import urllib.request
from typing import Any

try:
    from .dcc_bridge import post_claim as dcc_post_claim, register as dcc_register
    from .tui_tape import (
        TAPE, Record, P0_CONTROL, P1_TASK,
        BODIES, all_flags as tui_all_flags, flag_turn as tui_flag_turn,
        resolve_turn as tui_resolve_turn, turn_detail as tui_turn_detail,
    )
except ImportError:
    from dcc_bridge import post_claim as dcc_post_claim, register as dcc_register
    from tui_tape import (
        TAPE, Record, P0_CONTROL, P1_TASK,
        BODIES, all_flags as tui_all_flags, flag_turn as tui_flag_turn,
        resolve_turn as tui_resolve_turn, turn_detail as tui_turn_detail,
    )

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
ROUTE_API_URL = "http://127.0.0.1:7100/v1/chat/completions"
DEFAULT_MODEL = "qwen3.5:0.8b"  # local, zero-budget (smallest available ollama model)


def _ensure_agent(agent_id: str):
    if agent_id:
        dcc_register(agent_id, "agent", f"chat agent ({agent_id})")


def _ollama(model: str, messages: list[dict], timeout: int = 120) -> str:
    body = json.dumps({"model": model, "messages": messages, "stream": False}).encode()
    req = urllib.request.Request(OLLAMA_URL, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read())
    return (data.get("message") or {}).get("content", "") or ""


def _route_api(model: str, messages: list[dict], timeout: int = 120) -> str:
    body = json.dumps({"model": model, "messages": messages, "stream": False}).encode()
    req = urllib.request.Request(ROUTE_API_URL, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read())
    try:
        return data["choices"][0]["message"]["content"]
    except Exception:
        return ""


def prompt_agent(scope: str, message: str, agent_id: str = "agent:ouro",
                 model: str | None = None, route: str = "ollama",
                 system: str | None = None) -> dict[str, Any]:
    """User prompt → agent response. Appends a prompt <> and a response <> to
    the tape, posts DCC claims, returns the response + the new turn ids."""
    _ensure_agent(agent_id)
    model = model or DEFAULT_MODEL
    sys_msg = system or ("You are an ATLAS coordination agent. Reply concisely "
                         "(<= 4 lines). You are aware other agents may be working "
                         "the same scope; if a conflict is likely, say so.")
    messages = [{"role": "system", "content": sys_msg},
                {"role": "user", "content": f"[scope:{scope}] {message}"}]

    t0 = time.time()
    try:
        if route == "route_api":
            response = _route_api(model, messages)
        else:
            response = _ollama(model, messages)
    except Exception as e:
        # fall back to the other route, then give up
        try:
            response = _route_api(model, messages) if route != "route_api" else _ollama(model, messages)
        except Exception as e2:
            response = f"[error: {e2}]"
    dt = round(time.time() - t0, 2)

    parent = TAPE.latest().turn_id if TAPE.latest() else 0

    # prompt turn (a <PROMPT> segment)
    p_rec = Record(turn_id=0, parent_id=parent, ts_nanos=time.time_ns(),
                   plane_mask=P0_CONTROL, state="DONE", entropy=0.0,
                   blake3_prompt="", blake3_artifact="", mutation_pct=0.0,
                   agent_bitmap=0, codie_ref="", scope=scope, agent_id="human-user",
                   kind="prompt", note=message[:160])
    TAPE.append(p_rec)
    BODIES.append(p_rec.turn_id, prompt=message, response="")
    dcc_post_claim("prompt", scope, {"by": "human-user", "message": message[:300]}, agent="human-user")

    # response turn (a <RESPONSE> segment)
    r_rec = Record(turn_id=0, parent_id=p_rec.turn_id, ts_nanos=time.time_ns(),
                   plane_mask=P1_TASK, state="DONE", entropy=0.0,
                   blake3_prompt="", blake3_artifact="", mutation_pct=0.0,
                   agent_bitmap=0, codie_ref="", scope=scope, agent_id=agent_id,
                   kind="response", note=response[:160])
    TAPE.append(r_rec)
    BODIES.append(r_rec.turn_id, prompt=message, response=response)
    dcc_post_claim("checkpoint", scope,
                   {"by": agent_id, "model": model, "route": route,
                    "dt_s": dt, "response": response[:300]}, agent=agent_id)

    return {"scope": scope, "agent": agent_id, "model": model, "route": route,
            "response": response, "dt_s": dt,
            "prompt_turn": p_rec.turn_id, "response_turn": r_rec.turn_id}


def _segment_for_turn(t: Record, flags: dict) -> dict:
    """Map one tape turn to a chain segment dict.

    DONE=<>, RUN=·, FLAG/conflict=[], GHOST=░, OPEN=?. Cross-agent notifications
    (swarm/notify) render as a red ▲; resolutions (resolved/ack) as a green [EMOJI].
    A manual flag overlay overrides the turn's own state to red [].
    """
    flagged = flags.get(str(t.turn_id))
    if t.kind in ("swarm", "notify"):
        glyph, cls = "▲", "conflict"
    elif t.kind in ("resolved", "ack"):
        glyph, cls = "[EMOJI]", "done"
    elif t.state == "FLAG" or t.kind in ("conflict", "tri1_open"):
        glyph, cls = "[]", "conflict"
    elif t.state == "GHOST":
        glyph, cls = "░", "ghost"
    elif t.state == "RUN":
        glyph, cls = "·", "run"
    elif t.state == "DONE":
        glyph, cls = "<>", "done"
    else:
        glyph, cls = "?", "open"
    # a manual flag on a non-swarm turn overrides to red []
    if flagged and t.kind not in ("swarm", "notify"):
        glyph, cls = "[]", "conflict"
    return {
        "turn_id": t.turn_id, "glyph": glyph, "cls": cls, "kind": t.kind,
        "scope": t.scope, "note": t.note, "agent_id": t.agent_id,
        "parent_id": t.parent_id, "codie_ref": t.codie_ref, "flagged": bool(flagged),
    }


CHAIN_KINDS = {
    "prompt", "response", "checkpoint", "conflict", "resolved",
    "swarm", "notify", "ack", "tri1_open",
    "zone_open", "zone_applied", "zone_proposed",
}


def _chain_turns(only_chat: bool = True) -> list[Record]:
    turns = TAPE.all_turns()
    if only_chat:
        turns = [t for t in turns if t.kind in CHAIN_KINDS]
    return turns


def chain_as_segments(only_chat: bool = True) -> dict[str, Any]:
    """Render the tape as a <>-<>-<> chain. Each turn = one segment.
    Returns the chain string + a click_map (turn_id per segment)."""
    flags = tui_all_flags()
    turns = _chain_turns(only_chat)
    segs = [_segment_for_turn(t, flags) for t in turns]
    chain = "-".join(s["glyph"] for s in segs) or "(empty — prompt an agent to grow the chain)"
    return {"chain": chain, "segments": segs, "count": len(segs)}


def chain_as_lanes(only_chat: bool = True) -> dict[str, Any]:
    """Group chain turns by agent into parallel lanes on a shared turn axis.

    A prompt turn (agent_id='human-user') is attributed to the lane of the agent
    that responded to it (its first child response), so the human's prompt appears
    on the agent's lane, not on a stray 'human-user' lane. Each lane's segments are
    ordered by turn_id; the shared axis is the sorted union of all turn_ids, so the
    frontend can place every segment at its global index and lanes align in time.
    """
    flags = tui_all_flags()
    turns = _chain_turns(only_chat)
    if not turns:
        return {"lanes": [], "axis_turn_ids": [], "max_turn": 0}

    by_id = {t.turn_id: t for t in turns}

    def _lane_of(t: Record) -> str:
        if t.kind == "prompt":
            for c in turns:
                if c.parent_id == t.turn_id and c.kind in ("response", "checkpoint", "swarm", "notify"):
                    return c.agent_id or "chat"
            return t.agent_id or "human-user"
        return t.agent_id or "chat"

    lanes_map: dict[str, list[Record]] = {}
    for t in turns:
        lanes_map.setdefault(_lane_of(t), []).append(t)

    axis = sorted(by_id)
    lanes = []
    for agent_id, recs in sorted(lanes_map.items(), key=lambda kv: (-len(kv[0]) and kv[0])):
        recs_sorted = sorted(recs, key=lambda r: r.turn_id)
        lanes.append({
            "agent_id": agent_id,
            "label": agent_id,
            "head_turn": recs_sorted[-1].turn_id,
            "segments": [_segment_for_turn(t, flags) for t in recs_sorted],
        })
    # sort lanes by head_turn desc so the most-recently-active lane is on top
    lanes.sort(key=lambda l: -l["head_turn"])
    return {"lanes": lanes, "axis_turn_ids": axis, "max_turn": max(axis)}


def prompt_piece(turn_id: int, message: str, agent_id: str = "agent:ouro",
                 model: str | None = None, route: str = "ollama",
                 system: str | None = None) -> dict[str, Any]:
    """Context-window compression: prompt the agent with ONLY the targeted piece's
    chain-of-thought as context (its prompt+response bodies from the sidecar), plus
    the new message. The rest of the chain is burned. The new turns are children of
    the targeted piece (parent_id chain), so the expand view's child-turns list
    grows. This is the 'target a few direct decisions' primitive."""
    _ensure_agent(agent_id)
    rec = TAPE.read(int(turn_id))
    if rec is None:
        return {"error": f"turn {turn_id} not found"}
    body = BODIES.get(int(turn_id)) or {}
    piece_prompt = body.get("prompt", "") or (rec.note if rec.kind == "prompt" else "")
    piece_response = body.get("response", "") or (rec.note if rec.kind == "response" else "")
    model = model or DEFAULT_MODEL
    sys_msg = system or ("You are an ATLAS coordination agent. You are continuing "
                         "one specific piece of a chain of thought (provided below). "
                         "Reply concisely (<= 6 lines). Stay within this piece's scope; "
                         "do not reference anything outside it.")
    ctx = (f"[scope:{rec.scope}] previous piece of the chain-of-thought:\n"
           f"PROMPT: {piece_prompt[:800]}\n---\n"
           f"RESPONSE: {piece_response[:1200]}\n---\n"
           f"[follow-up] {message}")
    messages = [{"role": "system", "content": sys_msg},
                {"role": "user", "content": ctx}]

    t0 = time.time()
    try:
        if route == "route_api":
            response = _route_api(model, messages)
        else:
            response = _ollama(model, messages)
    except Exception as e:
        try:
            response = _route_api(model, messages) if route != "route_api" else _ollama(model, messages)
        except Exception as e2:
            response = f"[error: {e2}]"
    dt = round(time.time() - t0, 2)

    # new prompt turn, child of the targeted piece
    p_rec = Record(turn_id=0, parent_id=int(turn_id), ts_nanos=time.time_ns(),
                   plane_mask=P0_CONTROL, state="DONE", entropy=0.0,
                   blake3_prompt="", blake3_artifact="", mutation_pct=0.0,
                   agent_bitmap=0, codie_ref="", scope=rec.scope, agent_id="human-user",
                   kind="prompt", note=message[:160])
    TAPE.append(p_rec)
    BODIES.append(p_rec.turn_id, prompt=message, response="")
    dcc_post_claim("prompt", rec.scope, {"by": "human-user", "message": message[:300],
                                          "piece": int(turn_id)}, agent="human-user")

    r_rec = Record(turn_id=0, parent_id=p_rec.turn_id, ts_nanos=time.time_ns(),
                   plane_mask=P1_TASK, state="DONE", entropy=0.0,
                   blake3_prompt="", blake3_artifact="", mutation_pct=0.0,
                   agent_bitmap=0, codie_ref="", scope=rec.scope, agent_id=agent_id,
                   kind="response", note=response[:160])
    TAPE.append(r_rec)
    BODIES.append(r_rec.turn_id, prompt=message, response=response)
    dcc_post_claim("checkpoint", rec.scope,
                   {"by": agent_id, "model": model, "route": route, "dt_s": dt,
                    "response": response[:300], "piece": int(turn_id)}, agent=agent_id)

    return {"scope": rec.scope, "agent": agent_id, "model": model, "route": route,
            "response": response, "dt_s": dt, "piece_turn": int(turn_id),
            "prompt_turn": p_rec.turn_id, "response_turn": r_rec.turn_id}