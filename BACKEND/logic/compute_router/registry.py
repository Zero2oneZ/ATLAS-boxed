"""compute_router/registry.py — capability heartbeats + worker matching.

Tables (sqlite stores/compute_router.sqlite):
  worker_capabilities — last heartbeat payload per node
  worker_jobs         — assignment history for scoring + circuit breakers
"""
from __future__ import annotations

import json, os, sqlite3, time
from typing import Optional

DB_PATH = os.environ.get(
    "COMPUTE_ROUTER_DB",
    "/data/Projects/ATLAS/stores/compute_router.sqlite",
)

def _conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    return sqlite3.connect(DB_PATH)


def _now() -> int:
    return int(time.time())


def init_db():
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS worker_capabilities (
            node_id          TEXT PRIMARY KEY,
            capability_json  TEXT    NOT NULL,
            last_heartbeat   INTEGER NOT NULL,
            trust_score      INTEGER DEFAULT 100,
            status           TEXT    DEFAULT 'active' CHECK(status IN ('active','drained','offline')),
            genesis_hash     TEXT,
            device_hash      TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_worker_status ON worker_capabilities(status);

        CREATE TABLE IF NOT EXISTS worker_jobs (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id     TEXT    NOT NULL,
            job_id      TEXT    NOT NULL,
            status      TEXT    DEFAULT 'queued' CHECK(status IN ('queued','running','done','failed')),
            vram_mb     INTEGER DEFAULT 0,
            started_at  INTEGER,
            ended_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_node ON worker_jobs(node_id);
        CREATE INDEX IF NOT EXISTS idx_jobs_status ON worker_jobs(status);
        """)
        db.commit()


class Registry:
    """Store and query worker capabilities."""

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        init_db()

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    # ── heartbeat / registration ──

    def heartbeat(self, node_id: str, caps: dict,
                  genesis_hash: Optional[str] = None,
                  device_hash: Optional[str] = None):
        """Upsert worker capabilities from a heartbeat payload."""
        with self._db() as db:
            db.execute(
                """INSERT INTO worker_capabilities (node_id, capability_json, last_heartbeat, trust_score, status, genesis_hash, device_hash)
                   VALUES (?, ?, ?, COALESCE((SELECT trust_score FROM worker_capabilities WHERE node_id = ?), 100), 'active', ?, ?)
                   ON CONFLICT(node_id) DO UPDATE SET
                       capability_json = excluded.capability_json,
                       last_heartbeat = excluded.last_heartbeat,
                       status = 'active',
                       genesis_hash = COALESCE(excluded.genesis_hash, worker_capabilities.genesis_hash),
                       device_hash = COALESCE(excluded.device_hash, worker_capabilities.device_hash)
                """,
                (node_id, json.dumps(caps), _now(), node_id, genesis_hash, device_hash),
            )
            db.commit()

    def get(self, node_id: str) -> Optional[dict]:
        with self._db() as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT * FROM worker_capabilities WHERE node_id = ?", (node_id,)
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["caps"] = json.loads(d.pop("capability_json"))
        return d

    def list_active(self) -> list[dict]:
        with self._db() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT * FROM worker_capabilities
                   WHERE status = 'active' AND last_heartbeat > ?""",
                (_now() - 120,),  # 2 min grace
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["caps"] = json.loads(d.pop("capability_json"))
            out.append(d)
        return out

    # ── trust / circuit breaker ──

    def penalize(self, node_id: str, delta: int = -10):
        with self._db() as db:
            db.execute(
                "UPDATE worker_capabilities SET trust_score = max(0, trust_score + ?) WHERE node_id = ?",
                (delta, node_id),
            )
            db.commit()

    def reward(self, node_id: str, delta: int = 1):
        with self._db() as db:
            db.execute(
                "UPDATE worker_capabilities SET trust_score = min(100, trust_score + ?) WHERE node_id = ?",
                (delta, node_id),
            )
            db.commit()

    def drain(self, node_id: str):
        with self._db() as db:
            db.execute(
                "UPDATE worker_capabilities SET status = 'drained' WHERE node_id = ?",
                (node_id,),
            )
            db.commit()

    def offline(self, node_id: str):
        with self._db() as db:
            db.execute(
                "UPDATE worker_capabilities SET status = 'offline' WHERE node_id = ?",
                (node_id,),
            )
            db.commit()

    # ── job history ──

    def record_job(self, node_id: str, job_id: str, vram_mb: int = 0):
        with self._db() as db:
            db.execute(
                "INSERT INTO worker_jobs (node_id, job_id, status, vram_mb, started_at) VALUES (?, ?, 'running', ?, ?)",
                (node_id, job_id, vram_mb, _now()),
            )
            db.commit()

    def finish_job(self, node_id: str, job_id: str, ok: bool):
        with self._db() as db:
            db.execute(
                "UPDATE worker_jobs SET status = ?, ended_at = ? WHERE node_id = ? AND job_id = ?",
                ("done" if ok else "failed", _now(), node_id, job_id),
            )
            db.commit()

    def recent_failure_rate(self, node_id: str, window: int = 10) -> float:
        """Failure rate in last N jobs (0.0–1.0)."""
        with self._db() as db:
            rows = db.execute(
                """SELECT status FROM worker_jobs
                   WHERE node_id = ? AND status IN ('done','failed')
                   ORDER BY id DESC LIMIT ?""",
                (node_id, window),
            ).fetchall()
        if not rows:
            return 0.0
        failed = sum(1 for r in rows if r[0] == "failed")
        return failed / len(rows)
