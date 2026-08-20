"""payouts.py — Stripe Connect onboarding + payout settlement for platform + users.

Reuses the existing `bin/server.py` connect/payout endpoints conceptually, but keeps
ATLAS identity-server state canonical:
  - connect_accounts table (mirrors bin/server.py)
  - payout_jobs table (pending / settled splits)

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
import urllib.request
import urllib.parse
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores/nixstring_identity"
DB_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DB_DIR / "settings_hub.sqlite"

PLATFORM_PARTY = os.environ.get("NIXSTRING_PLATFORM_PARTY", "party:tom")


def _conn():
    return sqlite3.connect(str(DB_PATH), check_same_thread=False)


def _ensure_schema():
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS connect_accounts (
            party_id            TEXT PRIMARY KEY,
            stripe_account_id   TEXT UNIQUE,
            account_type        TEXT NOT NULL DEFAULT 'express',
            onboarding_complete INTEGER NOT NULL DEFAULT 0,
            charges_enabled     INTEGER NOT NULL DEFAULT 0,
            payouts_enabled     INTEGER NOT NULL DEFAULT 0,
            capabilities_json   TEXT,
            onboarding_url      TEXT,
            updated_at          REAL NOT NULL,
            created_at          REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_connect_account ON connect_accounts(stripe_account_id);

        CREATE TABLE IF NOT EXISTS payout_jobs (
            job_id          TEXT PRIMARY KEY,
            order_id        TEXT,
            user_id         TEXT NOT NULL,     -- destination party
            amount_cents    INTEGER NOT NULL,
            currency        TEXT DEFAULT 'usd',
            kind            TEXT NOT NULL CHECK(kind IN ('platform_fee','reseller','promoter','refund')),
            status          TEXT DEFAULT 'pending' CHECK(status IN ('pending','settled','failed')),
            stripe_transfer_id TEXT,
            metadata_json   TEXT,
            created_at      REAL NOT NULL,
            settled_at      REAL
        );
        CREATE INDEX IF NOT EXISTS idx_payout_user ON payout_jobs(user_id, status);
        """)


def _stripe_key():
    key = os.environ.get("STRIPE_SECRET_KEY", "").strip()
    if not key:
        try:
            env_file = ATLAS / ".env"
            if env_file.exists():
                for line in env_file.read_text().splitlines():
                    if line.strip().startswith("STRIPE_SECRET_KEY="):
                        key = line.split("=", 1)[1].strip().strip('"').strip("'")
                        break
        except Exception:
            pass
    return key


def get_connect_account(party_id: str) -> dict | None:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM connect_accounts WHERE party_id=?", (party_id,)).fetchone()
        return dict(row) if row else None


def create_connect_account(party_id: str, account_type: str = "express",
                           business_type: str = "individual", redirect_origin: str | None = None) -> dict:
    """Create or reuse a Stripe Connect Express account and return onboarding URL."""
    _ensure_schema()
    key = _stripe_key()
    if not key:
        return {"ok": False, "error": "STRIPE_SECRET_KEY not configured"}

    existing = get_connect_account(party_id)
    acct_id = existing["stripe_account_id"] if existing else None

    if not acct_id:
        body = urllib.parse.urlencode([
            ("type", account_type),
            ("business_type", business_type),
            ("capabilities[card_payments][requested]", "true"),
            ("capabilities[transfers][requested]", "true"),
            ("metadata[party_id]", party_id),
        ])
        req = urllib.request.Request(
            "https://api.stripe.com/v1/accounts",
            data=body.encode(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/x-www-form-urlencoded"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            sess = json.loads(resp.read().decode())
        acct_id = sess.get("id")
        caps = sess.get("capabilities") or {}
        now = time.time()
        with _conn() as db:
            db.execute("""
                INSERT INTO connect_accounts (party_id, stripe_account_id, account_type,
                                              onboarding_complete, charges_enabled, payouts_enabled,
                                              capabilities_json, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?)
            """, (party_id, acct_id, account_type, 0, 0, 0, json.dumps(caps), now, now))
            db.commit()

    origin = (redirect_origin or "http://localhost:7805").rstrip("/")
    link_body = urllib.parse.urlencode([
        ("account", acct_id),
        ("refresh_url", f"{origin}/kyc/connect?refresh=1&party={urllib.parse.quote(party_id)}"),
        ("return_url", f"{origin}/kyc/connect?complete=1&party={urllib.parse.quote(party_id)}"),
        ("type", "account_onboarding"),
    ])
    lr = urllib.request.Request(
        "https://api.stripe.com/v1/account_links",
        data=link_body.encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(lr, timeout=15) as resp:
        link = json.loads(resp.read().decode())
    onboarding_url = link.get("url")

    with _conn() as db:
        db.execute("UPDATE connect_accounts SET onboarding_url=?, updated_at=? WHERE party_id=?",
                   (onboarding_url, time.time(), party_id))
        db.commit()

    return {"ok": True, "party_id": party_id, "stripe_account_id": acct_id,
            "onboarding_url": onboarding_url}


def refresh_connect_status(party_id: str) -> dict:
    """Poll Stripe for charges_enabled / payouts_enabled / capabilities."""
    _ensure_schema()
    key = _stripe_key()
    acct = get_connect_account(party_id)
    if not acct or not acct.get("stripe_account_id"):
        return {"ok": False, "error": "no connect account"}
    acct_id = acct["stripe_account_id"]
    req = urllib.request.Request(
        f"https://api.stripe.com/v1/accounts/{acct_id}",
        headers={"Authorization": f"Bearer {key}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
        charges = 1 if data.get("charges_enabled") else 0
        payouts = 1 if data.get("payouts_enabled") else 0
        onboarding = 1 if data.get("details_submitted") else 0
        with _conn() as db:
            db.execute("""
                UPDATE connect_accounts
                SET charges_enabled=?, payouts_enabled=?, onboarding_complete=?, capabilities_json=?, updated_at=?
                WHERE party_id=?
            """, (charges, payouts, onboarding, json.dumps(data.get("capabilities") or {}), time.time(), party_id))
            db.commit()
        return {"ok": True, "party_id": party_id, "charges_enabled": bool(charges),
                "payouts_enabled": bool(payouts), "onboarding_complete": bool(onboarding)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def queue_payout(user_id: str, amount_cents: int, kind: str = "reseller",
                 order_id: str | None = None, metadata: dict | None = None) -> dict:
    _ensure_schema()
    jid = f"payout_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    with _conn() as db:
        db.execute("""
            INSERT INTO payout_jobs (job_id, order_id, user_id, amount_cents, kind, status, metadata_json, created_at)
            VALUES (?,?,?,?,?,?,?,?)
        """, (jid, order_id, user_id, amount_cents, kind, "pending", json.dumps(metadata or {}), time.time()))
        db.commit()
    return {"ok": True, "job_id": jid}


def list_payouts(user_id: str, status: str | None = None, limit: int = 50) -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        if status:
            rows = db.execute(
                "SELECT * FROM payout_jobs WHERE user_id=? AND status=? ORDER BY created_at DESC LIMIT ?",
                (user_id, status, limit),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM payout_jobs WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["metadata"] = json.loads(d.pop("metadata_json", "{}") or "{}")
            out.append(d)
        return out


# Re-export the platform party so callers can route fees correctly
__all__ = ["PLATFORM_PARTY"]
