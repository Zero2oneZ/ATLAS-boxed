"""onboard_store.py — Customer onboarding profiles + sessions.

Tables:
  lennox_onboard_sessions   multi-step wizard state
  lennox_clients            canonical client profiles (created after submit)
  lennox_onboard_uploads    files uploaded during onboarding
"""
from __future__ import annotations

import datetime
import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores"
DB_PATH = DB_DIR / "lennox.sqlite"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conn(row_factory: bool = True) -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=15)
    if row_factory:
        c.row_factory = sqlite3.Row
    return c


def init_onboard_schema():
    """Idempotent. Called by intake_store.init_schema() already, but safe to re-run."""
    c = _conn(row_factory=False)
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS lennox_onboard_sessions (
            session_id TEXT PRIMARY KEY,
            email TEXT NOT NULL,
            status TEXT DEFAULT 'draft',
            step INTEGER DEFAULT 1,
            data_json TEXT,
            created_at TEXT,
            updated_at TEXT,
            submitted_at TEXT,
            client_id TEXT,
            intake_job_id TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_lennox_onboard_email ON lennox_onboard_sessions(email);
        CREATE INDEX IF NOT EXISTS idx_lennox_onboard_status ON lennox_onboard_sessions(status);

        CREATE TABLE IF NOT EXISTS lennox_clients (
            client_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            phone TEXT,
            dob TEXT,
            address TEXT,
            city TEXT,
            state TEXT,
            zip TEXT,
            notes TEXT,
            source TEXT DEFAULT 'onboard',
            created_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_lennox_clients_email ON lennox_clients(email);

        CREATE TABLE IF NOT EXISTS lennox_onboard_uploads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            file_name TEXT,
            file_path TEXT,
            file_type TEXT,
            extracted_json TEXT,
            created_at TEXT,
            FOREIGN KEY (session_id) REFERENCES lennox_onboard_sessions(session_id) ON DELETE CASCADE
        );
        """
    )
    c.commit()
    c.close()


def row_to_dict(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in row.keys()}


# ── sessions ───────────────────────────────────────────────────────────

def create_session(email: str) -> dict:
    init_onboard_schema()
    sid = "ONB-" + uuid.uuid4().hex[:16].upper()
    c = _conn(row_factory=False)
    now = _now()
    c.execute(
        "INSERT INTO lennox_onboard_sessions (session_id, email, status, step, data_json, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
        (sid, email, "draft", 1, "{}", now, now),
    )
    c.commit()
    c.close()
    return {"ok": True, "session_id": sid}


def get_session(session_id: str) -> dict | None:
    init_onboard_schema()
    c = _conn()
    row = c.execute("SELECT * FROM lennox_onboard_sessions WHERE session_id=?", (session_id,)).fetchone()
    if not row:
        c.close()
        return None
    d = row_to_dict(row)
    try:
        d["data"] = json.loads(d.pop("data_json", "{}") or "{}")
    except Exception:
        d["data"] = {}
    uploads = c.execute("SELECT * FROM lennox_onboard_uploads WHERE session_id=?", (session_id,)).fetchall()
    d["uploads"] = [row_to_dict(u) for u in uploads]
    c.close()
    return d


def update_session(session_id: str, data: dict) -> dict:
    init_onboard_schema()
    c = _conn(row_factory=False)
    now = _now()

    # Merge data_json
    existing = c.execute("SELECT data_json FROM lennox_onboard_sessions WHERE session_id=?", (session_id,)).fetchone()
    merged = {}
    if existing and existing[0]:
        try:
            merged = json.loads(existing[0])
        except Exception:
            pass
    if "data" in data and isinstance(data["data"], dict):
        merged.update(data.pop("data"))
        data["data_json"] = json.dumps(merged)

    allowed = {"status", "step", "data_json", "submitted_at", "client_id", "intake_job_id"}
    updates = {k: v for k, v in data.items() if k in allowed}
    if not updates:
        c.close()
        return {"ok": False, "error": "no updatable fields"}
    updates["updated_at"] = now
    cols = ", ".join(f"{k}=?" for k in updates.keys())
    vals = list(updates.values()) + [session_id]
    c.execute(f"UPDATE lennox_onboard_sessions SET {cols} WHERE session_id=?", vals)
    c.commit()
    changed = c.total_changes
    c.close()
    return {"ok": True, "updated": changed}


def submit_session(session_id: str) -> dict:
    """Finalize onboarding: create client profile + intake job."""
    init_onboard_schema()
    sess = get_session(session_id)
    if not sess:
        return {"ok": False, "error": "session not found"}
    if sess.get("status") == "submitted":
        return {"ok": False, "error": "already submitted", "intake_job_id": sess.get("intake_job_id")}

    d = sess.get("data", {})
    client_id = "CLI-" + uuid.uuid4().hex[:12].upper()

    # Create client
    c = _conn(row_factory=False)
    now = _now()
    c.execute(
        """
        INSERT INTO lennox_clients (client_id, name, email, phone, dob, address, city, state, zip, notes, source, created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            client_id,
            d.get("name"),
            d.get("email"),
            d.get("phone"),
            d.get("dob"),
            d.get("address"),
            d.get("city"),
            d.get("state"),
            d.get("zip"),
            d.get("notes"),
            "onboard",
            now,
        ),
    )
    c.commit()
    c.close()

    # Create intake job
    import intake_store
    intake = intake_store.create_intake({
        "source": "onboard",
        "kind": d.get("kind", "quote_request"),
        "lob": d.get("lob", "pl"),
        "client_name": d.get("name"),
        "client_email": d.get("email"),
        "client_phone": d.get("phone"),
        "risk_address": d.get("address"),
        "risk_city": d.get("city"),
        "risk_state": d.get("state"),
        "risk_zip": d.get("zip"),
        "vehicle": d.get("vehicle"),
        "vin": d.get("vin"),
        "driver_age": d.get("driver_age"),
        "driver_record": d.get("driver_record"),
        "coverage_limits": d.get("coverage_limits"),
        "deductible": d.get("deductible"),
        "extracted": d.get("extracted_fields", {}),
    })
    intake_job_id = intake.get("job_id")

    # Update session
    update_session(session_id, {
        "status": "submitted",
        "step": 7,
        "submitted_at": now,
        "client_id": client_id,
        "intake_job_id": intake_job_id,
    })

    return {
        "ok": True,
        "session_id": session_id,
        "client_id": client_id,
        "intake_job_id": intake_job_id,
    }


# ── uploads ────────────────────────────────────────────────────────────

def add_upload(session_id: str, file_name: str, file_path: str, file_type: str) -> dict:
    init_onboard_schema()
    c = _conn(row_factory=False)
    now = _now()
    c.execute(
        "INSERT INTO lennox_onboard_uploads (session_id, file_name, file_path, file_type, created_at) VALUES (?,?,?,?,?)",
        (session_id, file_name, file_path, file_type, now),
    )
    c.commit()
    rowid = c.lastrowid
    c.close()
    return {"ok": True, "upload_id": rowid}


def update_upload_extracted(upload_id: int, extracted: dict) -> dict:
    init_onboard_schema()
    c = _conn(row_factory=False)
    c.execute(
        "UPDATE lennox_onboard_uploads SET extracted_json=? WHERE id=?",
        (json.dumps(extracted), upload_id),
    )
    c.commit()
    c.close()
    return {"ok": True}
