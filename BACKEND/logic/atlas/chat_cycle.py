"""
chat_cycle.py — Fractal activity accumulator for ATLAS chat sessions.

Mental model (the user described this):
  Outer array = area slots (chat, behavior, tools, workflow, rag, dcc, mcp)
  Each slot starts at index 0 = "no action / idle" (never changes)
  When activity happens, the slot gets inner entries: [0, act_1, act_2, ...]
  Each activity entry can itself nest when it gets complex
  When an inner chain completes, it collapses to a content-addressed hash
  The collapsed hash is stored in bot_memory for cheap RAG lookup
  RAG uses the cycle fingerprint to decide if a session is worth including

.bb serialization: every cycle can be emitted as a bb-loop token.
"""
import json, hashlib, time, sqlite3
from typing import List, Dict, Any, Optional

# ── Canonical slot order (index = slot position) ────────────────────────
SLOTS = [
    "chat",      # 0 — the conversation itself
    "behavior",  # 1 — fork, branch, summarize, canonize
    "tools",     # 2 — eval, read, edit, send, click
    "workflow",  # 3 — mixmatch chains, pipeline steps
    "rag",       # 4 — context lookups, memory pulls
    "dcc",       # 5 — claims, conflicts, scope gates
    "mcp",       # 6 — tool calls, agent handoffs
]
IDLE_HASH = "0"   # content-address of "no action" — never changes

def _hash(data: Any) -> str:
    """SHA-256 of canonical JSON — content-address."""
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",",":")).encode()).hexdigest()[:32]

class ChatCycle:
    """
    Persistent fractal activity tree for one stream/session.

    tree[slot] = [0]  — idle
    tree[slot] = [0, {...act1...}, {...act2...}]  — active
    tree[slot] = [0, "hash_prev", {...actN...}]  — collapsed prior

    The 0 at index 0 is immovable. It represents the idle baseline.
    Every non-zero entry is an activity record with:
      {type, payload, ts, slot, iter, child_hash?, inner?}
    """

    def __init__(self, stream_id: str, db_path: str):
        self.stream_id = stream_id
        self.db_path = db_path
        self._ensure_table()
        self.tree = self._load()

    # ── Persistence ──────────────────────────────────────────────────────
    def _ensure_table(self):
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chat_cycles (
                stream_id TEXT PRIMARY KEY,
                cycle_json TEXT NOT NULL DEFAULT '{}',
                merkle_root TEXT DEFAULT '0',
                iteration INTEGER DEFAULT 0,
                ts REAL NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS ix_cycles_ts ON chat_cycles(ts)")
        conn.close()

    def _load(self) -> Dict[str, List[Any]]:
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        row = conn.execute(
            "SELECT cycle_json FROM chat_cycles WHERE stream_id=?", (self.stream_id,)
        ).fetchone()
        conn.close()
        if row:
            return json.loads(row[0])
        return {slot: [0] for slot in SLOTS}

    def _save(self):
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        root = self.merkle_root()
        conn.execute(
            "INSERT OR REPLACE INTO chat_cycles(stream_id, cycle_json, merkle_root, iteration, ts) VALUES(?,?,?,?,?)",
            (self.stream_id, json.dumps(self.tree), root, self.iteration(), time.time())
        )
        conn.close()

    # ── Public API ───────────────────────────────────────────────────────
    def tick(self, slot: str, act_type: str, payload: Optional[Dict] = None, inner: Optional[List] = None) -> str:
        """
        Record one activity tick in a slot.
        Returns the new content-address hash of the slot.
        """
        if slot not in SLOTS:
            slot = "chat"  # fallback
        now = time.time()
        entry = {
            "type": act_type,
            "payload": payload or {},
            "ts": now,
            "slot": slot,
            "iter": len(self.tree[slot])  # 0 is idle, so 1+ = activity iteration
        }
        if inner:
            entry["inner"] = inner

        # If the previous non-zero entry is raw (not collapsed), collapse it now
        # so the slot stays bounded. We keep at most 2 live entries + 1 collapsed.
        if len(self.tree[slot]) > 2:
            prev = self.tree[slot][1]   # the oldest live entry
            if isinstance(prev, dict):
                collapsed = _hash(prev)
                self.tree[slot][1] = collapsed
            # trim: keep [0, collapsed_hash, newest_entry]
            self.tree[slot] = self.tree[slot][:3]

        self.tree[slot].append(entry)
        self._save()
        return self.slot_hash(slot)

    def collapse_slot(self, slot: str) -> str:
        """Collapse all activity in a slot to a single hash. Slot becomes [0, hash]."""
        if slot not in SLOTS:
            return IDLE_HASH
        live = [e for e in self.tree[slot] if e != 0 and not isinstance(e, str)]
        if not live:
            self.tree[slot] = [0]
        else:
            self.tree[slot] = [0, _hash(live)]
        self._save()
        return self.slot_hash(slot)

    def slot_hash(self, slot: str) -> str:
        """Content-address of the current slot state."""
        if slot not in SLOTS:
            return IDLE_HASH
        return _hash(self.tree[slot])

    def merkle_root(self) -> str:
        """Content-address of the entire cycle tree."""
        return _hash(self.tree)

    def iteration(self) -> int:
        """Total activity count across all slots."""
        return sum(len(self.tree[s]) - 1 for s in SLOTS)

    def scope_fingerprint(self) -> Dict[str, Any]:
        """
        Lightweight summary for RAG inclusion check.
        {slot: (active_count, last_ts, top_hash, top_type), ...}
        """
        fp = {}
        for slot in SLOTS:
            entries = [e for e in self.tree[slot] if isinstance(e, dict)]
            if entries:
                last = entries[-1]
                fp[slot] = {
                    "count": len(entries),
                    "last_ts": last.get("ts", 0),
                    "top_hash": _hash(last)[:12],
                    "top_type": last.get("type", "unknown")
                }
            else:
                fp[slot] = {"count": 0, "last_ts": 0, "top_hash": IDLE_HASH, "top_type": "idle"}
        return fp

    def to_bb(self) -> str:
        """Emit as .bb token for the chain."""
        fp = self.scope_fingerprint()
        parts = [f"#{slot}[{v['count']};{v['top_hash']}]" for slot, v in fp.items() if v["count"] > 0]
        return " ".join(parts) if parts else "#cycle[0]"

    def is_heavy(self, threshold: int = 10) -> bool:
        """Should RAG skip this session because it's too chatty?"""
        return self.iteration() > threshold

    def rag_decision(self, query_ts: float, max_age: float = 3600) -> Dict[str, Any]:
        """
        Decide what to include from this cycle in a RAG context window.
        Returns: {include: bool, reason: str, slots: [...], hash: str}
        """
        fp = self.scope_fingerprint()
        active_slots = [s for s, v in fp.items() if v["count"] > 0]
        if not active_slots:
            return {"include": False, "reason": "idle", "slots": [], "hash": self.merkle_root()}
        if self.is_heavy(15):
            return {"include": False, "reason": "heavy", "slots": active_slots, "hash": self.merkle_root()}
        oldest_active = min(fp[s]["last_ts"] for s in active_slots)
        if query_ts - oldest_active > max_age:
            return {"include": False, "reason": "stale", "slots": active_slots, "hash": self.merkle_root()}
        return {"include": True, "reason": "live", "slots": active_slots, "hash": self.merkle_root()}

    # ── Class-level queries ──────────────────────────────────────────────
    @classmethod
    def load(cls, stream_id: str, db_path: str) -> "ChatCycle":
        return cls(stream_id, db_path)

    @classmethod
    def list_sessions(cls, db_path: str, limit: int = 100) -> List[Dict]:
        conn = sqlite3.connect(db_path, isolation_level=None)
        rows = conn.execute(
            "SELECT stream_id, merkle_root, iteration, ts FROM chat_cycles ORDER BY ts DESC LIMIT ?",
            (limit,)
        ).fetchall()
        conn.close()
        return [{"stream_id": r[0], "merkle_root": r[1], "iteration": r[2], "ts": r[3]} for r in rows]

    @classmethod
    def prune(cls, db_path: str, older_than: float = 86400 * 7):
        """Remove cycles older than N seconds (default 7 days)."""
        conn = sqlite3.connect(db_path, isolation_level=None)
        cutoff = time.time() - older_than
        conn.execute("DELETE FROM chat_cycles WHERE ts < ?", (cutoff,))
        conn.close()
