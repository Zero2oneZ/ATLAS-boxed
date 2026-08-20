"""labels.py — label table + label scorer for chain tokens.

Per spec: labels live INSIDE the <|> glyph as a semantic callable address.
Labels can come from:
  - the agent (bin/chain_emit --label=foo --label-weight=0.9)
  - rule-based extractors (regex on code_output → domain, layer, hub)
  - on-chain LLM (ollama qwen3.5:0.8b labels each token on emit)

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import datetime
import json
import re
import sqlite3
import sys
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores"
DB_PATH = DB_DIR / "nixi_labels.sqlite"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conn(row_factory: bool = True) -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=15)
    if row_factory:
        c.row_factory = sqlite3.Row
    return c


SCHEMA = """
CREATE TABLE IF NOT EXISTS labels (
    name TEXT PRIMARY KEY,
    total_count INTEGER DEFAULT 0,
    mean_confidence REAL DEFAULT 0,
    last_seen_at TEXT
);
CREATE TABLE IF NOT EXISTS label_applications (
    label_name TEXT NOT NULL,
    token_seq INTEGER NOT NULL,
    weight REAL DEFAULT 0.5,
    source TEXT DEFAULT 'user',
    applied_at TEXT,
    PRIMARY KEY(label_name, token_seq)
);
CREATE INDEX IF NOT EXISTS idx_label_seq ON label_applications(token_seq);
CREATE INDEX IF NOT EXISTS idx_label_source ON label_applications(source);
"""


def init_schema() -> None:
    c = _conn(row_factory=False)
    c.executescript(SCHEMA)
    c.commit()


# ──── rule-based extractor (always-on, free, instant) ────

RULES = [
    # code_output substring → label
    (re.compile(r"/lennox/"), "insurance-domain", 0.6),
    (re.compile(r"/3xonnel/"), "social-graph", 0.6),
    (re.compile(r"/homerender3d/"), "archviz", 0.6),
    (re.compile(r"/lyv/"), "realty", 0.6),
    (re.compile(r"/nixstream/"), "social-feed", 0.7),
    (re.compile(r"/nixi_annotate/"), "annotation-lockin", 0.8),
    (re.compile(r"/athmaas/"), "athmaas-engine", 0.8),
    (re.compile(r"/pdf_forms/"), "pdf-forms", 0.7),
    (re.compile(r"/furniture/"), "cleaning-pipeline", 0.7),
    (re.compile(r"/nixi_governor/"), "governance", 0.9),
    (re.compile(r"/bin/(dcc|chain_emit|nixi_governor)"), "dcc-cli", 0.8),
    (re.compile(r"^stores/chain/"), "runtime-trace", 0.9),
    (re.compile(r"\.(py|js|html|css)$"), "source-file", 0.4),
    (re.compile(r"/test[s]?/"), "test-code", 0.5),
    (re.compile(r"CLAUDE\.md|README\.md|SKILLS\.md|NIXI\.md"), "doctrine", 0.9),
]


def rule_labels(code_output: str) -> list[tuple[str, float]]:
    """Apply rule-based extractors to code_output. Returns [(label, weight)]."""
    out: list[tuple[str, float]] = []
    for rx, label, weight in RULES:
        if rx.search(code_output):
            out.append((label, weight))
    return out


def apply_labels(token_seq: int, code_output: str,
                 agent_labels: list[tuple[str, float]] | None = None) -> list[tuple[str, float]]:
    """Apply rule-based + agent labels to a token, persist to DB.

    Returns the final list of (label, weight) applied.
    """
    labels: list[tuple[str, float]] = list(rule_labels(code_output))
    if agent_labels:
        labels.extend(agent_labels)
    if not labels:
        return []
    now = _now()
    c = _conn(row_factory=False)
    for label, weight in labels:
        # upsert label
        c.execute(
            """
            INSERT INTO labels(name, total_count, mean_confidence, last_seen_at)
            VALUES (?, 1, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                total_count = labels.total_count + 1,
                mean_confidence = (labels.mean_confidence * labels.total_count + ?) / (labels.total_count + 1),
                last_seen_at = excluded.last_seen_at
            """,
            (label, weight, now, weight),
        )
        # upsert label_application
        c.execute(
            """
            INSERT INTO label_applications(label_name, token_seq, weight, source, applied_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(label_name, token_seq) DO UPDATE SET
                weight = excluded.weight,
                source = excluded.source,
                applied_at = excluded.applied_at
            """,
            (label, token_seq, weight, "rule" if not agent_labels else "user", now),
        )
    c.commit()
    return labels


def labels_for(token_seq: int) -> list[sqlite3.Row]:
    c = _conn()
    return c.execute(
        "SELECT label_name, weight, source FROM label_applications WHERE token_seq=?",
        (token_seq,),
    ).fetchall()


def top_labels(min_count: int = 3, limit: int = 50) -> list[sqlite3.Row]:
    c = _conn()
    return c.execute(
        """
        SELECT name, total_count, mean_confidence, last_seen_at
        FROM labels WHERE total_count >= ?
        ORDER BY mean_confidence DESC, total_count DESC LIMIT ?
        """,
        (min_count, limit),
    ).fetchall()


def stats() -> dict:
    c = _conn()
    return {
        "labels_total": c.execute("SELECT COUNT(*) AS n FROM labels").fetchone()["n"],
        "applications": c.execute("SELECT COUNT(*) AS n FROM label_applications").fetchone()["n"],
        "top_labels": [dict(r) for r in top_labels()[:5]],
    }