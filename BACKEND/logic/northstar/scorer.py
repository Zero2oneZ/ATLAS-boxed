"""northstar/scorer.py — Three Kings scoring for ATLAS task routing.

Adopted from zero2onez NORTHSTAR_AGENT.md (2026-08-03).
Every task/ticket gets a score based on its contribution to the north star:

  CORE      (+4) — load-bearing infrastructure, without it the platform falls
  ENABLER   (+2) — accelerates existing systems, multiplier effect
  SURFACE    (0) — visible polish, neutral value
  DRIFT      (-) — work that drifts from the north star; should be challenged

MYRRH-sealed phases: once a task is scored and reconciled, the score is sealed
and never reopened. This prevents score relitigation and keeps the loop moving.

Integration:
  - sen_cc_mm_loop calls score_task() when classifying tickets
  - DCC emits a 'northstar_score' claim with the scored task
  - ops_hub.html surfaces the aggregate score distribution

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json, os, sqlite3, time, uuid

DB_PATH = os.environ.get("NORTHSTAR_DB", "/data/Projects/ATLAS/stores/northstar.sqlite")
ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")

KINGS = {
    "CORE":     {"weight": 4, "label": "CORE",     "color": "#c9a227"},
    "ENABLER":  {"weight": 2, "label": "ENABLER",  "color": "#50fa7b"},
    "SURFACE":  {"weight": 0, "label": "SURFACE",  "color": "#8aa3b8"},
    "DRIFT":    {"weight": -1, "label": "DRIFT",   "color": "#ff6b9d"},
}


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    return sqlite3.connect(DB_PATH)


def init_schema():
    with _conn() as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
        CREATE TABLE IF NOT EXISTS northstar_tasks (
            task_id      TEXT PRIMARY KEY,
            title        TEXT NOT NULL,
            description  TEXT,
            scope        TEXT DEFAULT 'atlas',      -- atlas | tenant | hub
            tenant       TEXT,
            agent        TEXT,                       -- sen | mm | cc | human
            king         TEXT NOT NULL CHECK(king IN ('CORE','ENABLER','SURFACE','DRIFT')),
            score        INTEGER NOT NULL,
            rationale    TEXT,                       -- why this score
            sealed       INTEGER DEFAULT 0,          -- 0=open, 1=MYRRH sealed
            created_at   INTEGER,
            sealed_at    INTEGER,
            dcc_claim_id TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_ns_scope    ON northstar_tasks(scope);
        CREATE INDEX IF NOT EXISTS idx_ns_king     ON northstar_tasks(king);
        CREATE INDEX IF NOT EXISTS idx_ns_sealed   ON northstar_tasks(sealed);
        CREATE INDEX IF NOT EXISTS idx_ns_created  ON northstar_tasks(created_at);

        CREATE TABLE IF NOT EXISTS northstar_summary (
            period       TEXT PRIMARY KEY,          -- YYYY-MM-DD
            core_count   INTEGER DEFAULT 0,
            core_score   INTEGER DEFAULT 0,
            enabler_count INTEGER DEFAULT 0,
            enabler_score INTEGER DEFAULT 0,
            surface_count INTEGER DEFAULT 0,
            surface_score INTEGER DEFAULT 0,
            drift_count  INTEGER DEFAULT 0,
            drift_score  INTEGER DEFAULT 0,
            total_tasks  INTEGER DEFAULT 0,
            net_score    INTEGER DEFAULT 0,
            updated_at   INTEGER
        );
        """)
        db.commit()


def score_task(task_id: str, title: str, description: str = "", king: str = "SURFACE",
               rationale: str = "", scope: str = "atlas", tenant: str = "", agent: str = "") -> dict:
    """Score a task and optionally emit a DCC claim.

    Returns the scored record. If already sealed, raises ValueError.
    """
    init_schema()
    king = king.upper()
    if king not in KINGS:
        raise ValueError(f"Invalid king '{king}'. Must be one of {list(KINGS)}")

    score = KINGS[king]["weight"]
    now = int(time.time())

    with _conn() as db:
        # Check if already sealed
        row = db.execute("SELECT sealed FROM northstar_tasks WHERE task_id=?", (task_id,)).fetchone()
        if row and row[0]:
            raise ValueError(f"Task {task_id} is MYRRH-sealed. Score cannot be changed.")

        db.execute("""
            INSERT INTO northstar_tasks (task_id, title, description, scope, tenant, agent, king, score, rationale, sealed, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(task_id) DO UPDATE SET
                title=excluded.title, description=excluded.description, king=excluded.king,
                score=excluded.score, rationale=excluded.rationale, scope=excluded.scope,
                tenant=excluded.tenant, agent=excluded.agent, created_at=excluded.created_at
        """, (task_id, title, description, scope, tenant, agent, king, score, rationale, 0, now))
        db.commit()

    # Emit DCC claim (best-effort)
    _emit_dcc_claim(task_id, king, score, rationale)
    _rollup_summary()

    return {
        "task_id": task_id, "king": king, "score": score,
        "rationale": rationale, "sealed": False, "created_at": now,
    }


def seal_task(task_id: str) -> dict:
    """MYRRH-seal a scored task. Once sealed, the score is immutable."""
    init_schema()
    now = int(time.time())
    with _conn() as db:
        db.execute("UPDATE northstar_tasks SET sealed=1, sealed_at=? WHERE task_id=?",
                   (now, task_id))
        db.commit()
        row = db.execute("SELECT * FROM northstar_tasks WHERE task_id=?", (task_id,)).fetchone()
        if not row:
            raise ValueError(f"Task {task_id} not found")
        return dict(row)


def get_task(task_id: str) -> dict | None:
    init_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM northstar_tasks WHERE task_id=?", (task_id,)).fetchone()
        return dict(row) if row else None


def list_tasks(scope: str = None, king: str = None, sealed: bool = None, limit: int = 100, offset: int = 0) -> list[dict]:
    init_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        q = "SELECT * FROM northstar_tasks WHERE 1=1"
        args = []
        if scope:
            q += " AND scope=?"; args.append(scope)
        if king:
            q += " AND king=?"; args.append(king.upper())
        if sealed is not None:
            q += " AND sealed=?"; args.append(1 if sealed else 0)
        q += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        args.extend([limit, offset])
        rows = db.execute(q, args).fetchall()
        return [dict(r) for r in rows]


def list_tasks(day: str = None, limit: int = 100, offset: int = 0) -> list[dict]:
    """List scored tasks for a given day (YYYY-MM-DD) or today."""
    init_schema()
    if day is None:
        day = time.strftime("%Y-%m-%d", time.gmtime())
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""
            SELECT * FROM northstar_tasks
            WHERE strftime('%Y-%m-%d', datetime(created_at, 'unixepoch')) = ?
            ORDER BY created_at DESC LIMIT ? OFFSET ?
        """, (day, limit, offset)).fetchall()
        return [dict(r) for r in rows]


def summary(period: str = None) -> dict:
    """Return aggregate northstar summary. period='YYYY-MM-DD' or None for today."""
    init_schema()
    if period is None:
        period = time.strftime("%Y-%m-%d", time.gmtime())
    with _conn() as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM northstar_summary WHERE period=?", (period,)).fetchone()
        if row:
            return dict(row)
        return {"period": period, "core_count": 0, "core_score": 0,
                "enabler_count": 0, "enabler_score": 0,
                "surface_count": 0, "surface_score": 0,
                "drift_count": 0, "drift_score": 0,
                "total_tasks": 0, "net_score": 0, "updated_at": None}


def _rollup_summary():
    """Recompute today's summary from task rows."""
    period = time.strftime("%Y-%m-%d", time.gmtime())
    now = int(time.time())
    with _conn() as db:
        # Aggregate by king
        rows = db.execute("""
            SELECT king, COUNT(*) as cnt, SUM(score) as total_score
            FROM northstar_tasks
            WHERE strftime('%Y-%m-%d', datetime(created_at, 'unixepoch')) = ?
            GROUP BY king
        """, (period,)).fetchall()

        counts = {"CORE": 0, "ENABLER": 0, "SURFACE": 0, "DRIFT": 0}
        scores = {"CORE": 0, "ENABLER": 0, "SURFACE": 0, "DRIFT": 0}
        for king, cnt, total in rows:
            counts[king] = cnt
            scores[king] = total

        total_tasks = sum(counts.values())
        net_score = sum(scores.values())

        db.execute("""
            INSERT INTO northstar_summary (period, core_count, core_score, enabler_count, enabler_score,
                surface_count, surface_score, drift_count, drift_score, total_tasks, net_score, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(period) DO UPDATE SET
                core_count=excluded.core_count, core_score=excluded.core_score,
                enabler_count=excluded.enabler_count, enabler_score=excluded.enabler_score,
                surface_count=excluded.surface_count, surface_score=excluded.surface_score,
                drift_count=excluded.drift_count, drift_score=excluded.drift_score,
                total_tasks=excluded.total_tasks, net_score=excluded.net_score,
                updated_at=excluded.updated_at
        """, (period, counts["CORE"], scores["CORE"], counts["ENABLER"], scores["ENABLER"],
              counts["SURFACE"], scores["SURFACE"], counts["DRIFT"], scores["DRIFT"],
              total_tasks, net_score, now))
        db.commit()


def _emit_dcc_claim(task_id: str, king: str, score: int, rationale: str):
    """Best-effort DCC claim emission."""
    try:
        dcc = os.path.join(ATLAS, "bin", "dcc")
        if os.access(dcc, os.X_OK):
            payload = json.dumps({"task_id": task_id, "king": king, "score": score, "rationale": rationale})
            os.spawnv(os.P_NOWAIT, dcc, [dcc, "claim", "northstar_score", "atlas", payload])
    except Exception:
        pass


def score_sen_output(sen_ticket: dict) -> dict:
    """Convenience: score a sen output ticket automatically based on keywords.

    Returns the scored record. The caller can override the auto-score later.
    """
    title = sen_ticket.get("title", "")
    desc = sen_ticket.get("description", "")
    text = (title + " " + desc).lower()

    # Auto-classification rules (heuristic, can be overridden)
    if any(w in text for w in ["infra", "server", "database", "schema", "mcp", "proxy", "registry", "runtime"]):
        king = "CORE"
        rationale = "Auto-classified as CORE: infrastructure load-bearing work."
    elif any(w in text for w in ["enable", "accelerate", "integrate", "connect", "route", "bridge", "cache", "pool"]):
        king = "ENABLER"
        rationale = "Auto-classified as ENABLER: accelerates existing systems."
    elif any(w in text for w in ["drift", "cleanup", "refactor", "rewrite", "remove", "delete", "deprecate", "stale", "orphan", "shadowed"]):
        king = "DRIFT"
        rationale = "Auto-classified as DRIFT: work that may be off-northstar. Review needed."
    else:
        king = "SURFACE"
        rationale = "Auto-classified as SURFACE: visible feature or polish."

    task_id = sen_ticket.get("id", "sen-" + uuid.uuid4().hex[:8])
    return score_task(task_id=task_id, title=title, description=desc, king=king,
                      rationale=rationale, scope="atlas", agent="sen")


if __name__ == "__main__":
    # Demo
    init_schema()
    print("Kings:", list(KINGS))
    r = score_task("demo-1", "Fix proxy_matrix registry drift", king="CORE",
                   rationale="Registry is the recursive entrypoint; without it, all hubs go dark.")
    print("Scored:", r)
    r2 = score_task("demo-2", "Add new socials dashboard theme", king="SURFACE",
                    rationale="Visual polish, not load-bearing.")
    print("Scored:", r2)
    seal_task("demo-1")
    print("Sealed demo-1")
    print("Summary today:", summary())
    print("Tasks:", len(list_tasks()))
