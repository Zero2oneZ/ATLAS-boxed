"""install_hub/store.py — Install hash tracking + BTC height fetcher.

Tables:
  install_hashes  — one row per download request (novel hash)

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.request
import uuid

DB_PATH = os.environ.get("INSTALL_DB", "/data/Projects/ATLAS/stores/install_hub.sqlite")


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    return sqlite3.connect(DB_PATH)


def _rowdict(row):
    if not row:
        return None
    return {k: row[k] for k in row.keys()}


def init_schema():
    with _conn() as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
        CREATE TABLE IF NOT EXISTS install_hashes (
            install_id    TEXT PRIMARY KEY,
            novel_hash    TEXT NOT NULL UNIQUE,
            btc_height    INTEGER NOT NULL,
            client_ip     TEXT,
            user_agent    TEXT,
            order_nonce   INTEGER NOT NULL,
            challenge     TEXT,
            created_at    INTEGER NOT NULL,
            expires_at    INTEGER,
            claimed_at    INTEGER,
            device_hash   TEXT,
            hardware_json TEXT,
            user_id       TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_novel_hash ON install_hashes(novel_hash);
        CREATE INDEX IF NOT EXISTS idx_device_hash ON install_hashes(device_hash);
        CREATE INDEX IF NOT EXISTS idx_claimed ON install_hashes(claimed_at);
        """)
        db.commit()


# ── BTC height cache ──────────────────────────────────────────────
_btc_cache = {"height": 0, "ts": 0}


def current_btc_height() -> int:
    global _btc_cache
    now = int(time.time())
    if _btc_cache["height"] and (now - _btc_cache["ts"]) < 300:
        return _btc_cache["height"]
    try:
        with urllib.request.urlopen(
            "https://mempool.space/api/blocks/tip/height", timeout=10
        ) as resp:
            h = int(resp.read().decode().strip())
            _btc_cache = {"height": h, "ts": now}
            return h
    except Exception as e:
        print(f"[install] BTC height fetch failed: {e}")
        return _btc_cache["height"] or 850000  # fallback


# ── Order nonce (atomic counter via sqlite) ───────────────────────
def next_order_nonce() -> int:
    with _conn() as db:
        db.execute("BEGIN IMMEDIATE")
        cur = db.execute("SELECT MAX(order_nonce) FROM install_hashes").fetchone()
        max_val = cur[0] if cur and cur[0] else 0
        return max_val + 1


# ── CRUD ──────────────────────────────────────────────────────────
def create_install(novel_hash: str, btc_height: int, client_ip: str, user_agent: str, order_nonce: int) -> str:
    install_id = str(uuid.uuid4())
    ts = int(time.time())
    with _conn() as db:
        db.execute(
            """INSERT INTO install_hashes
               (install_id, novel_hash, btc_height, client_ip, user_agent, order_nonce, created_at, expires_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (install_id, novel_hash, btc_height, client_ip, user_agent, order_nonce, ts, ts + 3600),
        )
        db.commit()
    return install_id


def get_install(novel_hash: str) -> dict | None:
    with _conn() as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM install_hashes WHERE novel_hash = ?", (novel_hash,)).fetchone()
        return _rowdict(row)


def set_challenge(novel_hash: str, challenge: str):
    with _conn() as db:
        db.execute(
            "UPDATE install_hashes SET challenge = ? WHERE novel_hash = ?",
            (challenge, novel_hash),
        )
        db.commit()


def claim_install(novel_hash: str, device_hash: str, hardware_json: dict, user_id: str):
    ts = int(time.time())
    with _conn() as db:
        db.execute(
            """UPDATE install_hashes
               SET claimed_at = ?, device_hash = ?, hardware_json = ?, user_id = ?
               WHERE novel_hash = ?""",
            (ts, device_hash, json.dumps(hardware_json), user_id, novel_hash),
        )
        db.commit()
