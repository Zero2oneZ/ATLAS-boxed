"""
BitwiseX Store — burnable action-swap token ledger.

Tables:
- bitwisex_wallets: per-user balances (pro tier flag)
- bitwisex_burns: append-only burn events (boost → agentic search → instrument)
- bitwisex_txns: all transactions (mint, burn, transfer, ping-payout)
"""
import json
import sqlite3
import time
import uuid
from pathlib import Path

ATLAS = Path(__file__).resolve().parents[4]
DB_PATH = ATLAS / "stores" / "bitwisex.sqlite"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)


def _conn():
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init():
    conn = _conn()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS bitwisex_wallets (
            wallet_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL UNIQUE,
            balance REAL DEFAULT 0.0,
            burned_total REAL DEFAULT 0.0,
            pro_tier INTEGER DEFAULT 0,
            kyc_status TEXT DEFAULT 'none' CHECK(kyc_status IN ('none','pending','verified')),
            age_gate INTEGER DEFAULT 0,  -- 0 = unknown, 1 = minor, 2 = adult
            created_at REAL
        );
        CREATE TABLE IF NOT EXISTS bitwisex_txns (
            txn_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('mint','burn','transfer','ping_payout','boost')),
            amount REAL NOT NULL,
            metadata TEXT,   -- JSON
            created_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_txns_user ON bitwisex_txns(user_id);
        CREATE INDEX IF NOT EXISTS idx_txns_kind ON bitwisex_txns(kind);
        """
    )
    conn.commit()
    conn.close()


def ensure_wallet(user_id):
    conn = _conn()
    row = conn.execute("SELECT * FROM bitwisex_wallets WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        wid = f"bxw_{uuid.uuid4().hex[:8]}"
        conn.execute(
            "INSERT INTO bitwisex_wallets (wallet_id, user_id, balance, burned_total, created_at) VALUES (?,?,?,?,?)",
            (wid, user_id, 0.0, 0.0, time.time()),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM bitwisex_wallets WHERE wallet_id=?", (wid,)).fetchone()
    conn.close()
    return dict(row)


def get_wallet(user_id):
    conn = _conn()
    row = conn.execute("SELECT * FROM bitwisex_wallets WHERE user_id=?", (user_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def mint(user_id, amount, metadata=None):
    wallet = ensure_wallet(user_id)
    conn = _conn()
    new_bal = wallet["balance"] + amount
    conn.execute("UPDATE bitwisex_wallets SET balance=? WHERE user_id=?", (new_bal, user_id))
    tid = f"bxt_{uuid.uuid4().hex[:8]}"
    conn.execute(
        "INSERT INTO bitwisex_txns (txn_id, user_id, kind, amount, metadata, created_at) VALUES (?,?,?,?,?,?)",
        (tid, user_id, "mint", amount, json.dumps(metadata or {}), time.time()),
    )
    conn.commit()
    conn.close()
    return tid


def burn(user_id, amount, metadata=None):
    wallet = ensure_wallet(user_id)
    if wallet["balance"] < amount:
        return None
    conn = _conn()
    new_bal = wallet["balance"] - amount
    new_burned = wallet["burned_total"] + amount
    conn.execute("UPDATE bitwisex_wallets SET balance=?, burned_total=? WHERE user_id=?", (new_bal, new_burned, user_id))
    tid = f"bxt_{uuid.uuid4().hex[:8]}"
    conn.execute(
        "INSERT INTO bitwisex_txns (txn_id, user_id, kind, amount, metadata, created_at) VALUES (?,?,?,?,?,?)",
        (tid, user_id, "burn", amount, json.dumps(metadata or {}), time.time()),
    )
    conn.commit()
    conn.close()
    return tid


def set_pro(user_id, pro=1):
    conn = _conn()
    conn.execute("UPDATE bitwisex_wallets SET pro_tier=? WHERE user_id=?", (1 if pro else 0, user_id))
    conn.commit()
    conn.close()


def list_txns(user_id, limit=50):
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM bitwisex_txns WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["metadata"] = json.loads(d["metadata"] or "{}")
        out.append(d)
    return out


init()
