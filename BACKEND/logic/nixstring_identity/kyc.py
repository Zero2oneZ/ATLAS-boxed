"""kyc.py — KYC / identity verification for nixstring.

Reuses the TrollzDotFun KYC model conceptually:
  - Stripe Identity for document/selfie verification.
  - Soulbound KYC badge (trollz::kyc_badge.move) for on-chain age/identity gating.

ATLAS local state:
  - kyc_status table per user_id: none | pending | verified | failed
  - kyc_sessions table: Stripe Identity verification session tracking.

Endpoints exposed via nixstring_identity_server:
  GET  /api/me/kyc               → current status
  POST /api/me/kyc/start         → create Stripe Identity verification session
  POST /api/me/kyc/webhook       → Stripe Identity webhook

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.request
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores/nixstring_identity"
DB_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DB_DIR / "settings_hub.sqlite"


def _conn():
    return sqlite3.connect(str(DB_PATH), check_same_thread=False)


def _ensure_schema():
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS kyc_status (
            user_id TEXT PRIMARY KEY,
            status TEXT DEFAULT 'none' CHECK(status IN ('none','pending','verified','failed')),
            age_tier INTEGER DEFAULT 0,  -- 0 unknown, 1 minor, 2 adult, 3 adult_21
            verified_at REAL,
            stripe_session_id TEXT,
            stripe_report_id TEXT,
            metadata_json TEXT,
            updated_at REAL,
            created_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_kyc_status ON kyc_status(status);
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


def get_status(user_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM kyc_status WHERE user_id=?", (user_id,)).fetchone()
        if not row:
            return {"user_id": user_id, "status": "none", "age_tier": 0}
        d = dict(row)
        d["metadata"] = json.loads(d.pop("metadata_json", "{}") or "{}")
        return d


def set_status(user_id: str, status: str, age_tier: int = 0, stripe_session_id: str | None = None,
               stripe_report_id: str | None = None, metadata: dict | None = None):
    _ensure_schema()
    now = time.time()
    verified_at = now if status == "verified" else None
    with _conn() as db:
        db.execute("""
            INSERT INTO kyc_status (user_id, status, age_tier, verified_at, stripe_session_id,
                                    stripe_report_id, metadata_json, updated_at, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET
                status=excluded.status,
                age_tier=excluded.age_tier,
                verified_at=COALESCE(excluded.verified_at, kyc_status.verified_at),
                stripe_session_id=excluded.stripe_session_id,
                stripe_report_id=excluded.stripe_report_id,
                metadata_json=excluded.metadata_json,
                updated_at=excluded.updated_at
        """, (user_id, status, age_tier, verified_at, stripe_session_id, stripe_report_id,
              json.dumps(metadata or {}), now, now))
        db.commit()
    return get_status(user_id)


def start_verification(user_id: str, redirect_url: str | None = None) -> dict:
    """Create a Stripe Identity VerificationSession and return the URL."""
    key = _stripe_key()
    if not key:
        # No Stripe key: stub a pending session so the UI can still be exercised.
        set_status(user_id, "pending", metadata={"mode": "stub"})
        return {"ok": True, "mode": "stub", "status": "pending",
                "note": "STRIPE_SECRET_KEY not configured; KYC is in stub mode."}

    return_url = redirect_url or "http://localhost:7805/kyc/complete"
    body = urllib.parse.urlencode([
        ("type", "document"),
        ("return_url", return_url),
        ("metadata[user_id]", user_id),
    ])
    req = urllib.request.Request(
        "https://api.stripe.com/v1/identity/verification_sessions",
        data=body.encode(),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            sess = json.loads(resp.read().decode())
        set_status(user_id, "pending", stripe_session_id=sess.get("id"),
                   metadata={"url": sess.get("url"), "status": sess.get("status")})
        return {"ok": True, "mode": "stripe", "session_id": sess.get("id"),
                "url": sess.get("url"), "status": sess.get("status")}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:500]
        return {"ok": False, "error": f"stripe {e.code}", "detail": detail}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def handle_webhook(payload: dict) -> dict:
    """Process Stripe Identity verification.session.verified / requires_input events."""
    obj = payload.get("data", {}).get("object", {})
    if payload.get("type", "").startswith("identity.verification_session."):
        sid = obj.get("id")
        user_id = (obj.get("metadata") or {}).get("user_id")
        status = obj.get("status")
        if not user_id:
            return {"ok": False, "error": "missing user_id in metadata"}
        if status == "verified":
            age_tier = 2  # adult
            # Stripe Identity does not expose age directly in basic mode; derive from document options if available.
            doc_opts = (obj.get("options", {}).get("document", {}) or {})
            if doc_opts.get("require_matching_selfie"):
                age_tier = 2
            set_status(user_id, "verified", age_tier=age_tier,
                       stripe_report_id=obj.get("last_verification_report"),
                       stripe_session_id=sid,
                       metadata={"status": status, "session_id": sid})
            return {"ok": True, "user_id": user_id, "status": "verified"}
        elif status in ("requires_input", "canceled"):
            set_status(user_id, "failed", stripe_session_id=sid,
                       metadata={"status": status})
            return {"ok": True, "user_id": user_id, "status": "failed"}
    return {"ok": False, "error": "unhandled event type"}
