#!/usr/bin/env python3
"""bridge_base — shared substrate for all ATLAS bridges.

Extracted from 8 bridge scripts (3069 lines → ~200 lines shared).
Each bridge imports this and becomes a thin domain-specific wrapper.

Owner: Tom Lee (Zero2oneZ) · IP Confidential
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Optional

ATLAS = Path("/data/Projects/ATLAS")

# ── shared helpers ────────────────────────────────────────────────────

def blake3_hash(data: bytes) -> str:
    """Content-addressed hash. Falls back to blake2b if pyblake3 missing."""
    try:
        from blake3 import blake3
        return blake3(data).hexdigest()
    except ImportError:
        import hashlib
        return hashlib.blake2b(data).hexdigest()


def cid(*parts: str | bytes) -> str:
    """Deterministic content ID from ordered parts."""
    payload = "|".join(
        p.decode() if isinstance(p, bytes) else str(p)
        for p in parts
    ).encode()
    return blake3_hash(payload)


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def now_ms() -> int:
    return int(time.time() * 1000)


def send_json(data: dict) -> dict:
    """Return a JSON-ready dict for atlas-server wrapping."""
    return {"status": "ok", "data": data}


def send_error(msg: str, code: int = 400) -> dict:
    return {"status": "error", "message": msg, "code": code}


# ── shared DB scaffold ──────────────────────────────────────────────────

class BridgeDB:
    """Thin SQLite manager: auto-_ensure_db, WAL mode, content-addressed keys."""

    def __init__(self, db_path: str | Path, schema_sql: str):
        self.db_path = Path(db_path)
        self.schema_sql = schema_sql
        self._ensure()

    def _ensure(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(self.schema_sql)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def insert(self, table: str, row: dict) -> str:
        """Insert a row, return its blake3 cid."""
        row_cid = cid(json.dumps(row, sort_keys=True, default=str))
        cols = ", ".join(row.keys())
        vals = ", ".join(f":{k}" for k in row.keys())
        with self.connect() as conn:
            conn.execute(f"INSERT OR IGNORE INTO {table} ({cols}) VALUES ({vals})", row)
            conn.commit()
        return row_cid

    def fetch(self, table: str, where: str = "", params: tuple = ()) -> list[dict]:
        with self.connect() as conn:
            cursor = conn.execute(f"SELECT * FROM {table} {where}", params)
            return [dict(r) for r in cursor.fetchall()]

    def fetch_one(self, table: str, where: str = "", params: tuple = ()) -> Optional[dict]:
        rows = self.fetch(table, where, params)
        return rows[0] if rows else None


# ── shared logging ────────────────────────────────────────────────────

class BridgeLog:
    """Append-only JSONL event logger."""

    def __init__(self, log_path: str | Path):
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def emit(self, tag: str, payload: dict):
        entry = {"t": now_iso(), "tag": tag, **payload}
        with open(self.log_path, "a") as f:
            f.write(json.dumps(entry, default=str) + "\n")


# ── shared HTTP / subprocess guard ────────────────────────────────────

def guarded_subprocess(cmd: list[str], timeout: int = 30, cwd: Optional[str] = None) -> tuple[int, str, str]:
    import subprocess
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "TIMEOUT"
    except Exception as e:
        return -2, "", str(e)


def http_post_json(url: str, data: dict, timeout: int = 30) -> dict:
    import urllib.request
    req = urllib.request.Request(
        url,
        data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except Exception as e:
        return {"status": "error", "message": str(e)}


# ── common schema fragments ─────────────────────────────────────────────

SCHEMA_PENDING = """
CREATE TABLE IF NOT EXISTS pending (
    id TEXT PRIMARY KEY,
    cid TEXT UNIQUE,
    created_at INTEGER,
    status TEXT DEFAULT 'pending',
    payload TEXT,
    client_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_pending_status ON pending(status);
CREATE INDEX IF NOT EXISTS idx_pending_client ON pending(client_id);
"""

SCHEMA_RESULTS = """
CREATE TABLE IF NOT EXISTS results (
    id TEXT PRIMARY KEY,
    dispatch_id TEXT,
    posted_at INTEGER,
    status TEXT,
    payload TEXT
);
CREATE INDEX IF NOT EXISTS idx_results_dispatch ON results(dispatch_id);
"""
