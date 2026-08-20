"""agent_chain engine — ASCII heartbeat + inline IDE chain.

State is kept as append-only events in stores/agent_chain_log.jsonl.
A canvas render folds those events into per-agent rows of symbols.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
STORE_DIR = ATLAS / "stores"
LOG_PATH = STORE_DIR / "agent_chain_log.jsonl"
AGENTS_PATH = STORE_DIR / "agent_chain_agents.json"
CONFLICTS_PATH = STORE_DIR / "agent_chain_conflicts.json"


def _now() -> float:
    return time.time()


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _ensure_store():
    STORE_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class SymbolConfig:
    heartbeat: str = "-<>"
    block_open: str = "<#"
    block_close: str = "#>"
    block_marker: str = "<@>"
    halt: str = "<|>"
    bang: str = "[>}"


DEFAULT_SYMBOLS = SymbolConfig()


@dataclass
class AgentChain:
    glyph: str
    name: str
    system_prompt: str
    agent_id: str
    created_at: float = field(default_factory=_now)
    color: str = "#74b9ff"
    active: bool = True

    def to_dict(self) -> dict:
        return {
            "glyph": self.glyph,
            "name": self.name,
            "system_prompt": self.system_prompt,
            "agent_id": self.agent_id,
            "created_at": self.created_at,
            "color": self.color,
            "active": self.active,
        }


class ChainStore:
    def __init__(self, log_path: Path = LOG_PATH, agents_path: Path = AGENTS_PATH, conflicts_path: Path = CONFLICTS_PATH):
        self.log_path = log_path
        self.agents_path = agents_path
        self.conflicts_path = conflicts_path
        _ensure_store()

    def append(self, event: dict) -> dict:
        event["t"] = _now()
        if "hash" not in event:
            event["hash"] = _sha(json.dumps(event, sort_keys=True, default=str))
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(event) + "\n")
        return event

    def events(self) -> list[dict]:
        if not self.log_path.exists():
            return []
        out = []
        with open(self.log_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        return out

    def save_agents(self, agents: dict[str, AgentChain]):
        with open(self.agents_path, "w", encoding="utf-8") as f:
            json.dump({k: v.to_dict() for k, v in agents.items()}, f, indent=2)

    def load_agents(self) -> dict[str, AgentChain]:
        if not self.agents_path.exists():
            return {}
        try:
            raw = json.loads(self.agents_path.read_text(encoding="utf-8"))
            return {k: AgentChain(**v) for k, v in raw.items()}
        except Exception:
            return {}

    def save_conflicts(self, conflicts: dict[str, dict]):
        with open(self.conflicts_path, "w", encoding="utf-8") as f:
            json.dump(conflicts, f, indent=2)

    def load_conflicts(self) -> dict[str, dict]:
        if not self.conflicts_path.exists():
            return {}
        try:
            return json.loads(self.conflicts_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        except Exception:
            return {}


STORE = ChainStore()


def _find_block_content(events: list[dict], agent_id: str, turn: int) -> list[str] | None:
    """Collect lines between a block_open and its matching block_close for an agent."""
    collecting: list[str] = []
    inside = False
    for e in events:
        if e.get("agent_id") != agent_id:
            continue
        if e.get("type") == "block_open" and e.get("turn") == turn:
            inside = True
            continue
        if inside and e.get("type") == "block_line":
            collecting.append(e.get("line", ""))
            continue
        if inside and e.get("type") == "block_close":
            return collecting
    return None


def _mention_target(content: str, agents: dict[str, AgentChain], default_agent_id: str) -> str:
    """Parse @Name or @agent_id from block content to route query."""
    m = re.search(r"@(\S+)", content)
    if not m:
        return default_agent_id
    name = m.group(1)
    for aid, a in agents.items():
        if name.lower() in (a.name.lower(), aid.lower(), a.glyph.lower()):
            return aid
    return default_agent_id


def launch_agent(glyph: str, name: str, system_prompt: str, color: str = "#74b9ff") -> dict:
    agents = STORE.load_agents()
    agent_id = f"chain:{name.lower().replace(' ', '_')}"
    if agent_id in agents:
        return {"ok": False, "error": f"agent {name} already exists"}
    a = AgentChain(glyph=glyph[:3], name=name, system_prompt=system_prompt, agent_id=agent_id, color=color)
    agents[agent_id] = a
    STORE.save_agents(agents)
    ev = STORE.append({
        "type": "launch",
        "agent_id": agent_id,
        "glyph": glyph,
        "name": name,
        "system_prompt": system_prompt,
    })
    # initial heartbeat so the glyph is visible immediately
    heartbeat(agent_id)
    return {"ok": True, "agent": a.to_dict(), "event": ev}


def heartbeat(agent_id: str, meta: dict | None = None) -> dict:
    agents = STORE.load_agents()
    if agent_id not in agents:
        return {"ok": False, "error": "agent not found"}
    events = STORE.events()
    turn = 1 + sum(1 for e in events if e.get("agent_id") == agent_id and e.get("type") == "heartbeat")
    ev = STORE.append({
        "type": "heartbeat",
        "agent_id": agent_id,
        "turn": turn,
        "meta": meta or {},
    })
    return {"ok": True, "event": ev, "turn": turn}


def block_open(agent_id: str, turn: int | None = None) -> dict:
    agents = STORE.load_agents()
    if agent_id not in agents:
        return {"ok": False, "error": "agent not found"}
    if turn is None:
        events = STORE.events()
        turn = 1 + sum(1 for e in events if e.get("agent_id") == agent_id and e.get("type") == "heartbeat")
    ev = STORE.append({
        "type": "block_open",
        "agent_id": agent_id,
        "turn": turn,
    })
    return {"ok": True, "event": ev, "turn": turn}


def block_line(agent_id: str, turn: int, line: str) -> dict:
    ev = STORE.append({
        "type": "block_line",
        "agent_id": agent_id,
        "turn": turn,
        "line": line,
    })
    return {"ok": True, "event": ev}


def block_close(agent_id: str, turn: int, lines: list[str] | None = None) -> dict:
    agents = STORE.load_agents()
    if agent_id not in agents:
        return {"ok": False, "error": "agent not found"}
    if lines is None:
        lines = _find_block_content(STORE.events(), agent_id, turn) or []
    content = "\n".join(lines).strip()
    target_id = _mention_target(content, agents, agent_id)
    block_hash = _sha(content) if content else ""
    ev = STORE.append({
        "type": "block_close",
        "agent_id": agent_id,
        "turn": turn,
        "lines": lines,
        "content": content,
        "block_hash": block_hash,
        "target_id": target_id,
    })
    # inline reply in the same chain
    reply = _synth_reply(content, agents.get(target_id, agents[agent_id]))
    reply_ev = STORE.append({
        "type": "block_reply",
        "agent_id": agent_id,
        "turn": turn,
        "reply": reply,
        "target_id": target_id,
    })
    # routed audit entry in target agent's chain
    routed_ev = STORE.append({
        "type": "routed_query",
        "agent_id": target_id,
        "from_agent": agent_id,
        "turn": turn,
        "content": content,
        "reply": reply,
    })
    return {"ok": True, "event": ev, "reply_event": reply_ev, "routed_event": routed_ev, "reply": reply}


def _synth_reply(content: str, agent: AgentChain) -> str:
    """Placeholder reply generator. Later routes to actual LLM/RAG."""
    if not content:
        return f"{agent.glyph}: no query"
    first_line = content.splitlines()[0][:40]
    return f"{agent.glyph}: received {first_line}..."


def bang(agent_id: str) -> dict:
    agents = STORE.load_agents()
    if agent_id not in agents:
        return {"ok": False, "error": "agent not found"}
    ev = STORE.append({
        "type": "bang",
        "agent_id": agent_id,
    })
    return {"ok": True, "event": ev}


def halt(agent_id: str, reason: str = "") -> dict:
    agents = STORE.load_agents()
    if agent_id not in agents:
        return {"ok": False, "error": "agent not found"}
    ev = STORE.append({
        "type": "halt",
        "agent_id": agent_id,
        "reason": reason,
    })
    return {"ok": True, "event": ev}


def query_block(agent_id: str, turn: int, query: str) -> dict:
    """Explicit query at a block/turn — returns RAG-style context summary."""
    agents = STORE.load_agents()
    if agent_id not in agents:
        return {"ok": False, "error": "agent not found"}
    # collect prior context: last 10 events for this agent
    prior = [e for e in STORE.events() if e.get("agent_id") == agent_id][-10:]
    ctx = "\n".join(_event_summary(e) for e in prior)
    reply = f"context at {agent_id} turn {turn}:\n{ctx}"
    ev = STORE.append({
        "type": "query",
        "agent_id": agent_id,
        "turn": turn,
        "query": query,
        "reply": reply,
    })
    return {"ok": True, "event": ev, "reply": reply}


def _event_summary(e: dict) -> str:
    t = e.get("type")
    if t == "heartbeat":
        return f"-<> turn {e.get('turn')}"
    if t == "block_open":
        return f"<# turn {e.get('turn')}"
    if t == "block_close":
        return f"#> {e.get('block_hash', '')[:8]}"
    if t == "bang":
        return "[>}"
    if t == "halt":
        return f"<|> {e.get('reason', '')}"
    return f"{t}"


def _canon_dir(cid: str) -> Path:
    d = ATLAS / "stores" / "agent_chain_conflicts" / cid
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_canon(cid: str, pair: list[str], scope: str, file: str, reason: str, offender: dict):
    d = _canon_dir(cid)
    ts = _now()
    # CLAUDE.md — identity / rules for this conflict scope
    (d / "CLAUDE.md").write_text(
        f"# Conflict CLAUDE.md\n\ncid: {cid}\npair: {pair}\nscope: {scope}\nfile: {file}\n"
        f"reason: {reason}\nopened_at: {ts}\noffender: {json.dumps(offender)}\n"
        "\nRule: resolve by adding agreement claims, never by overwriting.\n"
    )
    # SKILLS.md — skills/tools relevant
    (d / "SKILLS.md").write_text(
        f"# Conflict SKILLS.md\n\ncid: {cid}\n\n- bin/dcc\n- bin/sen_cc_mm_loop\n- agent_chain conflict_chat\n"
        "- CLAUDE.md reconciliation process\n"
    )
    # CORI.md — chain of responsibility / involved agents
    (d / "CORI.md").write_text(
        f"# Conflict CORI.md\n\ncid: {cid}\nagents: {pair}\nscope: {scope}\n"
        "responsibility: negotiate in pair chat until agreement hash is posted.\n"
    )
    # PASTHASH.md — state before conflict
    past_hash = _sha(f"{cid}:{scope}:{file}:{reason}:{ts}")
    (d / "PASTHASH.md").write_text(
        f"# PASTHASH.md\n\ncid: {cid}\npast_hash: {past_hash}\nopened_at: {ts}\n"
        f"offender_record: {json.dumps(offender)}\n"
    )
    return past_hash


def _write_future_hash(cid: str, agreement: str):
    d = _canon_dir(cid)
    future_hash = _sha(agreement)
    (d / "FUTUREHASH.md").write_text(
        f"# FUTUREHASH.md\n\ncid: {cid}\nfuture_hash: {future_hash}\n"
        f"resolved_at: {_now()}\nagreement: {agreement}\n"
    )
    return future_hash


def conflict_open(agent_ids: list[str], scope: str, file: str, reason: str, offender: dict | None = None) -> dict:
    agents = STORE.load_agents()
    pair = [a for a in agent_ids if a in agents]
    if len(pair) < 2:
        return {"ok": False, "error": "need at least 2 existing agents"}
    cid = _sha(f"{sorted(pair)}:{scope}:{file}:{_now()}")
    offender = offender or {}
    past_hash = _write_canon(cid, pair, scope, file, reason, offender)
    conflicts = STORE.load_conflicts()
    conflicts[cid] = {
        "cid": cid,
        "pair": pair,
        "scope": scope,
        "file": file,
        "reason": reason,
        "offender": offender,
        "past_hash": past_hash,
        "status": "open",
        "opened_at": _now(),
        "chat": [],
    }
    STORE.save_conflicts(conflicts)
    ev = STORE.append({
        "type": "conflict_open",
        "cid": cid,
        "pair": pair,
        "scope": scope,
        "file": file,
        "reason": reason,
        "offender": offender,
        "past_hash": past_hash,
    })
    # halt all involved agents until resolved
    for aid in pair:
        halt(aid, f"conflict {cid[:8]}: {reason}")
    return {"ok": True, "cid": cid, "past_hash": past_hash, "event": ev}


def conflict_chat(cid: str, from_agent: str, line: str) -> dict:
    conflicts = STORE.load_conflicts()
    if cid not in conflicts:
        return {"ok": False, "error": "conflict not found"}
    c = conflicts[cid]
    if from_agent not in c["pair"]:
        return {"ok": False, "error": "agent not in conflict pair"}
    entry = {"from": from_agent, "line": line, "t": _now()}
    c["chat"].append(entry)
    STORE.save_conflicts(conflicts)
    ev = STORE.append({
        "type": "conflict_chat",
        "cid": cid,
        "from_agent": from_agent,
        "line": line,
    })
    return {"ok": True, "event": ev, "chat": c["chat"]}


def conflict_resolve(cid: str, agreement: str, from_agent: str = "") -> dict:
    conflicts = STORE.load_conflicts()
    if cid not in conflicts:
        return {"ok": False, "error": "conflict not found"}
    c = conflicts[cid]
    future_hash = _write_future_hash(cid, agreement)
    c["status"] = "resolved"
    c["agreement"] = agreement
    c["future_hash"] = future_hash
    c["resolved_at"] = _now()
    c["resolved_by"] = from_agent
    STORE.save_conflicts(conflicts)
    ev = STORE.append({
        "type": "conflict_resolve",
        "cid": cid,
        "agreement": agreement,
        "future_hash": future_hash,
        "from_agent": from_agent,
    })
    # un-halt involved agents by banging them back to start
    for aid in c["pair"]:
        bang(aid)
    return {"ok": True, "future_hash": future_hash, "event": ev}


def get_conflicts(status: str | None = None) -> dict:
    conflicts = STORE.load_conflicts()
    if status:
        conflicts = {k: v for k, v in conflicts.items() if v.get("status") == status}
    return conflicts


def get_state(symbols: SymbolConfig = DEFAULT_SYMBOLS) -> dict:
    agents = STORE.load_agents()
    events = STORE.events()
    rows: list[dict] = []
    for aid in agents:
        a = agents[aid]
        cells: list[dict] = []
        halted = False
        for e in events:
            if e.get("agent_id") != aid:
                continue
            t = e.get("type")
            if t == "heartbeat":
                if not halted:
                    cells.append({"kind": "heartbeat", "turn": e.get("turn"), "sym": symbols.heartbeat})
            elif t == "block_open":
                if not halted:
                    cells.append({"kind": "block_open", "turn": e.get("turn"), "sym": symbols.block_open})
            elif t == "block_close":
                if not halted:
                    cells.append({"kind": "block_marker", "turn": e.get("turn"), "sym": symbols.block_marker, "hash": e.get("block_hash", "")})
                    if e.get("reply"):
                        cells.append({"kind": "reply", "turn": e.get("turn"), "text": e["reply"]})
            elif t == "block_reply":
                if not halted:
                    cells.append({"kind": "reply", "turn": e.get("turn"), "text": e.get("reply", "")})
            elif t == "bang":
                cells.append({"kind": "bang", "sym": symbols.bang})
                halted = False
            elif t == "halt":
                cells.append({"kind": "halt", "sym": symbols.halt, "reason": e.get("reason", "")})
                halted = True
        rows.append({
            "agent_id": aid,
            "glyph": a.glyph,
            "name": a.name,
            "color": a.color,
            "active": a.active,
            "cells": cells,
        })
    return {
        "agents": {k: v.to_dict() for k, v in agents.items()},
        "rows": rows,
        "symbols": symbols.__dict__,
        "conflicts": STORE.load_conflicts(),
    }
