"""model_understanding.py — which model understands which scope, decays over time.

Per spec: 'as a map of a models understood over time'.

Table: model_scopes(model_id, scope_pattern, confidence, last_seen_at,
                   observations, decay_rate)
  - every successful token-emit OR pattern-use bumps confidence
  - every failed reconciler-choice drops confidence
  - daily decay_rate applied
  - top-N rows (confidence > 0.7) get emitted as kind=model_understanding claims

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import datetime
import fnmatch
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores"
DB_PATH = DB_DIR / "nixi_models.sqlite"
DCC = ATLAS / "bin" / "dcc"
ENV = {**os.environ, "DCC_AGENT": "nixi_chain_builder"}


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conn(row_factory: bool = True) -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=15)
    if row_factory:
        c.row_factory = sqlite3.Row
    return c


SCHEMA = """
CREATE TABLE IF NOT EXISTS model_scopes (
    model_id TEXT NOT NULL,
    scope_pattern TEXT NOT NULL,
    confidence REAL DEFAULT 0.5,
    last_seen_at TEXT,
    observations INTEGER DEFAULT 0,
    decay_rate REAL DEFAULT 0.05,
    last_outcome TEXT DEFAULT 'unknown',
    PRIMARY KEY(model_id, scope_pattern)
);
CREATE INDEX IF NOT EXISTS idx_ms_model ON model_scopes(model_id);
CREATE INDEX IF NOT EXISTS idx_ms_conf ON model_scopes(confidence);
"""


def init_schema() -> None:
    c = _conn(row_factory=False)
    c.executescript(SCHEMA)
    c.commit()


def _scope_from_path(code_output: str) -> str:
    """Normalize a code_output path into a glob pattern.

    e.g. BACKEND/logic/lennox/server.py → BACKEND/logic/lennox/**
          stores/chain/program.jsonl → stores/chain/**
    """
    parts = code_output.strip("/").split("/")
    if len(parts) < 2:
        return code_output
    return "/".join(parts[:-1]) + "/**"


def observe(model_id: str, code_output: str, outcome: str = "successful",
            confidence_delta: float | None = None) -> float:
    """Record an observation. Returns the new confidence."""
    scope = _scope_from_path(code_output)
    if confidence_delta is None:
        confidence_delta = 0.05 if outcome == "successful" else -0.10
    now = _now()
    c = _conn(row_factory=False)
    c.execute(
        """
        INSERT INTO model_scopes(model_id, scope_pattern, confidence, last_seen_at,
                                 observations, last_outcome)
        VALUES (?, ?, 0.5 + ?, ?, 1, ?)
        ON CONFLICT(model_id, scope_pattern) DO UPDATE SET
            confidence = MIN(0.99, MAX(0.0, model_scopes.confidence + ?)),
            last_seen_at = excluded.last_seen_at,
            observations = model_scopes.observations + 1,
            last_outcome = excluded.last_outcome
        """,
        (model_id, scope, confidence_delta, now, outcome, confidence_delta),
    )
    c.commit()
    row = c.execute(
        "SELECT confidence FROM model_scopes WHERE model_id=? AND scope_pattern=?",
        (model_id, scope),
    ).fetchone()
    return row[0] if row else 0.5


def get(model_id: str, scope_pattern: str) -> sqlite3.Row | None:
    c = _conn()
    return c.execute(
        "SELECT * FROM model_scopes WHERE model_id=? AND scope_pattern=?",
        (model_id, scope_pattern),
    ).fetchone()


def best_model_for(scope_pattern: str, min_confidence: float = 0.5) -> sqlite3.Row | None:
    """Wildcard lookup: which model understands `scope_pattern` best?

    Uses SQL LIKE on the pattern (replace glob `**` with `%`, `*` with `_`).
    """
    like = scope_pattern.replace("**", "%").replace("*", "_").replace("?", "_")
    c = _conn()
    return c.execute(
        """
        SELECT model_id, scope_pattern, confidence, last_seen_at, observations
        FROM model_scopes
        WHERE scope_pattern LIKE ? AND confidence >= ?
        ORDER BY confidence DESC, observations DESC LIMIT 1
        """,
        (like, min_confidence),
    ).fetchone()


def best_model_for_path(code_output: str, min_confidence: float = 0.5) -> sqlite3.Row | None:
    return best_model_for(_scope_from_path(code_output), min_confidence)


def top_models(min_confidence: float = 0.7, limit: int = 50) -> list[sqlite3.Row]:
    c = _conn()
    return c.execute(
        """
        SELECT * FROM model_scopes
        WHERE confidence >= ?
        ORDER BY confidence DESC, observations DESC LIMIT ?
        """,
        (min_confidence, limit),
    ).fetchall()


def decay_old(max_age_days: int = 7) -> int:
    """Apply daily decay to all rows older than max_age_days. Returns count."""
    from datetime import timedelta, datetime
    threshold = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).isoformat()
    c = _conn(row_factory=False)
    cur = c.execute(
        """
        UPDATE model_scopes
        SET confidence = MAX(0.0, confidence - decay_rate)
        WHERE last_seen_at < ?
        """,
        (threshold,),
    )
    c.commit()
    return cur.rowcount


def stats() -> dict:
    c = _conn()
    return {
        "scopes_total": c.execute("SELECT COUNT(*) AS n FROM model_scopes").fetchone()["n"],
        "scopes_high_conf": c.execute(
            "SELECT COUNT(*) AS n FROM model_scopes WHERE confidence > 0.7"
        ).fetchone()["n"],
        "top_models": [dict(r) for r in top_models()[:5]],
    }


def emit_top_claims_to_dcc(limit: int = 20) -> int:
    """Emit the top-N model_understanding rows to DCC for live queryability."""
    n = 0
    for row in top_models(limit=limit):
        body = {
            "model_id": row["model_id"],
            "scope_pattern": row["scope_pattern"],
            "confidence": row["confidence"],
            "last_seen_at": row["last_seen_at"],
            "observations": row["observations"],
            "who": "nixi_governor",
            "what": f"model understanding — {row['model_id']}@{row['scope_pattern']}",
            "why": "nixi chain spec — model_understanding map",
            "where_loc": row["scope_pattern"],
            "when_iso": row["last_seen_at"],
        }
        scope = f"model_understanding/{row['model_id']}/{row['scope_pattern']}"
        try:
            subprocess.run(
                [str(DCC), "claim", "model_understanding", scope, json.dumps(body)],
                capture_output=True, text=True, env=ENV, timeout=15,
            )
            n += 1
        except subprocess.TimeoutExpired:
            pass
    return n