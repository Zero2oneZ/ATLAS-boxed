"""store.py — nixi governor SQLite persistence.

Tables:
  webapps          every launched webapp (kind=launch claim)
  provides         (webapp_name, capability) — what the webapp offers
  requires         (webapp_name, capability) — what the webapp needs
  connections      (src, dst, capability) — pair where A.requires ∩ B.provides ≠ ∅
  reconciliations  local mirror of DCC conflicts + their outcomes
  prompts          wuriabe prompt storage with version history
  tick_log         last 1000 ticks for observability

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import datetime
import json
import sqlite3
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores"
DB_PATH = DB_DIR / "nixi.sqlite"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conn(row_factory: bool = True) -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=15)
    if row_factory:
        c.row_factory = sqlite3.Row
    return c


SCHEMA = """
CREATE TABLE IF NOT EXISTS webapps (
    name TEXT PRIMARY KEY,
    pid INTEGER,
    port INTEGER,
    url TEXT,
    entry_point TEXT,
    goal TEXT,
    owner_email TEXT,
    version TEXT,
    launched_at TEXT,
    last_seen_at TEXT,
    status TEXT DEFAULT 'live',
    extra_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_webapp_status ON webapps(status);

CREATE TABLE IF NOT EXISTS provides (
    webapp_name TEXT NOT NULL,
    capability TEXT NOT NULL,
    PRIMARY KEY(webapp_name, capability)
);
CREATE INDEX IF NOT EXISTS idx_provides_cap ON provides(capability);

CREATE TABLE IF NOT EXISTS requires (
    webapp_name TEXT NOT NULL,
    capability TEXT NOT NULL,
    PRIMARY KEY(webapp_name, capability)
);
CREATE INDEX IF NOT EXISTS idx_requires_cap ON requires(capability);

CREATE TABLE IF NOT EXISTS connections (
    src TEXT NOT NULL,
    dst TEXT NOT NULL,
    capability TEXT NOT NULL,
    weight INTEGER DEFAULT 1,
    last_seen_at TEXT,
    PRIMARY KEY(src, dst, capability)
);

CREATE TABLE IF NOT EXISTS reconciliations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conflict_scope TEXT NOT NULL,
    webapp_src TEXT,
    webapp_dst TEXT,
    started_at TEXT,
    ended_at TEXT,
    outcome TEXT,
    steps_json TEXT,
    dcc_conflict_id INTEGER
);

CREATE TABLE IF NOT EXISTS prompts (
    name TEXT NOT NULL,
    version INTEGER NOT NULL,
    body TEXT NOT NULL,
    author TEXT,
    created_at TEXT,
    active INTEGER DEFAULT 0,
    PRIMARY KEY(name, version)
);
CREATE INDEX IF NOT EXISTS idx_prompt_active ON prompts(name, active);

CREATE TABLE IF NOT EXISTS tick_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT,
    ended_at TEXT,
    new_launches INTEGER DEFAULT 0,
    new_conflicts INTEGER DEFAULT 0,
    reconciliations_run INTEGER DEFAULT 0,
    webapps_live INTEGER DEFAULT 0,
    connections_count INTEGER DEFAULT 0
);
"""


def init_schema() -> None:
    c = _conn(row_factory=False)
    c.executescript(SCHEMA)
    c.commit()


# ──── webapps ────

def upsert_webapp(body: dict) -> str:
    """Upsert from a launch claim body. Returns the webapp name."""
    name = body.get("name") or body.get("scope", "").split("/", 2)[-2] if body.get("scope", "").startswith("launch/") else body.get("name", "")
    if not name:
        # fallback: try to extract from body
        name = body.get("webapp_name") or "unknown"
    c = _conn(row_factory=False)
    c.execute(
        """
        INSERT INTO webapps
            (name, pid, port, url, entry_point, goal, owner_email, version,
             launched_at, last_seen_at, status, extra_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'live', ?)
        ON CONFLICT(name) DO UPDATE SET
            pid = COALESCE(excluded.pid, webapps.pid),
            port = excluded.port,
            url = excluded.url,
            entry_point = excluded.entry_point,
            goal = COALESCE(excluded.goal, webapps.goal),
            owner_email = COALESCE(excluded.owner_email, webapps.owner_email),
            version = COALESCE(excluded.version, webapps.version),
            last_seen_at = excluded.last_seen_at,
            status = 'live',
            extra_json = excluded.extra_json
        """,
        (
            name,
            body.get("pid"),
            body.get("port"),
            body.get("url"),
            body.get("entry_point"),
            body.get("goal"),
            body.get("owner_email"),
            body.get("version"),
            body.get("when_iso") or _now(),
            _now(),
            json.dumps({k: v for k, v in body.items() if k not in
                        ("pid", "port", "url", "entry_point", "goal", "owner_email", "version")}),
        ),
    )
    c.commit()
    # replace provides/requires
    c.execute("DELETE FROM provides WHERE webapp_name=?", (name,))
    c.execute("DELETE FROM requires WHERE webapp_name=?", (name,))
    for cap in (body.get("provides") or []):
        c.execute("INSERT OR IGNORE INTO provides(webapp_name, capability) VALUES (?, ?)", (name, cap))
    for cap in (body.get("requires") or []):
        c.execute("INSERT OR IGNORE INTO requires(webapp_name, capability) VALUES (?, ?)", (name, cap))
    c.commit()
    return name


def mark_dead(name: str) -> None:
    c = _conn(row_factory=False)
    c.execute("UPDATE webapps SET status='dead' WHERE name=?", (name,))
    c.commit()


def list_webapps(status: str | None = None) -> list[sqlite3.Row]:
    c = _conn()
    if status is None:
        return c.execute("SELECT * FROM webapps ORDER BY name").fetchall()
    return c.execute("SELECT * FROM webapps WHERE status=? ORDER BY name", (status,)).fetchall()


def get_webapp(name: str) -> sqlite3.Row | None:
    c = _conn()
    return c.execute("SELECT * FROM webapps WHERE name=?", (name,)).fetchone()


# ──── connections ────

def recompute_connections() -> int:
    """For every pair (A, B) where A.requires ∩ B.provides ≠ ∅, upsert a connection."""
    c = _conn(row_factory=False)
    rows = c.execute(
        """
        SELECT r.webapp_name AS src, p.webapp_name AS dst, r.capability
        FROM requires r
        JOIN provides p ON r.capability = p.capability
        WHERE r.webapp_name != p.webapp_name
        """
    ).fetchall()
    now = _now()
    n = 0
    for r in rows:
        c.execute(
            """
            INSERT INTO connections(src, dst, capability, weight, last_seen_at)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(src, dst, capability) DO UPDATE SET
                last_seen_at = excluded.last_seen_at
            """,
            (r[0], r[1], r[2], now),
        )
        n += 1
    c.commit()
    return n


def list_connections() -> list[sqlite3.Row]:
    c = _conn()
    return c.execute("SELECT * FROM connections ORDER BY src, dst").fetchall()


def list_connections_for(src: str) -> list[sqlite3.Row]:
    c = _conn()
    return c.execute(
        "SELECT * FROM connections WHERE src=? OR dst=? ORDER BY capability",
        (src, src),
    ).fetchall()


# ──── reconciliations ────

def insert_reconciliation(scope: str, webapp_src: str, webapp_dst: str,
                          outcome: str, steps: list[dict],
                          dcc_conflict_id: int | None = None) -> int:
    c = _conn(row_factory=False)
    cur = c.execute(
        """
        INSERT INTO reconciliations
            (conflict_scope, webapp_src, webapp_dst, started_at, ended_at,
             outcome, steps_json, dcc_conflict_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            scope, webapp_src, webapp_dst,
            _now(), _now(),
            outcome, json.dumps(steps), dcc_conflict_id,
        ),
    )
    c.commit()
    return cur.lastrowid or 0


def list_reconciliations(limit: int = 50) -> list[sqlite3.Row]:
    c = _conn()
    return c.execute(
        "SELECT * FROM reconciliations ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()


# ──── prompts ────

def save_prompt(name: str, body: str, author: str = "anonymous") -> int:
    """Save a new prompt version. The latest version becomes active."""
    c = _conn(row_factory=False)
    cur = c.execute(
        "SELECT COALESCE(MAX(version), 0) + 1 AS v FROM prompts WHERE name=?",
        (name,),
    )
    version = cur.fetchone()[0]
    c.execute(
        """
        INSERT INTO prompts(name, version, body, author, created_at, active)
        VALUES (?, ?, ?, ?, ?, 1)
        """,
        (name, version, body, author, _now()),
    )
    c.execute("UPDATE prompts SET active=0 WHERE name=? AND version != ?", (name, version))
    c.commit()
    return version


def get_active_prompt(name: str) -> sqlite3.Row | None:
    c = _conn()
    return c.execute(
        "SELECT * FROM prompts WHERE name=? AND active=1 ORDER BY version DESC LIMIT 1",
        (name,),
    ).fetchone()


def list_prompts(name: str | None = None) -> list[sqlite3.Row]:
    c = _conn()
    if name is None:
        return c.execute(
            "SELECT name, version, author, created_at, active FROM prompts ORDER BY name, version DESC"
        ).fetchall()
    return c.execute(
        "SELECT * FROM prompts WHERE name=? ORDER BY version DESC", (name,)
    ).fetchall()


# ──── tick_log ────

def record_tick(stats: dict) -> None:
    c = _conn(row_factory=False)
    c.execute(
        """
        INSERT INTO tick_log(started_at, ended_at, new_launches, new_conflicts,
                              reconciliations_run, webapps_live, connections_count)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (_now(), _now(),
         stats.get("new_launches", 0),
         stats.get("new_conflicts", 0),
         stats.get("reconciliations_run", 0),
         stats.get("webapps_live", 0),
         stats.get("connections_count", 0)),
    )
    c.execute(
        "DELETE FROM tick_log WHERE id NOT IN (SELECT id FROM tick_log ORDER BY id DESC LIMIT 1000)"
    )
    c.commit()


def recent_ticks(limit: int = 20) -> list[sqlite3.Row]:
    c = _conn()
    return c.execute("SELECT * FROM tick_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


# ──── stats ────

def stats() -> dict[str, Any]:
    c = _conn()
    return {
        "webapps_total": c.execute("SELECT COUNT(*) AS n FROM webapps").fetchone()["n"],
        "webapps_live": c.execute("SELECT COUNT(*) AS n FROM webapps WHERE status='live'").fetchone()["n"],
        "webapps_dead": c.execute("SELECT COUNT(*) AS n FROM webapps WHERE status='dead'").fetchone()["n"],
        "connections": c.execute("SELECT COUNT(*) AS n FROM connections").fetchone()["n"],
        "reconciliations": c.execute("SELECT COUNT(*) AS n FROM reconciliations").fetchone()["n"],
        "prompts": c.execute("SELECT COUNT(DISTINCT name) AS n FROM prompts").fetchone()["n"],
    }


def find_by_goal(goal_query: str, limit: int = 10) -> list[sqlite3.Row]:
    """Local LIKE search across goal + name for `bin/dcc query goal=X`."""
    c = _conn()
    return c.execute(
        """
        SELECT * FROM webapps
        WHERE status='live'
          AND (LOWER(goal) LIKE ? OR LOWER(name) LIKE ?)
        ORDER BY
          CASE WHEN LOWER(name) = LOWER(?) THEN 0 ELSE 1 END,
          name
        LIMIT ?
        """,
        (f"%{goal_query.lower()}%", f"%{goal_query.lower()}%", goal_query.lower(), limit),
    ).fetchall()


def find_by_capability(capability: str, limit: int = 10) -> list[sqlite3.Row]:
    c = _conn()
    return c.execute(
        """
        SELECT w.* FROM webapps w
        JOIN provides p ON p.webapp_name = w.name
        WHERE w.status='live' AND p.capability=?
        ORDER BY w.name LIMIT ?
        """,
        (capability, limit),
    ).fetchall()