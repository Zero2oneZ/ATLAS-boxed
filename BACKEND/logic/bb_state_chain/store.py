"""bb_state_chain/store.py — append-only .bb state machine.

Each state link represents one approved (or proposed) version of a subsystem.
Links chain by hash; the droplet stores the chain and encrypted bundles.
Clients verify continuity before swapping readable code.

Link rule:
    L_n = SHA256(canonical_json({
        prev_state_id,
        scope,
        piece_cids,
        proposed_by,
        timestamp,
        tree_hash,
        metadata,
    }))
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import time
from typing import Optional

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
DB_PATH = os.environ.get(
    "BB_STATE_CHAIN_DB",
    os.path.join(ATLAS, "stores", "bb_state_chain.sqlite"),
)
ZERO_HASH = "0" * 64


# ── helpers ─────────────────────────────────────────────────────────────────

def _conn(db_path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    return sqlite3.connect(db_path)


def _canonical(payload: dict) -> str:
    """Deterministic JSON — sorted keys, no spaces, no trailing newline."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _now() -> int:
    return int(time.time())


def _compute_hash(payload: dict) -> str:
    return hashlib.sha256(_canonical(payload).encode()).hexdigest()


def _git_tree_hash() -> Optional[str]:
    """Canonical git tree hash of HEAD. Returns None if not in a git repo."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD^{tree}"],
            cwd=ATLAS,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return None


# ── schema ───────────────────────────────────────────────────────────────────

def init_db(db_path: str = DB_PATH):
    with _conn(db_path) as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS state_links (
                state_id      TEXT PRIMARY KEY,
                prev_state_id TEXT NOT NULL,
                scope         TEXT NOT NULL,
                piece_cids    TEXT NOT NULL,   -- JSON array
                proposed_by   TEXT NOT NULL,
                timestamp     INTEGER NOT NULL,
                tree_hash     TEXT,
                metadata      TEXT NOT NULL,   -- JSON object
                created_at    INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_state_prev   ON state_links(prev_state_id);
            CREATE INDEX IF NOT EXISTS idx_state_scope  ON state_links(scope);
            CREATE INDEX IF NOT EXISTS idx_state_ts     ON state_links(timestamp);

            CREATE TABLE IF NOT EXISTS state_checkpoints (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                state_id      TEXT NOT NULL,
                scope         TEXT NOT NULL,
                link_index    INTEGER NOT NULL,
                created_at    INTEGER NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_ckpt_scope_index
                ON state_checkpoints(scope, link_index);

            CREATE TABLE IF NOT EXISTS scope_tips (
                scope         TEXT PRIMARY KEY,
                state_id      TEXT NOT NULL,
                timestamp     INTEGER NOT NULL
            );
            """
        )
        db.commit()


# ── StateChainStore ─────────────────────────────────────────────────────────

class StateChainStore:
    """Append-only .bb state machine with per-scope tips."""

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        init_db(db_path)

    def _db(self) -> sqlite3.Connection:
        return _conn(self.db_path)

    # ── link construction ──

    def _make_payload(
        self,
        prev_state_id: str,
        scope: str,
        piece_cids: list[str],
        proposed_by: str,
        timestamp: Optional[int] = None,
        tree_hash: Optional[str] = None,
        metadata: Optional[dict] = None,
    ) -> dict:
        return {
            "prev_state_id": prev_state_id,
            "scope": scope,
            "piece_cids": list(piece_cids),
            "proposed_by": proposed_by,
            "timestamp": timestamp or _now(),
            "tree_hash": tree_hash or _git_tree_hash(),
            "metadata": metadata or {},
        }

    # ── genesis ──

    def genesis(
        self,
        scope: str = "genesis",
        proposed_by: str = "system",
        piece_cids: Optional[list[str]] = None,
        metadata: Optional[dict] = None,
    ) -> dict:
        """Mint the first link for a scope (or the global genesis)."""
        ts = _now()
        payload = self._make_payload(
            prev_state_id=ZERO_HASH,
            scope=scope,
            piece_cids=piece_cids or [],
            proposed_by=proposed_by,
            timestamp=ts,
            tree_hash=_git_tree_hash(),
            metadata={**(metadata or {}), "status": "genesis"},
        )
        state_id = _compute_hash(payload)
        with self._db() as db:
            db.execute(
                """
                INSERT INTO state_links
                (state_id, prev_state_id, scope, piece_cids, proposed_by,
                 timestamp, tree_hash, metadata, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    state_id,
                    ZERO_HASH,
                    scope,
                    json.dumps(payload["piece_cids"]),
                    proposed_by,
                    ts,
                    payload["tree_hash"],
                    json.dumps(payload["metadata"]),
                    ts,
                ),
            )
            db.execute(
                """
                INSERT OR REPLACE INTO scope_tips (scope, state_id, timestamp)
                VALUES (?, ?, ?)
                """,
                (scope, state_id, ts),
            )
            db.commit()
        return {"state_id": state_id, "payload": payload}

    # ── append ──

    def append(
        self,
        prev_state_id: str,
        scope: str,
        piece_cids: list[str],
        proposed_by: str,
        timestamp: Optional[int] = None,
        tree_hash: Optional[str] = None,
        metadata: Optional[dict] = None,
    ) -> dict:
        """Append a new state link. Verifies prev_state_id exists."""
        if prev_state_id == ZERO_HASH:
            raise ValueError("Use genesis() for the first link.")
        with self._db() as db:
            db.row_factory = sqlite3.Row
            prev = db.execute(
                "SELECT * FROM state_links WHERE state_id = ?", (prev_state_id,)
            ).fetchone()
        if not prev:
            raise ValueError(f"prev_state_id not found: {prev_state_id}")

        ts = timestamp or _now()
        payload = self._make_payload(
            prev_state_id=prev_state_id,
            scope=scope,
            piece_cids=piece_cids,
            proposed_by=proposed_by,
            timestamp=ts,
            tree_hash=tree_hash,
            metadata=metadata,
        )
        state_id = _compute_hash(payload)

        with self._db() as db:
            db.execute(
                """
                INSERT INTO state_links
                (state_id, prev_state_id, scope, piece_cids, proposed_by,
                 timestamp, tree_hash, metadata, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    state_id,
                    prev_state_id,
                    scope,
                    json.dumps(payload["piece_cids"]),
                    proposed_by,
                    ts,
                    payload["tree_hash"],
                    json.dumps(payload["metadata"]),
                    ts,
                ),
            )
            db.execute(
                """
                INSERT OR REPLACE INTO scope_tips (scope, state_id, timestamp)
                VALUES (?, ?, ?)
                """,
                (scope, state_id, ts),
            )
            db.commit()

        return {"state_id": state_id, "payload": payload}

    # ── read ──

    def get(self, state_id: str) -> Optional[dict]:
        with self._db() as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT * FROM state_links WHERE state_id = ?", (state_id,)
            ).fetchone()
        if not row:
            return None
        return dict(row)

    def tip(self, scope: str) -> Optional[dict]:
        """Return the latest approved link for a scope."""
        with self._db() as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                """
                SELECT sl.* FROM state_links sl
                JOIN scope_tips st ON sl.state_id = st.state_id
                WHERE st.scope = ?
                """,
                (scope,),
            ).fetchone()
        return dict(row) if row else None

    def list_links(
        self,
        scope: Optional[str] = None,
        limit: int = 1000,
        offset: int = 0,
    ) -> list[dict]:
        with self._db() as db:
            db.row_factory = sqlite3.Row
            if scope:
                rows = db.execute(
                    """
                    SELECT * FROM state_links
                    WHERE scope = ?
                    ORDER BY timestamp ASC, state_id ASC
                    LIMIT ? OFFSET ?
                    """,
                    (scope, limit, offset),
                ).fetchall()
            else:
                rows = db.execute(
                    """
                    SELECT * FROM state_links
                    ORDER BY timestamp ASC, state_id ASC
                    LIMIT ? OFFSET ?
                    """,
                    (limit, offset),
                ).fetchall()
        return [dict(r) for r in rows]

    # ── verify ──

    def verify(self, state_id: str) -> dict:
        """Replay from genesis to this state_id and verify every link hash."""
        with self._db() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """
                WITH RECURSIVE chain(state_id, prev_state_id, depth) AS (
                    SELECT state_id, prev_state_id, 1 FROM state_links WHERE state_id = ?
                    UNION ALL
                    SELECT sl.state_id, sl.prev_state_id, c.depth + 1
                    FROM state_links sl
                    JOIN chain c ON sl.state_id = c.prev_state_id
                )
                SELECT sl.* FROM state_links sl
                JOIN chain c ON sl.state_id = c.state_id
                ORDER BY c.depth DESC
                """,
                (state_id,),
            ).fetchall()

        if not rows:
            return {"ok": False, "links_verified": 0, "error": "state_id not found"}

        prev_hash = ZERO_HASH
        verified = 0
        for row in rows:
            payload = {
                "prev_state_id": row["prev_state_id"],
                "scope": row["scope"],
                "piece_cids": json.loads(row["piece_cids"]),
                "proposed_by": row["proposed_by"],
                "timestamp": row["timestamp"],
                "tree_hash": row["tree_hash"],
                "metadata": json.loads(row["metadata"]),
            }
            expected = _compute_hash(payload)
            if row["state_id"] != expected:
                return {
                    "ok": False,
                    "links_verified": verified,
                    "error": f"hash mismatch at {row['state_id']}: expected {expected}",
                }
            if row["prev_state_id"] != prev_hash:
                return {
                    "ok": False,
                    "links_verified": verified,
                    "error": (
                        f"prev_hash mismatch at {row['state_id']}: "
                        f"expected {prev_hash}, got {row['prev_state_id']}"
                    ),
                }
            prev_hash = row["state_id"]
            verified += 1

        return {
            "ok": True,
            "links_verified": verified,
            "tip_hash": prev_hash,
            "error": None,
        }

    # ── checkpoint ──

    def checkpoint(self, scope: str, every: int = 100) -> list[dict]:
        """Create checkpoint rows every N links within a scope. Idempotent."""
        with self._db() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """
                SELECT state_id, created_at,
                       ROW_NUMBER() OVER (ORDER BY timestamp ASC) - 1 AS pos
                FROM state_links
                WHERE scope = ?
                ORDER BY timestamp ASC
                """,
                (scope,),
            ).fetchall()
            out = []
            for row in rows:
                if row["pos"] == 0 or row["pos"] % every != 0:
                    continue
                db.execute(
                    """
                    INSERT OR IGNORE INTO state_checkpoints
                    (state_id, scope, link_index, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (row["state_id"], scope, row["pos"], row["created_at"]),
                )
                out.append({"state_id": row["state_id"], "link_index": row["pos"]})
            db.commit()
        return out


# ── convenience singleton ────────────────────────────────────────────────────

_store: Optional[StateChainStore] = None


def get_store() -> StateChainStore:
    global _store
    if _store is None:
        _store = StateChainStore()
    return _store
