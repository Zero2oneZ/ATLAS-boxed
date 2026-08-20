"""cascade_drive.index — SQLite index for fast drive queries.

Indexes tasks, steps, cache hits, models, scopes.
All writes are INSERT OR REPLACE (idempotent).
"""
from __future__ import annotations
import json
import sqlite3
import sys
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
INDEX_DB = ATLAS / "stores" / "cascade_drive" / "index.sqlite"

# ── lazy P1 system imports ─────────────────────────────────────────────────
_ATLAS_LOGIC = str(ATLAS / "BACKEND" / "logic")
if _ATLAS_LOGIC not in sys.path:
    sys.path.insert(0, _ATLAS_LOGIC)
try:
    from northstar import scorer as _northstar
except Exception:
    _northstar = None


def _conn() -> sqlite3.Connection:
    INDEX_DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(INDEX_DB), timeout=10)
    c.row_factory = sqlite3.Row
    c.executescript("""
        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            scope TEXT NOT NULL,
            prompt TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            plan_cid TEXT,
            plan_model TEXT,
            router_model TEXT,
            created_at TEXT,
            finished_at TEXT,
            steps_total INTEGER DEFAULT 0,
            steps_done INTEGER DEFAULT 0,
            cache_hits INTEGER DEFAULT 0,
            cache_misses INTEGER DEFAULT 0,
            dt_ms_total INTEGER DEFAULT 0,
            northstar_score REAL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_scope ON tasks(scope);
        CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
        CREATE TABLE IF NOT EXISTS steps (
            step_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            idx INTEGER NOT NULL,
            action TEXT,
            actor_model TEXT,
            output_cid TEXT,
            cache_hit INTEGER DEFAULT 0,
            dt_ms INTEGER DEFAULT 0,
            created_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_steps_task ON steps(task_id);
        CREATE TABLE IF NOT EXISTS artifacts (
            artifact_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            step_idx INTEGER,
            kind TEXT NOT NULL,
            path TEXT,
            cid TEXT,
            created_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_artifacts_task ON artifacts(task_id);
        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT PRIMARY KEY,
            pid INTEGER,
            model TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            branch TEXT,
            log_path TEXT,
            started_at TEXT,
            finished_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_status ON sessions(status);
    """)
    c.commit()
    # Migration: northstar_score column (added 2026-08-03)
    cols = [r[1] for r in c.execute("PRAGMA table_info(tasks)").fetchall()]
    if "northstar_score" not in cols:
        c.execute("ALTER TABLE tasks ADD COLUMN northstar_score REAL DEFAULT 0")
        c.commit()
    return c


def upsert_task(task_id: str, scope: str, prompt: str, status: str,
                plan_cid: str | None = None, plan_model: str | None = None,
                router_model: str | None = None, created_at: str | None = None) -> None:
    # ── P1: northstar score ───────────────────────────────────────────────
    ns_score = 0.0
    if _northstar and status in ("pending", "running"):
        try:
            ns = _northstar.score_task(task_id=task_id, title=prompt[:120], description=prompt, scope=scope)
            ns_score = ns.get("score", 0.0)
        except Exception:
            pass

    with _conn() as c:
        c.execute(
            """INSERT INTO tasks (task_id, scope, prompt, status, plan_cid, plan_model, router_model, created_at, northstar_score)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(task_id) DO UPDATE SET
                   status=excluded.status,
                   plan_cid=COALESCE(excluded.plan_cid, tasks.plan_cid),
                   plan_model=COALESCE(excluded.plan_model, tasks.plan_model),
                   router_model=COALESCE(excluded.router_model, tasks.router_model),
                   northstar_score=COALESCE(excluded.northstar_score, tasks.northstar_score)""",
            (task_id, scope, prompt, status, plan_cid, plan_model, router_model, created_at, ns_score),
        )
        c.commit()


def upsert_step(step_id: str, task_id: str, idx: int, action: str, actor_model: str,
                output_cid: str | None = None, cache_hit: bool = False, dt_ms: int = 0) -> None:
    with _conn() as c:
        c.execute(
            """INSERT INTO steps (step_id, task_id, idx, action, actor_model, output_cid, cache_hit, dt_ms, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
               ON CONFLICT(step_id) DO UPDATE SET
                   output_cid=excluded.output_cid,
                   cache_hit=excluded.cache_hit,
                   dt_ms=excluded.dt_ms""",
            (step_id, task_id, idx, action, actor_model, output_cid, int(cache_hit), dt_ms),
        )
        c.commit()


def finish_task(task_id: str, steps_total: int, steps_done: int,
                cache_hits: int, cache_misses: int, dt_ms_total: int) -> None:
    with _conn() as c:
        c.execute(
            """UPDATE tasks SET status='done', finished_at=datetime('now'),
                steps_total=?, steps_done=?, cache_hits=?, cache_misses=?, dt_ms_total=?
                WHERE task_id=?""",
            (steps_total, steps_done, cache_hits, cache_misses, dt_ms_total, task_id),
        )
        c.commit()


def add_artifact(artifact_id: str, task_id: str, step_idx: int | None,
                 kind: str, path: str | None = None, cid: str | None = None) -> None:
    with _conn() as c:
        c.execute(
            """INSERT INTO artifacts (artifact_id, task_id, step_idx, kind, path, cid, created_at)
               VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
               ON CONFLICT(artifact_id) DO UPDATE SET path=excluded.path, cid=excluded.cid""",
            (artifact_id, task_id, step_idx, kind, path, cid),
        )
        c.commit()


def query_tasks(scope: str | None = None, status: str | None = None, limit: int = 50) -> list[dict]:
    with _conn() as c:
        sql = "SELECT * FROM tasks WHERE 1=1"
        params: list = []
        if scope:
            sql += " AND scope=?"
            params.append(scope)
        if status:
            sql += " AND status=?"
            params.append(status)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        rows = c.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def query_steps(task_id: str) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM steps WHERE task_id=? ORDER BY idx", (task_id,)
        ).fetchall()
        return [dict(r) for r in rows]


# ── sessions (Claude Code process tracking) ─────────────────────────────────
def upsert_session(session_id: str, pid: int, model: str, status: str,
                   branch: str | None = None, log_path: str | None = None,
                   started_at: str | None = None) -> None:
    with _conn() as c:
        c.execute(
            """INSERT INTO sessions (session_id, pid, model, status, branch, log_path, started_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(session_id) DO UPDATE SET
                   pid=excluded.pid,
                   model=excluded.model,
                   status=excluded.status,
                   branch=COALESCE(excluded.branch, sessions.branch),
                   log_path=COALESCE(excluded.log_path, sessions.log_path),
                   started_at=COALESCE(excluded.started_at, sessions.started_at)""",
            (session_id, pid, model, status, branch, log_path, started_at),
        )
        c.commit()


def update_session_status(session_id: str, status: str, note: str = "") -> None:
    with _conn() as c:
        c.execute(
            """UPDATE sessions SET status=?, finished_at=datetime('now')
               WHERE session_id=?""",
            (status, session_id),
        )
        c.commit()


def query_sessions(status: str | None = None, limit: int = 100) -> list[dict]:
    with _conn() as c:
        sql = "SELECT * FROM sessions WHERE 1=1"
        params: list = []
        if status:
            sql += " AND status=?"
            params.append(status)
        sql += " ORDER BY started_at DESC LIMIT ?"
        params.append(limit)
        rows = c.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
