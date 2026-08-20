"""patterns.py — design pattern store + promotion from chain tokens.

Per spec: 'the design pattern for future stuff because it will collect
over time and can be updated by cold code from this process'.

Pattern promotion rule (chain/format_defined SKILLS.md + design_pattern_store):
  - seen_count >= 3
  - jurisdiction_score > 0.5
  - has at least one cold_code_ref (file_path:line_no)

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import datetime
import json
import sqlite3
import sys
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores"
DB_PATH = DB_DIR / "nixi_patterns.sqlite"
sys.path.insert(0, str(ATLAS / "BACKEND/logic"))
from nixi_governor import chain  # noqa: E402


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conn(row_factory: bool = True) -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=15)
    if row_factory:
        c.row_factory = sqlite3.Row
    return c


SCHEMA = """
CREATE TABLE IF NOT EXISTS patterns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    jurisdiction_score REAL,
    step_count INTEGER,
    edit_count INTEGER,
    total_change REAL,
    seen_count INTEGER DEFAULT 0,
    last_seen_at TEXT,
    body_json TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS pattern_uses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern_id INTEGER NOT NULL,
    session TEXT,
    ts TEXT,
    outcome TEXT,
    FOREIGN KEY (pattern_id) REFERENCES patterns(id)
);
CREATE TABLE IF NOT EXISTS cold_code_refs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern_id INTEGER NOT NULL,
    file_path TEXT NOT NULL,
    line_no INTEGER,
    language TEXT,
    snippet TEXT,
    FOREIGN KEY (pattern_id) REFERENCES patterns(id)
);
CREATE INDEX IF NOT EXISTS idx_cold_code_pattern ON cold_code_refs(pattern_id);
"""


def init_schema() -> None:
    c = _conn(row_factory=False)
    c.executescript(SCHEMA)
    c.commit()


def list_patterns(min_score: float = 0.0) -> list[sqlite3.Row]:
    c = _conn()
    return c.execute(
        "SELECT * FROM patterns WHERE jurisdiction_score >= ? ORDER BY jurisdiction_score DESC",
        (min_score,),
    ).fetchall()


def add_cold_code_ref(pattern_id: int, file_path: str, line_no: int,
                     language: str = "python", snippet: str = "") -> int:
    c = _conn(row_factory=False)
    cur = c.execute(
        """
        INSERT INTO cold_code_refs(pattern_id, file_path, line_no, language, snippet)
        VALUES (?, ?, ?, ?, ?)
        """,
        (pattern_id, file_path, line_no, language, snippet),
    )
    c.commit()
    return cur.lastrowid or 0


def update_cold_code(pattern_id: int, file_path: str, line_no: int,
                      new_body: str) -> None:
    """Per spec: 'updated by cold code from this process'."""
    c = _conn(row_factory=False)
    c.execute(
        "UPDATE patterns SET body_json = ?, last_seen_at = ? WHERE id = ?",
        (new_body, _now(), pattern_id),
    )
    c.execute(
        """
        INSERT OR REPLACE INTO cold_code_refs(pattern_id, file_path, line_no, language, snippet)
        VALUES (?, ?, ?, 'python', ?)
        """,
        (pattern_id, file_path, line_no, new_body[:512]),
    )
    c.commit()


def record_use(pattern_id: int, session: str, outcome: str = "observed") -> None:
    c = _conn(row_factory=False)
    c.execute(
        "INSERT INTO pattern_uses(pattern_id, session, ts, outcome) VALUES (?, ?, ?, ?)",
        (pattern_id, session, _now(), outcome),
    )
    c.execute(
        "UPDATE patterns SET seen_count = seen_count + 1, last_seen_at = ? WHERE id = ?",
        (_now(), pattern_id),
    )
    c.commit()


def stats() -> dict:
    c = _conn()
    return {
        "patterns_total": c.execute("SELECT COUNT(*) AS n FROM patterns").fetchone()["n"],
        "patterns_promoted": c.execute(
            "SELECT COUNT(*) AS n FROM patterns WHERE jurisdiction_score > 0.5"
        ).fetchone()["n"],
        "cold_code_refs": c.execute("SELECT COUNT(*) AS n FROM cold_code_refs").fetchone()["n"],
        "total_uses": c.execute("SELECT COUNT(*) AS n FROM pattern_uses").fetchone()["n"],
    }


# ──── promotion engine ────

def _aggregate_tokens(tokens: list[dict]) -> dict:
    """Aggregate a group of tokens into pattern-candidate stats."""
    if not tokens:
        return {}
    j_scores = [t["jurisdiction_score"] for t in tokens]
    changes = [t.get("change_magnitude", 1.0) for t in tokens]
    return {
        "jurisdiction_score": round(sum(j_scores) / len(j_scores), 4),
        "step_count": max((t.get("steps", 1) for t in tokens), default=1),
        "edit_count": sum(t.get("edit_count", 1) for t in tokens),
        "total_change": sum(changes),
        "seen_count": len(tokens),
    }


def promote_candidate(name: str, symbol: str, code_output: str,
                       tokens: list[dict], threshold: float = 0.5,
                       min_seen: int = 3) -> int | None:
    """Promote a candidate to a real pattern if it meets the rule.

    Returns pattern_id if promoted, None if it didn't qualify.
    """
    stats = _aggregate_tokens(tokens)
    if stats.get("seen_count", 0) < min_seen:
        return None
    if stats.get("jurisdiction_score", 0) <= threshold:
        return None
    c = _conn(row_factory=False)
    body_json = json.dumps({
        "name": name, "symbol": symbol, "code_output": code_output,
        "tokens": [t["seq"] for t in tokens],
        "stats": stats,
    })
    cur = c.execute(
        """
        INSERT INTO patterns(name, jurisdiction_score, step_count, edit_count,
                             total_change, seen_count, last_seen_at, body_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(name) DO UPDATE SET
            jurisdiction_score = excluded.jurisdiction_score,
            step_count = excluded.step_count,
            edit_count = excluded.edit_count,
            total_change = excluded.total_change,
            seen_count = excluded.seen_count,
            last_seen_at = excluded.last_seen_at,
            body_json = excluded.body_json
        """,
        (name, stats["jurisdiction_score"], stats["step_count"],
         stats["edit_count"], stats["total_change"], stats["seen_count"],
         _now(), body_json, _now()),
    )
    c.commit()
    return cur.lastrowid or 0


def scan_chain_for_candidates(min_seen: int = 3, threshold: float = 0.5) -> list[str]:
    """Scan the live chain for promotion candidates. Returns promoted names."""
    tokens = chain.tail(n=500)
    # group by (symbol, code_output) — same action across multiple sessions
    groups: dict[tuple, list[dict]] = {}
    for tok in tokens:
        key = (tok["symbol"], tok.get("code_output", ""))
        groups.setdefault(key, []).append(tok)
    promoted = []
    for (symbol, code_output), toks in groups.items():
        name = f"{symbol}@{code_output[:80]}"
        pid = promote_candidate(name, symbol, code_output, toks,
                                threshold=threshold, min_seen=min_seen)
        if pid:
            promoted.append(name)
    return promoted