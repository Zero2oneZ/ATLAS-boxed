"""intake_store.py — SQLite-backed intake jobs, policies, carriers, lines.

Tables:
  lennox_intakes        intake pipeline jobs
  lennox_intake_steps   per-intake step log (DAG execution trace)
  lennox_policies       bound/quoted policies
  lennox_carriers       appointed carrier panel per state
  lennox_lines          legal lines of authority (MA + NH)
  lennox_extracted_fields  key-value from doc extraction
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


def init_schema():
    """Idempotent schema creation."""
    c = _conn(row_factory=False)
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS lennox_intakes (
            job_id TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            status TEXT DEFAULT 'open',
            step TEXT DEFAULT 'doc_extract',
            kind TEXT DEFAULT 'quote_request',
            lob TEXT,
            client_name TEXT,
            client_email TEXT,
            client_phone TEXT,
            risk_address TEXT,
            risk_city TEXT,
            risk_state TEXT,
            risk_zip TEXT,
            vehicle TEXT,
            vin TEXT,
            driver_age INTEGER,
            driver_record TEXT,
            coverage_limits TEXT,
            deductible INTEGER,
            extracted_json TEXT,
            quotes_json TEXT,
            draft_email TEXT,
            approved_by TEXT,
            approved_at TEXT,
            sent_at TEXT,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_lennox_intakes_status ON lennox_intakes(status);
        CREATE INDEX IF NOT EXISTS idx_lennox_intakes_step ON lennox_intakes(step);
        CREATE INDEX IF NOT EXISTS idx_lennox_intakes_lob ON lennox_intakes(lob);
        CREATE INDEX IF NOT EXISTS idx_lennox_intakes_zip ON lennox_intakes(risk_zip);
        CREATE INDEX IF NOT EXISTS idx_lennox_intakes_created ON lennox_intakes(created_at);

        CREATE TABLE IF NOT EXISTS lennox_intake_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            step_id TEXT NOT NULL,
            step_name TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            result_json TEXT,
            error TEXT,
            started_at TEXT,
            completed_at TEXT,
            FOREIGN KEY (job_id) REFERENCES lennox_intakes(job_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_lennox_steps_job ON lennox_intake_steps(job_id);

        CREATE TABLE IF NOT EXISTS lennox_policies (
            policy_id TEXT PRIMARY KEY,
            job_id TEXT,
            carrier TEXT,
            policy_number TEXT,
            lob TEXT,
            premium_annual INTEGER,
            premium_monthly INTEGER,
            effective_date TEXT,
            expiration_date TEXT,
            status TEXT DEFAULT 'quoted',
            client_name TEXT,
            risk_address TEXT,
            created_at TEXT,
            FOREIGN KEY (job_id) REFERENCES lennox_intakes(job_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_lennox_policies_carrier ON lennox_policies(carrier);
        CREATE INDEX IF NOT EXISTS idx_lennox_policies_status ON lennox_policies(status);

        CREATE TABLE IF NOT EXISTS lennox_carriers (
            carrier_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            display_name TEXT,
            states TEXT,
            lines TEXT,
            appointed INTEGER DEFAULT 0,
            ezlynx_code TEXT,
            rating_url TEXT,
            notes TEXT,
            tier TEXT DEFAULT 'standard',
            created_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_lennox_carriers_states ON lennox_carriers(states);
        CREATE INDEX IF NOT EXISTS idx_lennox_carriers_lines ON lennox_carriers(lines);

        CREATE TABLE IF NOT EXISTS lennox_lines (
            line_code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            states TEXT,
            description TEXT,
            ezlynx_supported INTEGER DEFAULT 0,
            sort_order INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS lennox_extracted_fields (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            field_name TEXT NOT NULL,
            field_value TEXT,
            confidence REAL DEFAULT 1.0,
            source TEXT DEFAULT 'manual',
            extracted_at TEXT,
            FOREIGN KEY (job_id) REFERENCES lennox_intakes(job_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_lennox_ext_job ON lennox_extracted_fields(job_id);
        """
    )
    c.commit()
    c.close()


def row_to_dict(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in row.keys()}


# ── seed ────────────────────────────────────────────────────────────────

def seed_lines():
    """Idempotent seed of MA + NH legal lines."""
    lines = [
        # Major lines
        ("life", "Life", "major", "MA,NH", "Term, whole, universal, variable life insurance", 0, 1),
        ("ah", "Accident & Health / Sickness", "major", "MA,NH", "Disability, health, long-term care", 0, 2),
        ("vla", "Variable Life & Variable Annuity", "major", "MA,NH", "Requires FINRA CRD + Life line", 0, 3),
        ("property", "Property", "major", "MA,NH", "Homeowners, dwelling fire, commercial property, inland marine", 1, 4),
        ("casualty", "Casualty", "major", "MA,NH", "Auto, general liability, umbrella, workers comp", 1, 5),
        ("pl", "Personal Lines", "major", "MA,NH", "Bundled auto + home + umbrella for individuals", 1, 6),
        # Limited lines
        ("credit", "Credit", "limited", "MA,NH", "Credit insurance", 0, 10),
        ("travel", "Travel", "limited", "MA,NH", "Travel insurance", 0, 11),
        ("rental", "Car Rental", "limited", "MA,NH", "Rental car coverage", 0, 12),
        ("crop", "Crop", "limited", "MA", "Crop insurance", 0, 13),
        ("surety", "Surety", "limited", "MA,NH", "Surety bonds", 0, 14),
        ("portable_electronics", "Portable Electronics", "limited", "MA,NH", "Device insurance", 0, 15),
        ("self_storage", "Self Service Storage", "limited", "MA,NH", "Storage unit insurance", 0, 16),
        ("motor_club", "Motor Club", "limited", "MA,NH", "Roadside assistance / motor club", 0, 17),
    ]
    c = _conn(row_factory=False)
    for code, name, cat, states, desc, ez, sort in lines:
        c.execute(
            "INSERT OR IGNORE INTO lennox_lines (line_code, name, category, states, description, ezlynx_supported, sort_order) VALUES (?,?,?,?,?,?,?)",
            (code, name, cat, states, desc, ez, sort),
        )
    c.commit()
    c.close()


def seed_carriers():
    """Idempotent seed of EZLynx panel for MA + NH."""
    carriers = [
        ("asi_progressive", "ASI/Progressive", "ASI / Progressive", "MA,NH", "property,pl", 1, None, None, "standard"),
        ("bristol_west", "Bristol West", "Bristol West", "MA,NH", "casualty,pl", 1, None, None, "standard"),
        ("liberty_mutual", "Liberty Mutual", "Liberty Mutual Insurance", "MA,NH", "property,casualty,pl", 1, None, None, "premium"),
        ("main_street", "Main Street America", "Main Street America", "MA,NH", "property,casualty,pl", 1, None, None, "standard"),
        ("nationwide", "Nationwide", "Nationwide Insurance", "MA,NH", "property,casualty,pl", 1, None, None, "premium"),
        ("providence_mutual", "Providence Mutual", "Providence Mutual", "MA,RI", "property,casualty,pl", 1, None, None, "standard"),
        ("safeco", "Safeco", "Safeco", "MA,NH", "property,casualty,pl", 1, None, None, "standard"),
        ("safety", "Safety Insurance", "Safety Insurance", "MA", "property,casualty,pl", 1, None, None, "standard"),
        ("travelers", "Travelers", "Travelers", "MA,NH", "property,casualty", 1, None, None, "premium"),
        ("stillwater", "Stillwater P&C", "Stillwater P&C", "MA,NH", "property", 1, None, None, "standard"),
        ("openly", "Openly", "Openly", "MA,NH", "property", 1, None, None, "standard"),
        ("union_mutual", "Union Mutual", "Union Mutual", "NH,VT", "property,casualty,pl", 1, None, None, "standard"),
        ("lemonade", "Lemonade", "Lemonade", "MA,NH", "property", 1, None, None, "digital"),
        ("geico", "Geico", "Geico", "MA,NH", "casualty,pl", 0, None, None, "standard"),
        ("state_farm", "State Farm", "State Farm", "MA,NH", "property,casualty,pl", 0, None, None, "standard"),
        ("progressive", "Progressive", "Progressive", "MA,NH", "casualty,pl", 0, None, None, "standard"),
    ]
    c = _conn(row_factory=False)
    for cid, name, display, states, lines, app, ezcode, url, tier in carriers:
        c.execute(
            "INSERT OR IGNORE INTO lennox_carriers (carrier_id, name, display_name, states, lines, appointed, ezlynx_code, rating_url, tier, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (cid, name, display, states, lines, app, ezcode, url, tier, _now()),
        )
    c.commit()
    c.close()


# ── intakes ────────────────────────────────────────────────────────────

def create_intake(data: dict) -> dict:
    init_schema()
    job_id = data.get("job_id") or ("LEN-" + uuid.uuid4().hex[:12].upper())
    c = _conn(row_factory=False)
    now = _now()
    c.execute(
        """
        INSERT INTO lennox_intakes
        (job_id, source, status, step, kind, lob, client_name, client_email, client_phone,
         risk_address, risk_city, risk_state, risk_zip, vehicle, vin, driver_age, driver_record,
         coverage_limits, deductible, extracted_json, quotes_json, created_at, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            job_id, data.get("source", "web"), "open", data.get("step", "doc_extract"),
            data.get("kind", "quote_request"), data.get("lob"), data.get("client_name"),
            data.get("client_email"), data.get("client_phone"), data.get("risk_address"),
            data.get("risk_city"), data.get("risk_state"), data.get("risk_zip"),
            data.get("vehicle"), data.get("vin"), data.get("driver_age"),
            data.get("driver_record"), data.get("coverage_limits"), data.get("deductible"),
            json.dumps(data.get("extracted", {})), json.dumps(data.get("quotes", [])), now, now,
        ),
    )
    c.commit()
    c.close()
    return {"ok": True, "job_id": job_id}


def list_intakes(status: str | None = None, limit: int = 50) -> list[dict]:
    init_schema()
    c = _conn()
    q = "SELECT * FROM lennox_intakes WHERE 1=1"
    vals = []
    if status:
        q += " AND status=?"
        vals.append(status)
    q += " ORDER BY created_at DESC LIMIT ?"
    vals.append(min(limit, 200))
    rows = c.execute(q, vals).fetchall()
    out = []
    for r in rows:
        d = row_to_dict(r)
        try:
            d["extracted"] = json.loads(d.pop("extracted_json", "{}"))
        except Exception:
            d["extracted"] = {}
        try:
            d["quotes"] = json.loads(d.pop("quotes_json", "[]"))
        except Exception:
            d["quotes"] = []
        out.append(d)
    c.close()
    return out


def get_intake(job_id: str) -> dict | None:
    init_schema()
    c = _conn()
    row = c.execute("SELECT * FROM lennox_intakes WHERE job_id=?", (job_id,)).fetchone()
    if not row:
        c.close()
        return None
    d = row_to_dict(row)
    try:
        d["extracted"] = json.loads(d.pop("extracted_json", "{}"))
    except Exception:
        d["extracted"] = {}
    try:
        d["quotes"] = json.loads(d.pop("quotes_json", "[]"))
    except Exception:
        d["quotes"] = []
    # steps
    steps = c.execute("SELECT * FROM lennox_intake_steps WHERE job_id=? ORDER BY id", (job_id,)).fetchall()
    d["steps"] = [row_to_dict(s) for s in steps]
    # extracted fields
    fields = c.execute("SELECT field_name, field_value, confidence, source FROM lennox_extracted_fields WHERE job_id=?", (job_id,)).fetchall()
    d["fields"] = [row_to_dict(f) for f in fields]
    c.close()
    return d


def update_intake(job_id: str, data: dict) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    allowed = {
        "status", "step", "lob", "client_name", "client_email", "client_phone",
        "risk_address", "risk_city", "risk_state", "risk_zip", "vehicle", "vin",
        "driver_age", "driver_record", "coverage_limits", "deductible",
        "draft_email", "approved_by", "approved_at", "sent_at",
    }
    updates = {k: v for k, v in data.items() if k in allowed}
    if "extracted" in data:
        updates["extracted_json"] = json.dumps(data["extracted"])
    if "quotes" in data:
        updates["quotes_json"] = json.dumps(data["quotes"])
    if not updates:
        c.close()
        return {"ok": False, "error": "no updatable fields"}
    updates["updated_at"] = _now()
    cols = ", ".join(f"{k}=?" for k in updates.keys())
    vals = list(updates.values()) + [job_id]
    c.execute(f"UPDATE lennox_intakes SET {cols} WHERE job_id=?", vals)
    c.commit()
    changed = c.total_changes
    c.close()
    return {"ok": True, "updated": changed}


def advance_intake(job_id: str, next_step: str | None = None) -> dict:
    intake = get_intake(job_id)
    if not intake:
        return {"ok": False, "error": "not found"}
    flow = ["doc_extract", "extract", "carriers", "draft", "approve", "send", "epic_sync", "done"]
    current = intake.get("step", "doc_extract")
    if current in flow:
        idx = flow.index(current)
        if next_step:
            new_step = next_step
        elif idx + 1 < len(flow):
            new_step = flow[idx + 1]
        else:
            new_step = "done"
    else:
        new_step = next_step or current
    status = "open"
    if new_step == "done":
        status = "done"
    elif new_step == "rejected":
        status = "rejected"
    return update_intake(job_id, {"step": new_step, "status": status})


def approve_intake(job_id: str, approved_by: str) -> dict:
    return update_intake(job_id, {"status": "approved", "step": "send", "approved_by": approved_by, "approved_at": _now()})


def reject_intake(job_id: str, reason: str) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    c.execute(
        "UPDATE lennox_intakes SET status='rejected', step='rejected', updated_at=? WHERE job_id=?",
        (_now(), job_id),
    )
    c.commit()
    changed = c.total_changes
    c.close()
    return {"ok": True, "updated": changed, "reason": reason}


# ── steps ──────────────────────────────────────────────────────────────

def add_step(job_id: str, step_id: str, step_name: str, status: str = "pending", result: dict | None = None, error: str | None = None):
    init_schema()
    c = _conn(row_factory=False)
    now = _now()
    c.execute(
        "INSERT INTO lennox_intake_steps (job_id, step_id, step_name, status, result_json, error, started_at) VALUES (?,?,?,?,?,?,?)",
        (job_id, step_id, step_name, status, json.dumps(result) if result else None, error, now),
    )
    c.commit()
    rowid = c.lastrowid
    c.close()
    return {"ok": True, "step_id": rowid}


def complete_step(step_db_id: int, result: dict | None = None):
    init_schema()
    c = _conn(row_factory=False)
    c.execute(
        "UPDATE lennox_intake_steps SET status='completed', result_json=?, completed_at=? WHERE id=?",
        (json.dumps(result) if result else None, _now(), step_db_id),
    )
    c.commit()
    c.close()


def fail_step(step_db_id: int, error: str):
    init_schema()
    c = _conn(row_factory=False)
    c.execute(
        "UPDATE lennox_intake_steps SET status='failed', error=?, completed_at=? WHERE id=?",
        (error, _now(), step_db_id),
    )
    c.commit()
    c.close()


# ── lines ──────────────────────────────────────────────────────────────

def list_lines(state: str | None = None, category: str | None = None) -> list[dict]:
    init_schema()
    seed_lines()
    c = _conn()
    q = "SELECT * FROM lennox_lines WHERE 1=1"
    vals = []
    if state:
        q += " AND states LIKE ?"
        vals.append(f"%{state}%")
    if category:
        q += " AND category=?"
        vals.append(category)
    q += " ORDER BY sort_order, name"
    rows = c.execute(q, vals).fetchall()
    out = [row_to_dict(r) for r in rows]
    c.close()
    return out


def list_facets() -> dict:
    init_schema()
    seed_lines()
    seed_carriers()
    c = _conn()
    categories = [r[0] for r in c.execute("SELECT DISTINCT category FROM lennox_lines ORDER BY category")]
    states = [r[0] for r in c.execute("SELECT DISTINCT states FROM lennox_lines")]
    # flatten states
    flat_states = sorted(set(s.strip() for blob in states for s in blob.split(",") if s.strip()))
    lines = c.execute("SELECT line_code, name, category, ezlynx_supported FROM lennox_lines ORDER BY sort_order").fetchall()
    carriers = c.execute("SELECT carrier_id, name, display_name, states, lines, appointed, tier FROM lennox_carriers ORDER BY name").fetchall()
    c.close()
    return {
        "categories": categories,
        "states": flat_states,
        "lines": [{"code": r[0], "name": r[1], "category": r[2], "ezlynx": r[3]} for r in lines],
        "carriers": [{"id": r[0], "name": r[1], "display": r[2], "states": r[3], "lines": r[4], "appointed": r[5], "tier": r[6]} for r in carriers],
    }


# ── carriers ─────────────────────────────────────────────────────────────

def list_carriers(state: str | None = None, line: str | None = None) -> list[dict]:
    init_schema()
    seed_carriers()
    c = _conn()
    q = "SELECT * FROM lennox_carriers WHERE 1=1"
    vals = []
    if state:
        q += " AND states LIKE ?"
        vals.append(f"%{state}%")
    if line:
        q += " AND lines LIKE ?"
        vals.append(f"%{line}%")
    q += " ORDER BY name"
    rows = c.execute(q, vals).fetchall()
    out = [row_to_dict(r) for r in rows]
    c.close()
    return out


# ── extracted fields ───────────────────────────────────────────────────

def save_extracted_field(job_id: str, field_name: str, field_value: str, confidence: float = 1.0, source: str = "manual"):
    init_schema()
    c = _conn(row_factory=False)
    c.execute(
        "INSERT INTO lennox_extracted_fields (job_id, field_name, field_value, confidence, source, extracted_at) VALUES (?,?,?,?,?,?)",
        (job_id, field_name, field_value, confidence, source, _now()),
    )
    c.commit()
    c.close()


def get_extracted_fields(job_id: str) -> dict[str, str]:
    init_schema()
    c = _conn()
    rows = c.execute("SELECT field_name, field_value FROM lennox_extracted_fields WHERE job_id=?", (job_id,)).fetchall()
    out = {r[0]: r[1] for r in rows}
    c.close()
    return out
