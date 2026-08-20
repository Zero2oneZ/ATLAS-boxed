"""annotate_store.py — SQLite-backed annotation lock-in store.

Mirrors BACKEND/logic/lennox/intake_store.py conventions:
- idempotent init_schema()
- row_factory=True by default (returns sqlite3.Row)
- timestamps via _now() (UTC ISO-8601)

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import datetime
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores"
DB_PATH = DB_DIR / "nixi_annotate.sqlite"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conn(row_factory: bool = True) -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=15)
    if row_factory:
        c.row_factory = sqlite3.Row
    return c


SCHEMA = """
CREATE TABLE IF NOT EXISTS annotations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL,
    block_id TEXT,
    target_url TEXT NOT NULL,
    target_signature_id INTEGER,
    who TEXT,
    what TEXT,
    why TEXT,
    where_loc TEXT,
    when_iso TEXT,
    kind TEXT DEFAULT 'annotation',
    state TEXT DEFAULT 'ISNT',
    confidence REAL DEFAULT 1.0,
    created_at TEXT,
    FOREIGN KEY (target_signature_id) REFERENCES page_signatures(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_annot_doc ON annotations(doc_id);
CREATE INDEX IF NOT EXISTS idx_annot_sig ON annotations(target_signature_id);
CREATE INDEX IF NOT EXISTS idx_annot_kind ON annotations(kind);
CREATE INDEX IF NOT EXISTS idx_annot_state ON annotations(state);
CREATE UNIQUE INDEX IF NOT EXISTS idx_annot_doc_block ON annotations(doc_id, block_id);

CREATE TABLE IF NOT EXISTS page_signatures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL,
    selector TEXT,
    ocr_text TEXT,
    bbox_json TEXT,
    visual_hash TEXT NOT NULL,
    src_hash TEXT,
    captured_at TEXT,
    UNIQUE(url, selector, visual_hash)
);
CREATE INDEX IF NOT EXISTS idx_sig_url ON page_signatures(url);
CREATE INDEX IF NOT EXISTS idx_sig_vhash ON page_signatures(visual_hash);

CREATE TABLE IF NOT EXISTS allowed_domains (
    domain TEXT PRIMARY KEY,
    added_by TEXT,
    dcc_claim_id TEXT,
    added_at TEXT,
    status TEXT DEFAULT 'pending'
);
CREATE INDEX IF NOT EXISTS idx_dom_status ON allowed_domains(status);

CREATE TABLE IF NOT EXISTS pdf_extracts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pdf_path TEXT NOT NULL,
    page INTEGER,
    field_name TEXT,
    field_value TEXT,
    field_bbox_json TEXT,
    extracted_at TEXT,
    source TEXT DEFAULT 'pymupdf'
);
CREATE INDEX IF NOT EXISTS idx_pdf_path ON pdf_extracts(pdf_path);
CREATE INDEX IF NOT EXISTS idx_pdf_field ON pdf_extracts(field_name);
"""


def init_schema() -> None:
    c = _conn(row_factory=False)
    c.executescript(SCHEMA)
    c.commit()


# ---------- annotations ----------

def upsert_annotation(row: dict[str, Any]) -> int:
    """Insert or replace an annotation. block_id unique-per-doc."""
    c = _conn(row_factory=False)
    now = _now()
    cur = c.execute(
        """
        INSERT INTO annotations
            (doc_id, block_id, target_url, target_signature_id,
             who, what, why, where_loc, when_iso,
             kind, state, confidence, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(doc_id, block_id) DO UPDATE SET
            target_url = excluded.target_url,
            target_signature_id = excluded.target_signature_id,
            who = excluded.who,
            what = excluded.what,
            why = excluded.why,
            where_loc = excluded.where_loc,
            when_iso = excluded.when_iso,
            kind = excluded.kind,
            state = excluded.state,
            confidence = excluded.confidence
        """,
        (
            row["doc_id"],
            row["block_id"],
            row["target_url"],
            row.get("target_signature_id"),
            row.get("who"),
            row.get("what"),
            row.get("why"),
            row.get("where_loc"),
            row.get("when_iso"),
            row.get("kind", "annotation"),
            row.get("state", "ISNT"),
            row.get("confidence", 1.0),
            now,
        ),
    )
    c.commit()
    return cur.lastrowid or 0


def list_annotations(doc_id: str | None = None) -> list[sqlite3.Row]:
    c = _conn()
    if doc_id is None:
        return c.execute("SELECT * FROM annotations ORDER BY id DESC").fetchall()
    return c.execute(
        "SELECT * FROM annotations WHERE doc_id = ? ORDER BY id DESC",
        (doc_id,),
    ).fetchall()


# ---------- page_signatures ----------

def upsert_signature(row: dict[str, Any]) -> int:
    """Insert or replace a page signature. UNIQUE(url, selector, visual_hash)."""
    c = _conn(row_factory=False)
    cur = c.execute(
        """
        INSERT INTO page_signatures
            (url, selector, ocr_text, bbox_json, visual_hash, src_hash, captured_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(url, selector, visual_hash) DO UPDATE SET
            ocr_text = excluded.ocr_text,
            bbox_json = excluded.bbox_json,
            src_hash = COALESCE(excluded.src_hash, page_signatures.src_hash)
        """,
        (
            row["url"],
            row.get("selector"),
            row.get("ocr_text"),
            json.dumps(row.get("bbox") or {}),
            row["visual_hash"],
            row.get("src_hash"),
            row.get("captured_at") or _now(),
        ),
    )
    c.commit()
    return cur.lastrowid or 0


def find_signature(url: str, selector: str, visual_hash: str) -> sqlite3.Row | None:
    c = _conn()
    return c.execute(
        "SELECT * FROM page_signatures WHERE url=? AND selector=? AND visual_hash=?",
        (url, selector, visual_hash),
    ).fetchone()


def find_by_visual_hash(visual_hash: str) -> list[sqlite3.Row]:
    c = _conn()
    return c.execute(
        "SELECT * FROM page_signatures WHERE visual_hash = ? ORDER BY captured_at DESC",
        (visual_hash,),
    ).fetchall()


# ---------- allowed_domains ----------

def add_allowed_domain(domain: str, added_by: str,
                       dcc_claim_id: str | None = None,
                       status: str = "pending") -> int:
    c = _conn(row_factory=False)
    cur = c.execute(
        """
        INSERT INTO allowed_domains (domain, added_by, dcc_claim_id, added_at, status)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(domain) DO UPDATE SET
            added_by = excluded.added_by,
            dcc_claim_id = COALESCE(excluded.dcc_claim_id, allowed_domains.dcc_claim_id),
            status = excluded.status,
            added_at = excluded.added_at
        """,
        (domain, added_by, dcc_claim_id, _now(), status),
    )
    c.commit()
    return cur.lastrowid or 0


def list_allowed_domains(status: str | None = None) -> list[sqlite3.Row]:
    c = _conn()
    if status is None:
        return c.execute(
            "SELECT * FROM allowed_domains WHERE status='approved' "
            "ORDER BY domain"
        ).fetchall()
    return c.execute(
        "SELECT * FROM allowed_domains WHERE status=? ORDER BY domain",
        (status,),
    ).fetchall()


def approve_domain(domain: str) -> None:
    c = _conn(row_factory=False)
    c.execute(
        "UPDATE allowed_domains SET status='approved' WHERE domain=?",
        (domain,),
    )
    c.commit()


# ---------- pdf_extracts ----------

def insert_pdf_extract(row: dict[str, Any]) -> int:
    c = _conn(row_factory=False)
    cur = c.execute(
        """
        INSERT INTO pdf_extracts
            (pdf_path, page, field_name, field_value, field_bbox_json, extracted_at, source)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row["pdf_path"],
            row.get("page"),
            row.get("field_name"),
            row.get("field_value"),
            json.dumps(row.get("bbox") or {}),
            row.get("extracted_at") or _now(),
            row.get("source", "pymupdf"),
        ),
    )
    c.commit()
    return cur.lastrowid or 0


def list_pdf_extracts(pdf_path: str | None = None) -> list[sqlite3.Row]:
    c = _conn()
    if pdf_path is None:
        return c.execute("SELECT * FROM pdf_extracts ORDER BY id").fetchall()
    return c.execute(
        "SELECT * FROM pdf_extracts WHERE pdf_path = ? ORDER BY page, id",
        (pdf_path,),
    ).fetchall()


# ---------- aggregation ----------

def stats() -> dict[str, Any]:
    c = _conn()
    return {
        "annotations": c.execute("SELECT COUNT(*) AS n FROM annotations").fetchone()["n"],
        "signatures": c.execute("SELECT COUNT(*) AS n FROM page_signatures").fetchone()["n"],
        "domains_total": c.execute("SELECT COUNT(*) AS n FROM allowed_domains").fetchone()["n"],
        "domains_approved": c.execute(
            "SELECT COUNT(*) AS n FROM allowed_domains WHERE status='approved'"
        ).fetchone()["n"],
        "pdf_extracts": c.execute("SELECT COUNT(*) AS n FROM pdf_extracts").fetchone()["n"],
    }


# ---------- helpers ----------

def compute_visual_hash(ocr_text: str, bbox: dict[str, float]) -> str:
    """blake2b 16-byte digest of (ocr_text + bbox). Stable across runs."""
    payload = (ocr_text or "").strip() + "|" + json.dumps(bbox, sort_keys=True)
    return hashlib.blake2b(payload.encode("utf-8"), digest_size=16).hexdigest()


def compute_src_hash(page_text: str) -> str:
    return hashlib.blake2b((page_text or "").encode("utf-8"), digest_size=16).hexdigest()


def make_block_id(url: str, selector: str, line_no: int) -> str:
    """Stable block_id for an annotation in a doc."""
    payload = f"{url}|{selector}|{line_no}"
    return hashlib.blake2b(payload.encode("utf-8"), digest_size=12).hexdigest()