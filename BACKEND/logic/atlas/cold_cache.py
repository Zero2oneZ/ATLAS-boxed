"""
cold_cache.py — Pre-loop auto-label + nonlinear relevance cache for ATLAS.

Doctrine (from user insight):
  - Python does the heavy lifting BEFORE RAG queries.
  - Every turn, file, and artifact gets a content-addressed label (cold code).
  - Order is random across sessions; the PRODUCT at the end matters.
  - CLAUDE.md / SKILL.md become append-only history + perspective filters.
  - A session can "wear an old face with new eyes" — personas reconstruct from labels.
  - The whole thing is a soft git workflow: changes reorganize, not destroy.

.bb labeling:
  #cold[hash;slot;type;ts] → canonical token emitted per item
  #perspective[agent_id;goal_hash;mask] → how an old agent viewed this
"""
import json, hashlib, time, sqlite3, re, os, glob
from typing import Dict, Any, List, Optional, Tuple
from dataclasses import dataclass, asdict

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
DB_PATH = f"{ATLAS}/stores/bot_memory.sqlite"

# ── Cold-code content address ─────────────────────────────────────────
def _cold_code(data: Any) -> str:
    """SHA-256 → first 16 chars = content-address label."""
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]

def _snippet(text: str, max_len: int = 80) -> str:
    """Compress text to a cold-snippet (first N chars, normalized)."""
    cleaned = re.sub(r"\s+", " ", text.strip().lower())
    return cleaned[:max_len]

# ── Data structures ───────────────────────────────────────────────────
@dataclass
class ColdLabel:
    """One content-addressed label attached to any item."""
    cold_hash: str
    slot: str          # chat | behavior | tools | workflow | rag | dcc | mcp | file | skill | perspective
    type: str          # user_msg | fork | mask_switch | eval | file_change | claude_md | skill_md
    ts: float
    stream_id: str
    snippet: str       # compressed preview
    meta: Dict[str, Any] = None

    def to_bb(self) -> str:
        return f"#cold[{self.cold_hash};{self.slot};{self.type};{int(self.ts)}]"

    def to_dict(self) -> Dict:
        return {**asdict(self), "bb": self.to_bb()}

@dataclass
class Perspective:
    """How an agent viewed an item — reconstructible from labels."""
    perspective_id: str   # cold hash of (agent_id + goal_hash + mask)
    agent_id: str
    goal_hash: str        # hash of the goal/context this agent was operating under
    mask: str
    view_type: str        # focus | ignore | refactor | extend | archive
    cold_labels: List[str]  # list of cold_hashes this perspective touched
    ts: float

    def to_bb(self) -> str:
        return f"#perspective[{self.agent_id};{self.goal_hash[:8]};{self.mask}]"

# ── ColdCache engine ──────────────────────────────────────────────────
class ColdCache:
    """
    The pre-loop layer.
    Every read/write hits SQLite but the hot path stays in-memory via lazy load.
    """

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._ensure_tables()
        self._hot: Dict[str, Any] = {}  # in-memory cache for this process

    # ── Schema ───────────────────────────────────────────────────────
    def _ensure_tables(self):
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cold_labels (
                cold_hash TEXT PRIMARY KEY,
                slot TEXT NOT NULL,
                type TEXT NOT NULL,
                ts REAL NOT NULL,
                stream_id TEXT NOT NULL,
                snippet TEXT,
                meta_json TEXT DEFAULT '{}',
                bb_token TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS ix_cold_slot ON cold_labels(slot, type)")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_cold_ts ON cold_labels(ts DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_cold_stream ON cold_labels(stream_id)")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS perspectives (
                perspective_id TEXT PRIMARY KEY,
                agent_id TEXT NOT NULL,
                goal_hash TEXT NOT NULL,
                mask TEXT NOT NULL,
                view_type TEXT DEFAULT 'focus',
                cold_labels_json TEXT DEFAULT '[]',
                ts REAL NOT NULL,
                bb_token TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS ix_persp_agent ON perspectives(agent_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_persp_goal ON perspectives(goal_hash)")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS nonlinear_links (
                from_hash TEXT NOT NULL,
                to_hash TEXT NOT NULL,
                link_type TEXT DEFAULT 'relevant',
                score REAL DEFAULT 0.0,
                ts REAL NOT NULL,
                PRIMARY KEY (from_hash, to_hash)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS ix_link_from ON nonlinear_links(from_hash)")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_link_score ON nonlinear_links(score DESC)")
        conn.close()

    # ── Label emission ───────────────────────────────────────────────
    def label(self, slot: str, type_: str, stream_id: str, payload: Any,
              snippet: str = "", meta: Dict = None) -> ColdLabel:
        """
        Auto-label any item. Returns the label (already stored).
        This is the entry point — call this on every turn, file change, etc.
        """
        ts = time.time()
        meta = meta or {}
        full_data = {"slot": slot, "type": type_, "stream_id": stream_id,
                     "payload": payload, "ts": ts, "meta": meta}
        cold_hash = _cold_code(full_data)
        snippet = snippet or _snippet(str(payload))

        label = ColdLabel(
            cold_hash=cold_hash, slot=slot, type=type_, ts=ts,
            stream_id=stream_id, snippet=snippet, meta=meta
        )

        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.execute("""
            INSERT OR IGNORE INTO cold_labels(cold_hash, slot, type, ts, stream_id, snippet, meta_json, bb_token)
            VALUES(?,?,?,?,?,?,?,?)
        """, (cold_hash, slot, type_, ts, stream_id, snippet,
              json.dumps(meta), label.to_bb()))
        conn.close()

        self._hot[cold_hash] = label.to_dict()
        return label

    # ── Nonlinear relevance ──────────────────────────────────────────
    def link(self, from_hash: str, to_hash: str, link_type: str = "relevant",
             score: float = 0.5):
        """Create a bidirectional nonlinear link between two cold labels."""
        ts = time.time()
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.execute("""
            INSERT OR REPLACE INTO nonlinear_links(from_hash, to_hash, link_type, score, ts)
            VALUES(?,?,?,?,?)
        """, (from_hash, to_hash, link_type, score, ts))
        conn.execute("""
            INSERT OR REPLACE INTO nonlinear_links(from_hash, to_hash, link_type, score, ts)
            VALUES(?,?,?,?,?)
        """, (to_hash, from_hash, link_type, score, ts))
        conn.close()

    def grab_bag(self, seed_hashes: List[str], depth: int = 2,
                 min_score: float = 0.3, max_items: int = 50) -> List[Dict]:
        """
        The "big cache of nonlinear relevance."
        Start from seed hashes, walk links up to N depth, score by proximity.
        Returns sorted list of related items.
        """
        # Don't mark seeds as visited immediately — let links BETWEEN seeds surface
        visited: set = set()
        frontier = list(seed_hashes)
        results: Dict[str, float] = {}

        for d in range(depth):
            if not frontier:
                break
            next_frontier = []
            for h in frontier:
                visited.add(h)
                conn = sqlite3.connect(self.db_path, isolation_level=None)
                rows = conn.execute("""
                    SELECT to_hash, link_type, score FROM nonlinear_links
                    WHERE from_hash = ? AND score >= ?
                """, (h, min_score)).fetchall()
                conn.close()
                for to_h, lt, sc in rows:
                    if to_h not in visited:
                        visited.add(to_h)
                        decay = 0.7 ** (d + 1)  # score decays with depth
                        results[to_h] = results.get(to_h, 0) + sc * decay
                        next_frontier.append(to_h)
            frontier = next_frontier

        # Fetch actual labels for top results
        sorted_hashes = sorted(results.items(), key=lambda x: x[1], reverse=True)[:max_items]
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        out = []
        for h, sc in sorted_hashes:
            row = conn.execute("""
                SELECT cold_hash, slot, type, ts, stream_id, snippet, meta_json, bb_token
                FROM cold_labels WHERE cold_hash = ?
            """, (h,)).fetchone()
            if row:
                out.append({
                    "cold_hash": row[0], "slot": row[1], "type": row[2],
                    "ts": row[3], "stream_id": row[4], "snippet": row[5],
                    "meta": json.loads(row[6] or "{}"), "bb": row[7],
                    "score": round(sc, 4)
                })
        conn.close()
        return out

    # ── Perspective management ───────────────────────────────────────
    def record_perspective(self, agent_id: str, goal_hash: str, mask: str,
                           view_type: str, cold_labels: List[str]) -> Perspective:
        """
        Record how an agent viewed a set of items.
        This enables "old face with new eyes" — reconstruct later.
        """
        ts = time.time()
        persp_data = {"agent_id": agent_id, "goal_hash": goal_hash,
                      "mask": mask, "view_type": view_type, "ts": ts}
        persp_id = _cold_code(persp_data)
        p = Perspective(
            perspective_id=persp_id, agent_id=agent_id, goal_hash=goal_hash,
            mask=mask, view_type=view_type, cold_labels=cold_labels, ts=ts
        )
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.execute("""
            INSERT OR REPLACE INTO perspectives(perspective_id, agent_id, goal_hash, mask, view_type, cold_labels_json, ts, bb_token)
            VALUES(?,?,?,?,?,?,?,?)
        """, (persp_id, agent_id, goal_hash, mask, view_type,
              json.dumps(cold_labels), ts, p.to_bb()))
        conn.close()
        return p

    def perspectives_for_goal(self, goal_hash: str) -> List[Dict]:
        """All perspectives that touched a given goal — historical view."""
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        rows = conn.execute("""
            SELECT perspective_id, agent_id, mask, view_type, cold_labels_json, ts, bb_token
            FROM perspectives WHERE goal_hash = ? ORDER BY ts DESC
        """, (goal_hash,)).fetchall()
        conn.close()
        return [{
            "perspective_id": r[0], "agent_id": r[1], "mask": r[2],
            "view_type": r[3], "cold_labels": json.loads(r[4] or "[]"),
            "ts": r[5], "bb": r[6]
        } for r in rows]

    # ── CLAUDE.md / SKILL.md as history ──────────────────────────────
    def index_claude_md(self, path: str = f"{ATLAS}/CLAUDE.md") -> ColdLabel:
        """Index the current CLAUDE.md as a historical perspective."""
        try:
            with open(path, "r") as f:
                content = f.read()
        except FileNotFoundError:
            return None
        # Hash of content = identity of this version
        content_hash = _cold_code(content)
        # Extract any "##" sections as snippets
        sections = re.findall(r'^##\s+(.+)$', content, re.MULTILINE)
        snippet = f"v:{content_hash[:8]} sections:{len(sections)}"
        return self.label("perspective", "claude_md", "global",
                           {"path": path, "content_hash": content_hash,
                            "sections": sections},
                           snippet=snippet,
                           meta={"sections": sections, "hash": content_hash})

    def index_skill_md(self, skill_name: str,
                       path: str = f"{ATLAS}/CLAUDE.md") -> ColdLabel:
        """Index a skill block from CLAUDE.md or a standalone SKILL.md."""
        # Look for skill in passes/ or docs/
        for base in [f"{ATLAS}/passes", f"{ATLAS}/docs", f"{ATLAS}/SKILL.md"]:
            if base.endswith(".md") and os.path.exists(base):
                with open(base) as f:
                    content = f.read()
                # Find the skill section
                pattern = rf'##\s+{re.escape(skill_name)}.*?(?=\n##\s|\Z)'
                match = re.search(pattern, content, re.DOTALL | re.IGNORECASE)
                if match:
                    block = match.group(0)
                    return self.label("perspective", "skill_md", "global",
                                       {"skill": skill_name, "block_hash": _cold_code(block)},
                                       snippet=f"skill:{skill_name} len:{len(block)}",
                                       meta={"skill": skill_name, "block": block[:500]})
        return None

    # ── Re-initialization: old face, new eyes ───────────────────────
    def reconstruct_mask(self, mask: str, goal_hash: str) -> Dict:
        """
        Reconstruct a persona mask from historical perspectives + current goal.
        Returns: {system_prompt_fragments, relevant_labels, perspective_history}
        """
        # 1. Find all perspectives where this mask was used
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        rows = conn.execute("""
            SELECT perspective_id, goal_hash, view_type, cold_labels_json, ts
            FROM perspectives WHERE mask = ? ORDER BY ts DESC LIMIT 20
        """, (mask,)).fetchall()
        conn.close()

        if not rows:
            return {"found": False, "mask": mask}

        # 2. Aggregate all cold labels this mask has ever touched
        all_labels = []
        for r in rows:
            all_labels.extend(json.loads(r[3] or "[]"))
        all_labels = list(set(all_labels))  # dedup

        # 3. Grab bag from those labels (nonlinear relevance)
        related = self.grab_bag(all_labels[:5], depth=2, max_items=20) if all_labels else []

        # 4. Build prompt fragments from related items
        fragments = []
        for item in related[:10]:
            if item["slot"] in ("chat", "behavior"):
                fragments.append(f"[{item['type']}] {item['snippet']}")

        return {
            "found": True,
            "mask": mask,
            "goal_hash": goal_hash,
            "perspective_count": len(rows),
            "label_count": len(all_labels),
            "fragments": fragments,
            "related_items": related,
            "history_bb": [f"#perspective[{mask};{r[1][:8]};{r[2]}]" for r in rows[:5]]
        }

    # ── Soft-git workflow: reorg not destroy ─────────────────────────
    def checkpoint(self, stream_id: str, note: str = "") -> str:
        """
        Emit a checkpoint hash that captures the entire cold cache state
        for this stream. This is the "soft git commit" — it doesn't overwrite,
        it appends a perspective that says "at this point in time, here's what existed."
        """
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        labels = conn.execute("""
            SELECT cold_hash FROM cold_labels WHERE stream_id = ? ORDER BY ts DESC LIMIT 100
        """, (stream_id,)).fetchall()
        conn.close()
        label_hashes = [r[0] for r in labels]
        cp_data = {"stream_id": stream_id, "labels": label_hashes, "note": note, "ts": time.time()}
        cp_hash = _cold_code(cp_data)
        # Store as a perspective of type checkpoint
        self.record_perspective("system", cp_hash, "checkpoint", "archive", label_hashes)
        return cp_hash

    # ── Pre-loop: the grab_bag before RAG ────────────────────────────
    def preloop(self, stream_id: str, current_mask: str,
                recent_hashes: List[str]) -> Dict:
        """
        THE PRE-LOOP. Called before every RAG query.
        1. Label the current state
        2. Build nonlinear relevance grab-bag
        3. Score by perspective alignment
        4. Return ranked cache for the orchestrator
        """
        # Label this moment
        self.label("chat", "preloop", stream_id,
                     {"mask": current_mask, "recent": recent_hashes},
                     snippet=f"preloop:{current_mask}")

        # Grab bag from recent seeds
        bag = self.grab_bag(recent_hashes[:3], depth=2, max_items=30)

        # Score by mask alignment (items from same mask = higher score)
        for item in bag:
            if item.get("meta", {}).get("mask") == current_mask:
                item["score"] += 0.2  # alignment boost

        # Sort by score
        bag.sort(key=lambda x: x["score"], reverse=True)

        return {
            "stream_id": stream_id,
            "mask": current_mask,
            "seed_count": len(recent_hashes),
            "bag_size": len(bag),
            "top_items": bag[:10],
            "bb_summary": f"#preloop[{stream_id};{current_mask};{len(bag)}]"
        }
