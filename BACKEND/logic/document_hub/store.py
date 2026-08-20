"""store.py — SQLite-backed Document Intake Hub (DIP).

Tables:
  dh_documents      raw documents dropped into the intake
  dh_contacts       extracted people / orgs / billing entities
  dh_tasks          auto-generated tasks from document context
  dh_features       AI-extracted features per document
  dh_transforms     reversible transform log (mirrors lyv/intake_pipeline.py)
  dh_forms          form templates generated from documents

Idempotent init_schema(), row_factory=True by default, UTC ISO-8601 timestamps.
Mirrors BACKEND/logic/lennox/intake_store.py and nixi_annotate/annotate_store.py
conventions so migration is mechanical if ever needed.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import datetime
import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Iterable

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores"
DB_PATH = DB_DIR / "document_hub.sqlite"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conn(row_factory: bool = True) -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=15)
    if row_factory:
        c.row_factory = sqlite3.Row
    return c


SCHEMA = """
CREATE TABLE IF NOT EXISTS dh_documents (
    doc_id TEXT PRIMARY KEY,
    tenant TEXT NOT NULL DEFAULT 'main',
    source TEXT NOT NULL,
    source_detail TEXT,
    original_name TEXT NOT NULL,
    original_path TEXT,
    mime_type TEXT,
    file_size INTEGER,
    extracted_text TEXT,
    extraction_note TEXT,
    doc_kind TEXT,
    doc_class TEXT DEFAULT 'unknown',
    confidence REAL DEFAULT 0.0,
    status TEXT DEFAULT 'pending',
    feature_json TEXT,
    contact_refs TEXT,
    task_refs TEXT,
    created_at TEXT,
    processed_at TEXT,
    archived_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_dh_docs_tenant ON dh_documents(tenant);
CREATE INDEX IF NOT EXISTS idx_dh_docs_status ON dh_documents(status);
CREATE INDEX IF NOT EXISTS idx_dh_docs_class ON dh_documents(doc_class);
CREATE INDEX IF NOT EXISTS idx_dh_docs_created ON dh_documents(created_at);

CREATE TABLE IF NOT EXISTS dh_contacts (
    contact_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant TEXT NOT NULL DEFAULT 'main',
    doc_id TEXT NOT NULL REFERENCES dh_documents(doc_id),
    contact_type TEXT NOT NULL,
    name TEXT,
    email TEXT,
    phone TEXT,
    address TEXT,
    city TEXT,
    state TEXT,
    zip TEXT,
    country TEXT DEFAULT 'US',
    tin_ein TEXT,
    role TEXT DEFAULT 'customer',
    extracted_json TEXT,
    confidence REAL DEFAULT 0.0,
    created_at TEXT,
    UNIQUE(tenant, email)
);
CREATE INDEX IF NOT EXISTS idx_dh_contacts_doc ON dh_contacts(doc_id);
CREATE INDEX IF NOT EXISTS idx_dh_contacts_tenant ON dh_contacts(tenant);
CREATE INDEX IF NOT EXISTS idx_dh_contacts_email ON dh_contacts(email);

CREATE TABLE IF NOT EXISTS dh_tasks (
    task_id TEXT PRIMARY KEY,
    tenant TEXT NOT NULL DEFAULT 'main',
    doc_id TEXT NOT NULL REFERENCES dh_documents(doc_id),
    contact_id INTEGER REFERENCES dh_contacts(contact_id),
    task_kind TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    priority TEXT DEFAULT 'normal',
    assigned_bot TEXT,
    assigned_human TEXT,
    status TEXT DEFAULT 'open',
    context_json TEXT,
    adjacent_tasks TEXT,
    due_at TEXT,
    completed_at TEXT,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_dh_tasks_doc ON dh_tasks(doc_id);
CREATE INDEX IF NOT EXISTS idx_dh_tasks_status ON dh_tasks(status);
CREATE INDEX IF NOT EXISTS idx_dh_tasks_tenant ON dh_tasks(tenant);
CREATE INDEX IF NOT EXISTS idx_dh_tasks_kind ON dh_tasks(task_kind);

CREATE TABLE IF NOT EXISTS dh_features (
    feature_id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES dh_documents(doc_id),
    feature_kind TEXT NOT NULL,
    feature_key TEXT NOT NULL,
    feature_value TEXT,
    confidence REAL DEFAULT 0.0,
    extractor TEXT,
    source_span TEXT,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_dh_features_doc ON dh_features(doc_id);
CREATE INDEX IF NOT EXISTS idx_dh_features_kind ON dh_features(feature_kind);

CREATE TABLE IF NOT EXISTS dh_transforms (
    transform_id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL,
    step_name TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    output_hash TEXT NOT NULL,
    input_json TEXT,
    output_json TEXT,
    status TEXT DEFAULT 'ok',
    error TEXT,
    took_ms INTEGER,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_dh_transforms_doc ON dh_transforms(doc_id);

CREATE TABLE IF NOT EXISTS dh_forms (
    form_id TEXT PRIMARY KEY,
    tenant TEXT NOT NULL DEFAULT 'main',
    doc_id TEXT REFERENCES dh_documents(doc_id),
    form_name TEXT NOT NULL,
    form_kind TEXT DEFAULT 'custom',
    schema_json TEXT NOT NULL,
    filled_json TEXT,
    generated_doc_path TEXT,
    status TEXT DEFAULT 'draft',
    created_at TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_dh_forms_doc ON dh_forms(doc_id);
CREATE INDEX IF NOT EXISTS idx_dh_forms_tenant ON dh_forms(tenant);
"""


def init_schema() -> None:
    """Idempotent schema creation."""
    c = _conn(row_factory=False)
    c.executescript(SCHEMA)
    c.close()


# ── document CRUD ──────────────────────────────────────────────────────────

def insert_document(row: dict[str, Any]) -> dict[str, Any]:
    """Insert a document record. Returns {ok, doc_id}."""
    init_schema()
    c = _conn()
    try:
        c.execute(
            """INSERT INTO dh_documents
               (doc_id, tenant, source, source_detail, original_name, original_path,
                mime_type, file_size, extracted_text, extraction_note, doc_kind,
                doc_class, confidence, status, feature_json, contact_refs, task_refs,
                created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                row.get("doc_id") or f"doc-{uuid.uuid4().hex[:12]}",
                row.get("tenant") or "main",
                row.get("source") or "upload",
                row.get("source_detail"),
                row.get("original_name") or "untitled",
                row.get("original_path"),
                row.get("mime_type"),
                row.get("file_size"),
                row.get("extracted_text"),
                row.get("extraction_note"),
                row.get("doc_kind") or "unknown",
                row.get("doc_class") or "unknown",
                row.get("confidence") or 0.0,
                row.get("status") or "pending",
                json.dumps(row.get("feature_json") or {}) if isinstance(row.get("feature_json"), dict) else (row.get("feature_json") or "{}"),
                json.dumps(row.get("contact_refs") or []) if isinstance(row.get("contact_refs"), list) else (row.get("contact_refs") or "[]"),
                json.dumps(row.get("task_refs") or []) if isinstance(row.get("task_refs"), list) else (row.get("task_refs") or "[]"),
                _now(),
            ),
        )
        c.commit()
        return {"ok": True, "doc_id": row.get("doc_id")}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        c.close()


def get_document(doc_id: str) -> dict[str, Any] | None:
    c = _conn()
    try:
        row = c.execute("SELECT * FROM dh_documents WHERE doc_id = ?", (doc_id,)).fetchone()
        if not row:
            return None
        return dict(row)
    finally:
        c.close()


def list_documents(tenant: str = "main", status: str | None = None,
                   doc_class: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    c = _conn()
    try:
        sql = "SELECT * FROM dh_documents WHERE tenant = ?"
        params: list[Any] = [tenant]
        if status:
            sql += " AND status = ?"
            params.append(status)
        if doc_class:
            sql += " AND doc_class = ?"
            params.append(doc_class)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        rows = c.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def update_document(doc_id: str, patches: dict[str, Any]) -> dict[str, Any]:
    """Partial update. Only keys in patches are written."""
    if not patches:
        return {"ok": False, "error": "no patches"}
    allowed = {
        "extracted_text", "extraction_note", "doc_kind", "doc_class",
        "confidence", "status", "feature_json", "contact_refs", "task_refs",
        "processed_at", "archived_at",
    }
    cols = []
    vals: list[Any] = []
    for k, v in patches.items():
        if k not in allowed:
            continue
        cols.append(f"{k} = ?")
        if isinstance(v, (dict, list)):
            vals.append(json.dumps(v))
        else:
            vals.append(v)
    if not cols:
        return {"ok": False, "error": "no allowed patches"}
    vals.append(doc_id)
    c = _conn(row_factory=False)
    try:
        c.execute(f"UPDATE dh_documents SET {', '.join(cols)} WHERE doc_id = ?", vals)
        c.commit()
        return {"ok": True, "updated": c.total_changes}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        c.close()


# ── contact CRUD ─────────────────────────────────────────────────────────

def insert_contact(row: dict[str, Any]) -> dict[str, Any]:
    init_schema()
    c = _conn(row_factory=False)
    try:
        c.execute(
            """INSERT INTO dh_contacts
               (tenant, doc_id, contact_type, name, email, phone, address, city,
                state, zip, country, tin_ein, role, extracted_json, confidence, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                row.get("tenant") or "main",
                row.get("doc_id"),
                row.get("contact_type") or "person",
                row.get("name"),
                row.get("email"),
                row.get("phone"),
                row.get("address"),
                row.get("city"),
                row.get("state"),
                row.get("zip"),
                row.get("country") or "US",
                row.get("tin_ein"),
                row.get("role") or "customer",
                json.dumps(row.get("extracted_json") or {}) if isinstance(row.get("extracted_json"), dict) else (row.get("extracted_json") or "{}"),
                row.get("confidence") or 0.0,
                _now(),
            ),
        )
        c.commit()
        contact_id = c.execute("SELECT last_insert_rowid()").fetchone()[0]
        return {"ok": True, "contact_id": contact_id}
    except sqlite3.IntegrityError:
        # duplicate email per tenant — merge instead
        return _merge_contact(row)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        c.close()


def _merge_contact(row: dict[str, Any]) -> dict[str, Any]:
    """Update existing contact with new info from a newer document."""
    c = _conn()
    try:
        existing = c.execute(
            "SELECT * FROM dh_contacts WHERE tenant = ? AND email = ?",
            (row.get("tenant") or "main", row.get("email")),
        ).fetchone()
        if not existing:
            return {"ok": False, "error": "merge target not found"}
        # Simple merge: prefer non-null new values
        updates: dict[str, Any] = {}
        for col in ["name", "phone", "address", "city", "state", "zip", "tin_ein", "role"]:
            if row.get(col):
                updates[col] = row[col]
        if updates:
            sets = ", ".join(f"{k} = ?" for k in updates)
            vals = list(updates.values()) + [existing["contact_id"]]
            c.execute(f"UPDATE dh_contacts SET {sets} WHERE contact_id = ?", vals)
            c.commit()
        return {"ok": True, "contact_id": existing["contact_id"], "merged": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        c.close()


def get_contact(contact_id: int) -> dict[str, Any] | None:
    c = _conn()
    try:
        row = c.execute("SELECT * FROM dh_contacts WHERE contact_id = ?", (contact_id,)).fetchone()
        return dict(row) if row else None
    finally:
        c.close()


def list_contacts(tenant: str = "main", doc_id: str | None = None,
                  limit: int = 200) -> list[dict[str, Any]]:
    c = _conn()
    try:
        if doc_id:
            rows = c.execute(
                "SELECT * FROM dh_contacts WHERE tenant = ? AND doc_id = ? ORDER BY contact_id DESC LIMIT ?",
                (tenant, doc_id, limit),
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM dh_contacts WHERE tenant = ? ORDER BY contact_id DESC LIMIT ?",
                (tenant, limit),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


# ── task CRUD ────────────────────────────────────────────────────────────

def insert_task(row: dict[str, Any]) -> dict[str, Any]:
    init_schema()
    task_id = row.get("task_id") or f"task-{uuid.uuid4().hex[:12]}"
    c = _conn(row_factory=False)
    try:
        c.execute(
            """INSERT INTO dh_tasks
               (task_id, tenant, doc_id, contact_id, task_kind, title, description,
                priority, assigned_bot, assigned_human, status, context_json,
                adjacent_tasks, due_at, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                task_id,
                row.get("tenant") or "main",
                row.get("doc_id"),
                row.get("contact_id"),
                row.get("task_kind") or "review",
                row.get("title") or "Untitled task",
                row.get("description"),
                row.get("priority") or "normal",
                row.get("assigned_bot"),
                row.get("assigned_human"),
                row.get("status") or "open",
                json.dumps(row.get("context_json") or {}) if isinstance(row.get("context_json"), dict) else (row.get("context_json") or "{}"),
                json.dumps(row.get("adjacent_tasks") or []) if isinstance(row.get("adjacent_tasks"), list) else (row.get("adjacent_tasks") or "[]"),
                row.get("due_at"),
                _now(),
            ),
        )
        c.commit()
        return {"ok": True, "task_id": task_id}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        c.close()


def get_task(task_id: str) -> dict[str, Any] | None:
    c = _conn()
    try:
        row = c.execute("SELECT * FROM dh_tasks WHERE task_id = ?", (task_id,)).fetchone()
        return dict(row) if row else None
    finally:
        c.close()


def list_tasks(tenant: str = "main", status: str | None = None,
               doc_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    c = _conn()
    try:
        sql = "SELECT * FROM dh_tasks WHERE tenant = ?"
        params: list[Any] = [tenant]
        if status:
            sql += " AND status = ?"
            params.append(status)
        if doc_id:
            sql += " AND doc_id = ?"
            params.append(doc_id)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        rows = c.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def update_task(task_id: str, patches: dict[str, Any]) -> dict[str, Any]:
    if not patches:
        return {"ok": False, "error": "no patches"}
    allowed = {"title", "description", "priority", "assigned_bot", "assigned_human",
               "status", "context_json", "adjacent_tasks", "due_at", "completed_at"}
    cols = []
    vals: list[Any] = []
    for k, v in patches.items():
        if k not in allowed:
            continue
        cols.append(f"{k} = ?")
        if isinstance(v, (dict, list)):
            vals.append(json.dumps(v))
        else:
            vals.append(v)
    if not cols:
        return {"ok": False, "error": "no allowed patches"}
    vals.append(task_id)
    c = _conn(row_factory=False)
    try:
        c.execute(f"UPDATE dh_tasks SET {', '.join(cols)} WHERE task_id = ?", vals)
        c.commit()
        return {"ok": True, "updated": c.total_changes}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        c.close()


# ── feature CRUD ─────────────────────────────────────────────────────────

def insert_feature(doc_id: str, feature_kind: str, feature_key: str,
                   feature_value: str | None = None, confidence: float = 0.0,
                   extractor: str | None = None, source_span: str | None = None) -> dict[str, Any]:
    init_schema()
    c = _conn(row_factory=False)
    try:
        c.execute(
            """INSERT INTO dh_features
               (doc_id, feature_kind, feature_key, feature_value, confidence, extractor, source_span, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (doc_id, feature_kind, feature_key, feature_value, confidence, extractor, source_span, _now()),
        )
        c.commit()
        feature_id = c.execute("SELECT last_insert_rowid()").fetchone()[0]
        return {"ok": True, "feature_id": feature_id}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        c.close()


def list_features(doc_id: str, feature_kind: str | None = None) -> list[dict[str, Any]]:
    c = _conn()
    try:
        if feature_kind:
            rows = c.execute(
                "SELECT * FROM dh_features WHERE doc_id = ? AND feature_kind = ? ORDER BY feature_id",
                (doc_id, feature_kind),
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM dh_features WHERE doc_id = ? ORDER BY feature_kind, feature_key",
                (doc_id,),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


# ── transform CRUD ───────────────────────────────────────────────────────

def log_transform(doc_id: str, step_name: str, input_hash: str, output_hash: str,
                  input_json: dict[str, Any] | None = None,
                  output_json: dict[str, Any] | None = None,
                  status: str = "ok", error: str | None = None,
                  took_ms: int | None = None) -> dict[str, Any]:
    init_schema()
    c = _conn(row_factory=False)
    try:
        c.execute(
            """INSERT INTO dh_transforms
               (doc_id, step_name, input_hash, output_hash, input_json, output_json,
                status, error, took_ms, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (doc_id, step_name, input_hash, output_hash,
             json.dumps(input_json or {}), json.dumps(output_json or {}),
             status, error, took_ms, _now()),
        )
        c.commit()
        transform_id = c.execute("SELECT last_insert_rowid()").fetchone()[0]
        return {"ok": True, "transform_id": transform_id}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        c.close()


def list_transforms(doc_id: str) -> list[dict[str, Any]]:
    c = _conn()
    try:
        rows = c.execute(
            "SELECT * FROM dh_transforms WHERE doc_id = ? ORDER BY transform_id",
            (doc_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


# ── form CRUD ────────────────────────────────────────────────────────────

def insert_form(row: dict[str, Any]) -> dict[str, Any]:
    init_schema()
    form_id = row.get("form_id") or f"form-{uuid.uuid4().hex[:12]}"
    c = _conn(row_factory=False)
    try:
        c.execute(
            """INSERT INTO dh_forms
               (form_id, tenant, doc_id, form_name, form_kind, schema_json,
                filled_json, generated_doc_path, status, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                form_id,
                row.get("tenant") or "main",
                row.get("doc_id"),
                row.get("form_name") or "Untitled form",
                row.get("form_kind") or "custom",
                json.dumps(row.get("schema_json") or []),
                json.dumps(row.get("filled_json") or {}),
                row.get("generated_doc_path"),
                row.get("status") or "draft",
                _now(), _now(),
            ),
        )
        c.commit()
        return {"ok": True, "form_id": form_id}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        c.close()


def get_form(form_id: str) -> dict[str, Any] | None:
    c = _conn()
    try:
        row = c.execute("SELECT * FROM dh_forms WHERE form_id = ?", (form_id,)).fetchone()
        return dict(row) if row else None
    finally:
        c.close()


def list_forms(tenant: str = "main", doc_id: str | None = None) -> list[dict[str, Any]]:
    c = _conn()
    try:
        if doc_id:
            rows = c.execute(
                "SELECT * FROM dh_forms WHERE tenant = ? AND doc_id = ? ORDER BY created_at DESC",
                (tenant, doc_id),
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM dh_forms WHERE tenant = ? ORDER BY created_at DESC",
                (tenant,),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


# ── stats ────────────────────────────────────────────────────────────────

def stats(tenant: str = "main") -> dict[str, Any]:
    c = _conn()
    try:
        total_docs = c.execute(
            "SELECT COUNT(*) AS n FROM dh_documents WHERE tenant = ?", (tenant,)
        ).fetchone()["n"]
        docs_by_status = {
            r["status"]: r["n"] for r in c.execute(
                "SELECT status, COUNT(*) AS n FROM dh_documents WHERE tenant = ? GROUP BY status",
                (tenant,),
            ).fetchall()
        }
        docs_by_class = {
            r["doc_class"]: r["n"] for r in c.execute(
                "SELECT doc_class, COUNT(*) AS n FROM dh_documents WHERE tenant = ? GROUP BY doc_class",
                (tenant,),
            ).fetchall()
        }
        total_contacts = c.execute(
            "SELECT COUNT(*) AS n FROM dh_contacts WHERE tenant = ?", (tenant,)
        ).fetchone()["n"]
        total_tasks = c.execute(
            "SELECT COUNT(*) AS n FROM dh_tasks WHERE tenant = ?", (tenant,)
        ).fetchone()["n"]
        tasks_by_kind = {
            r["task_kind"]: r["n"] for r in c.execute(
                "SELECT task_kind, COUNT(*) AS n FROM dh_tasks WHERE tenant = ? GROUP BY task_kind",
                (tenant,),
            ).fetchall()
        }
        tasks_by_status = {
            r["status"]: r["n"] for r in c.execute(
                "SELECT status, COUNT(*) AS n FROM dh_tasks WHERE tenant = ? GROUP BY status",
                (tenant,),
            ).fetchall()
        }
        total_forms = c.execute(
            "SELECT COUNT(*) AS n FROM dh_forms WHERE tenant = ?", (tenant,)
        ).fetchone()["n"]
        return {
            "ok": True,
            "tenant": tenant,
            "documents": {"total": total_docs, "by_status": docs_by_status, "by_class": docs_by_class},
            "contacts": {"total": total_contacts},
            "tasks": {"total": total_tasks, "by_kind": tasks_by_kind, "by_status": tasks_by_status},
            "forms": {"total": total_forms},
        }
    finally:
        c.close()
