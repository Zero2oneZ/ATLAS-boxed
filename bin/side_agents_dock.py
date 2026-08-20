#!/usr/bin/env python3
"""ATLAS Side Agents Dock — Burst + Watch companion agent backend.

Spec: `atlas-side-agents-dock.md` (the chat-adjacent companion windows that
externalize async work; their output RAG-indexes into the agent-tier vector
store instead of dumping into the main chat).

Two flavors:
  - **Burst** — one-shot. Spawns, runs once, writes result to vector_db
    (scope=agent, scope_id=agent_id), dies. Operator queries the agent's
    private store later via @-handle.
  - **Watch** — long-running monitor. Spawns, runs every interval_s seconds
    until killed. Cumulative observations stored in same agent-tier store.

THIS module is spawn / kill / query / promote ONLY. It does NOT execute
watch loops in its own process — that's an external dispatcher's job
(bin/conductor or systemd timer reading pending watch agents).

State lives at `/data/Projects/ATLAS/slugs/<tenant>.side_agents.json`,
atomic-written under a threading.Lock. Vector output flows through
vector_db.vector_index_text (scope=agent, scope_id=agent_id) so the
three-tier RAG cascade can pick it up.

Public surface mirrors what server.py wires into `/burst` and `/watch`
operator commands plus the @-handle retrieval in flow_vector_recall.

Wave-A agent 5 / step_idx=5 / transformer-sites-fullbuild-2026-06-18.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Optional

# vector_db is a sibling module on PYTHONPATH (server.py imports it the same way).
# Import is module-level — vector_db is dep-light and safe.
from vector_db import (
    SCOPE_AGENT,
    SCOPE_PROJECT,
    vector_index_text,
    vector_open_scope,
    vector_query_scope,
)

ATLAS_ROOT = "/data/Projects/ATLAS"
SLUGS_DIR = f"{ATLAS_ROOT}/slugs"

# One lock per tenant slug file. Module-scoped dict so concurrent spawns
# don't trample each other on the JSON round-trip.
_TENANT_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _tenant_lock(tenant: str) -> threading.Lock:
    with _LOCKS_GUARD:
        lk = _TENANT_LOCKS.get(tenant)
        if lk is None:
            lk = threading.Lock()
            _TENANT_LOCKS[tenant] = lk
        return lk


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_tenant(tenant: Optional[str]) -> str:
    t = "".join(ch for ch in (tenant or "") if ch.isalnum() or ch in "-_")[:40]
    return t or "main"


def _slug_path(tenant: str) -> str:
    os.makedirs(SLUGS_DIR, exist_ok=True)
    return f"{SLUGS_DIR}/{_safe_tenant(tenant)}.side_agents.json"


def _load_slug(tenant: str) -> dict:
    """Read the side-agent slug file for a tenant. Returns a fresh skeleton
    if missing or unreadable (corrupt JSON is treated as missing — we never
    fail spawn because the bookkeeping file got mangled)."""
    p = _slug_path(tenant)
    if not os.path.isfile(p):
        return {"tenant": _safe_tenant(tenant), "agents": {}}
    try:
        with open(p) as g:
            data = json.load(g)
        if not isinstance(data, dict):
            return {"tenant": _safe_tenant(tenant), "agents": {}}
        data.setdefault("tenant", _safe_tenant(tenant))
        data.setdefault("agents", {})
        if not isinstance(data["agents"], dict):
            data["agents"] = {}
        return data
    except Exception:
        return {"tenant": _safe_tenant(tenant), "agents": {}}


def _save_slug(tenant: str, data: dict) -> None:
    """Atomic write: dump to .tmp then rename. Caller holds _tenant_lock."""
    p = _slug_path(tenant)
    tmp = p + ".tmp"
    with open(tmp, "w") as g:
        g.write(json.dumps(data, indent=2, sort_keys=True))
    os.replace(tmp, p)


def _new_agent_id(kind: str) -> str:
    """Format: side-{kind}-{6-char-hex}. Kind is lowercased + truncated to
    keep handles tweet-short. Uniqueness is per tenant; collision odds for
    6 hex chars on a per-tenant key space are negligible for the design
    target (max 5–7 active companions per Tom's UI spec)."""
    k = "".join(ch for ch in (kind or "") if ch.isalnum())[:8].lower() or "agent"
    return f"side-{k}-{secrets.token_hex(3)}"


# ─── Dataclass: external surface ───────────────────────────────────────────

@dataclass
class SideAgent:
    """A single Burst or Watch agent. Mirrors the on-disk JSON row."""
    agent_id: str
    kind: str                            # "burst" | "watch"
    prompt: str
    spawned_at: str                       # ISO
    last_run_at: Optional[str] = None
    status: str = "idle"                  # idle | running | completed | failed | killed
    # Fields not in the spec signature but written to disk so the dispatcher
    # has everything it needs without re-deriving:
    tenant: str = "main"
    chat_name: str = ""
    interval_s: int = 0                   # watch agents only; 0 for burst
    next_run_at: Optional[str] = None     # watch agents only
    runs: int = 0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, agent_id: str, row: dict) -> "SideAgent":
        return cls(
            agent_id=agent_id,
            kind=row.get("kind", "burst"),
            prompt=row.get("prompt", ""),
            spawned_at=row.get("spawned_at", ""),
            last_run_at=row.get("last_run_at"),
            status=row.get("status", "idle"),
            tenant=row.get("tenant", "main"),
            chat_name=row.get("chat_name", ""),
            interval_s=int(row.get("interval_s", 0) or 0),
            next_run_at=row.get("next_run_at"),
            runs=int(row.get("runs", 0) or 0),
        )


# ─── Spawn ─────────────────────────────────────────────────────────────────

def _spawn_common(tenant: str, chat_name: str, prompt: str, kind: str,
                  interval_s: int, agent_id: Optional[str]) -> SideAgent:
    """Shared spawn path: mint id, write slug row, open the agent's vector
    scope (creates the empty sqlite-vec DB so retrievals don't error on
    fresh agents)."""
    tenant = _safe_tenant(tenant)
    now = _now_iso()
    aid = agent_id or _new_agent_id(kind)

    next_run = now if kind == "watch" else None

    row = {
        "kind": kind,
        "chat_name": chat_name or "",
        "prompt": prompt or "",
        "interval_s": int(interval_s or 0),
        "spawned_at": now,
        "last_run_at": None,
        "next_run_at": next_run,
        "status": "idle",
        "runs": 0,
        "tenant": tenant,
    }

    with _tenant_lock(tenant):
        data = _load_slug(tenant)
        data["agents"][aid] = row
        _save_slug(tenant, data)

    # Open (create) the per-agent vector scope so downstream queries against
    # an empty agent return [] cleanly rather than "vector db unavailable".
    try:
        vector_open_scope(tenant, SCOPE_AGENT, aid)
    except Exception:
        # vector_db gracefully degrades on its own; this is best-effort.
        pass

    return SideAgent.from_dict(aid, row)


def burst_spawn(tenant: str, chat_name: str, prompt: str,
                agent_id: Optional[str] = None) -> SideAgent:
    """Spawn a one-shot Burst agent.

    Burst writes the row in status=idle with next_run_at=None. The external
    dispatcher (bin/conductor) picks up any burst with status=idle and
    runs=0, executes the prompt, calls `record_run()` here, and on success
    flips status to "completed". Output flows to vector_db scope=agent.
    """
    return _spawn_common(tenant, chat_name, prompt, kind="burst",
                         interval_s=0, agent_id=agent_id)


def watch_spawn(tenant: str, chat_name: str, prompt: str, interval_s: int = 300,
                agent_id: Optional[str] = None) -> SideAgent:
    """Spawn a long-running Watch agent.

    Watch writes the row with `next_run_at=now` so the first tick fires
    immediately, then `interval_s` between subsequent ticks. Stays alive
    until `kill_agent()` flips status to "killed".

    # STUB: watch execution requires external dispatcher (bin/conductor or
    # systemd timer); not wired here. Severity: high. See stubs.jsonl.
    """
    interval = max(30, int(interval_s or 300))   # floor at 30s, default 5min
    return _spawn_common(tenant, chat_name, prompt, kind="watch",
                         interval_s=interval, agent_id=agent_id)


# ─── List / kill ───────────────────────────────────────────────────────────

def list_active(tenant: str, chat_name: Optional[str] = None) -> list[SideAgent]:
    """All non-terminal Burst+Watch agents for a tenant. "Active" = status
    in {idle, running}. Terminal states (completed, failed, killed) are
    filtered out — UI shouldn't show them in the dock pill row.

    Optional `chat_name` filter narrows to one chat thread.
    """
    tenant = _safe_tenant(tenant)
    out: list[SideAgent] = []
    with _tenant_lock(tenant):
        data = _load_slug(tenant)
        for aid, row in data.get("agents", {}).items():
            if row.get("status") in ("completed", "failed", "killed"):
                continue
            if chat_name and row.get("chat_name") != chat_name:
                continue
            out.append(SideAgent.from_dict(aid, row))
    # Most recently spawned first — matches dock-pill ordering in the UI spec.
    out.sort(key=lambda a: a.spawned_at, reverse=True)
    return out


def kill_agent(tenant: str, agent_id: str) -> bool:
    """Mark a watch or pending burst as killed. The dispatcher MUST honor
    status="killed" by skipping future ticks. Returns True if the row was
    flipped, False if no such agent exists or was already terminal."""
    tenant = _safe_tenant(tenant)
    with _tenant_lock(tenant):
        data = _load_slug(tenant)
        row = data.get("agents", {}).get(agent_id)
        if not row:
            return False
        if row.get("status") in ("completed", "failed", "killed"):
            return False
        row["status"] = "killed"
        row["next_run_at"] = None
        _save_slug(tenant, data)
    return True


# ─── Run-recording (called by dispatcher after each burst/watch tick) ─────

def record_run(tenant: str, agent_id: str, output: str,
               status: str = "completed", source_path: str = "") -> dict:
    """Dispatcher callback: store one run's output into the agent's vector
    scope and bump the bookkeeping row.

    For burst: dispatcher passes status="completed" after the single run.
    For watch: dispatcher passes status="idle" (or "running" mid-tick) and
    this function recomputes `next_run_at = now + interval_s`. A failed
    tick should pass status="failed" — for watch that still extends
    next_run_at (the dispatcher decides retry policy elsewhere).

    Returns the index result from vector_index_text (so the dispatcher can
    log {ok, chunks}).
    """
    tenant = _safe_tenant(tenant)
    run_idx = 0
    with _tenant_lock(tenant):
        data = _load_slug(tenant)
        row = data.get("agents", {}).get(agent_id)
        if not row:
            return {"ok": False, "reason": "agent not found"}
        run_idx = int(row.get("runs", 0) or 0) + 1
        row["runs"] = run_idx
        row["last_run_at"] = _now_iso()
        row["status"] = status
        if row.get("kind") == "watch" and status != "killed":
            try:
                row["next_run_at"] = datetime.fromtimestamp(
                    time.time() + int(row.get("interval_s", 300) or 300),
                    tz=timezone.utc,
                ).strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                row["next_run_at"] = None
        else:
            row["next_run_at"] = None
        _save_slug(tenant, data)

    # Index the run's output into the agent-tier vector store. source_key
    # format follows the vector_db convention noted in its module docstring.
    source_key = f"agent:{agent_id}:{run_idx}"
    if not output or not str(output).strip():
        return {"ok": False, "chunks": 0, "reason": "empty output"}
    res = vector_index_text(tenant, SCOPE_AGENT, agent_id, source_key,
                            str(output), source_path=source_path)
    return res


# ─── Query / promote ──────────────────────────────────────────────────────

def query_agent_output(tenant: str, agent_id: str, query: str,
                       top_k: int = 5) -> list[dict]:
    """Search the agent's private vector store. Returns a list of hit
    dicts (artifact_id, chunk_idx, text, score, source_path). Empty list
    if the agent doesn't exist or has no chunks.

    This is what the @<agent-handle> token in main chat resolves to —
    instead of including the raw output, the bot retrieves a few relevant
    chunks (compression in action — see atlas-side-agents-dock.md "three
    compression vectors")."""
    tenant = _safe_tenant(tenant)
    res = vector_query_scope(tenant, SCOPE_AGENT, agent_id, query or "",
                             top_k=int(top_k or 5))
    return list(res.get("hits", []) or [])


def promote_to_project(tenant: str, agent_id: str,
                       folder_id: Optional[str] = None,
                       limit: int = 100) -> int:
    """CODIE-compressed promotion: agent → project tier.

    Per atlas-tiered-rag.md, completed agents promote their findings UP
    into the project (folder) tier, evicting the per-agent rows so the
    narrow tier stays small. Promotion is supposed to be a COMPRESSION
    event — 412 raw rows become ~12 dense summary chunks via CODIE.

    # STUB: CODIE compression for promote_to_project — gold-hunt confirmed
    # the CODIE Anthropic proxy is a 32-line stub (not real compression).
    # For now we do a raw copy of the top-`limit` chunks into the project
    # tier with `agent-promoted:<agent_id>:` source_key prefix. When the
    # real CODIE proxy lands (gold-hunt R3 work) the squeeze step inserts
    # between the read and the re-index. Severity: high. See stubs.jsonl.

    `folder_id` defaults to the agent's chat_name (best-fit when caller
    doesn't pass an explicit folder); if there's no folder match the
    promotion writes to scope_id=`tenant` as a fallback project bucket.
    Returns count of chunks promoted. Caller is expected to invoke
    `kill_agent()` separately after a successful promotion to release the
    dock pill.
    """
    tenant = _safe_tenant(tenant)

    # Resolve a target folder: explicit > chat_name (folder == chat for
    # the per-chat folder pattern Tom uses) > tenant-scoped catchall.
    if not folder_id:
        with _tenant_lock(tenant):
            data = _load_slug(tenant)
            row = data.get("agents", {}).get(agent_id) or {}
            folder_id = row.get("chat_name") or tenant

    # Pull every chunk from the agent-tier store. vector_query_scope with
    # an empty query returns nothing useful (no embedding) so we go direct
    # to the chunk_meta table via the open connection.
    con = vector_open_scope(tenant, SCOPE_AGENT, agent_id)
    if con is None:
        return 0
    try:
        rows = con.execute(
            "SELECT artifact_id, chunk_idx, source_path, text "
            "FROM chunk_meta ORDER BY ts DESC LIMIT ?",
            (max(1, min(int(limit), 1000)),),
        ).fetchall()
    except Exception:
        return 0

    promoted = 0
    for (aid_src, cidx, spath, txt) in rows:
        if not txt or len(str(txt).strip()) < 20:
            continue
        # STUB: pass-through copy; replace with codie_squeeze(txt) when
        # the real CODIE proxy ships. Stub-ledger severity: high.
        compressed = str(txt)
        source_key = f"agent-promoted:{agent_id}:{aid_src}:{cidx}"
        r = vector_index_text(tenant, SCOPE_PROJECT, folder_id,
                              source_key, compressed,
                              source_path=spath or f"agent:{agent_id}")
        if r.get("ok"):
            promoted += 1
    return promoted


# ─── Dispatcher view: "what's ready to run?" ──────────────────────────────

def list_pending(tenant: str, now_ts: Optional[float] = None) -> list[SideAgent]:
    """Helper for bin/conductor: return every agent (burst OR watch) whose
    next_run_at <= now AND status not in terminal set. Burst agents that
    haven't run yet (runs==0, status=idle) are returned regardless of
    next_run_at being None.

    NOT part of the public spec but the dispatcher will want it — exposing
    here keeps spawn/dispatch logic colocated."""
    tenant = _safe_tenant(tenant)
    now_ts = float(now_ts if now_ts is not None else time.time())
    out: list[SideAgent] = []
    with _tenant_lock(tenant):
        data = _load_slug(tenant)
        for aid, row in data.get("agents", {}).items():
            if row.get("status") in ("completed", "failed", "killed", "running"):
                continue
            kind = row.get("kind")
            if kind == "burst":
                if int(row.get("runs", 0) or 0) == 0:
                    out.append(SideAgent.from_dict(aid, row))
                continue
            if kind == "watch":
                nxt = row.get("next_run_at")
                if not nxt:
                    out.append(SideAgent.from_dict(aid, row))
                    continue
                try:
                    nxt_ts = datetime.strptime(nxt, "%Y-%m-%dT%H:%M:%SZ") \
                        .replace(tzinfo=timezone.utc).timestamp()
                except Exception:
                    nxt_ts = 0
                if nxt_ts <= now_ts:
                    out.append(SideAgent.from_dict(aid, row))
    return out


# ─── Tick: called by /api/side-agents/tick every 10s while dock is open ──

def tick(tenant: str) -> list[SideAgent]:
    """Advance overdue watch/burst agents to 'running' status so the dock
    pill reflects real state. Returns the updated active list.

    No execution happens here — bin/conductor owns the run loop. This call
    just makes the slug file reflect 'running' for agents whose next_run_at
    has passed so the UI doesn't show stale 'idle' indefinitely.
    """
    tenant = _safe_tenant(tenant)
    now_ts = time.time()
    with _tenant_lock(tenant):
        data = _load_slug(tenant)
        dirty = False
        for aid, row in data.get("agents", {}).items():
            if row.get("status") in ("completed", "failed", "killed", "running"):
                continue
            kind = row.get("kind")
            if kind == "burst" and int(row.get("runs", 0) or 0) == 0:
                row["status"] = "running"; dirty = True
            elif kind == "watch":
                nxt = row.get("next_run_at")
                if not nxt:
                    row["status"] = "running"; dirty = True; continue
                try:
                    nxt_ts = datetime.strptime(nxt, "%Y-%m-%dT%H:%M:%SZ") \
                        .replace(tzinfo=timezone.utc).timestamp()
                    if nxt_ts <= now_ts:
                        row["status"] = "running"; dirty = True
                except Exception:
                    pass
        if dirty:
            _save_slug(tenant, data)

    return list_active(tenant)


# ─── CLI sanity probe ─────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "selftest"
    if cmd == "selftest":
        t = "__side_agent_selftest__"
        # Clean any prior selftest state
        p = _slug_path(t)
        if os.path.isfile(p):
            os.remove(p)
        b = burst_spawn(t, "demo-chat", "scrape wiki for WW2")
        w = watch_spawn(t, "demo-chat", "watch inbox for Progressive reply", 600)
        active = list_active(t)
        pending = list_pending(t)
        print(json.dumps({
            "burst": b.to_dict(),
            "watch": w.to_dict(),
            "active": [a.to_dict() for a in active],
            "pending": [a.to_dict() for a in pending],
        }, indent=2))
        # Clean up
        if os.path.isfile(p):
            os.remove(p)
    elif cmd == "list" and len(sys.argv) > 2:
        for a in list_active(sys.argv[2]):
            print(json.dumps(a.to_dict()))
    else:
        print("usage: side_agents_dock.py [selftest | list <tenant>]")
