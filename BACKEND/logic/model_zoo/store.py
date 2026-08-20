"""model_zoo/store.py — SQLite catalog of local + remote AI models.

Tables:
  catalog     — known models (local or cached remote metadata)
  downloads   — active / historical pull queue
"""
from __future__ import annotations

import json, os, sqlite3, time, uuid

ATLAS = os.environ.get("ATLAS", "/data/Projects/ATLAS")
DB_PATH = os.environ.get("MODEL_ZOO_DB", f"{ATLAS}/stores/model_zoo.sqlite")


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    return sqlite3.connect(DB_PATH)


def _rowdict(row: sqlite3.Row) -> dict | None:
    if not row:
        return None
    return {k: row[k] for k in row.keys()}


def init_schema():
    with _conn() as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
        CREATE TABLE IF NOT EXISTS catalog (
            model_id    TEXT PRIMARY KEY,
            name        TEXT NOT NULL,
            source      TEXT NOT NULL,          -- ollama | huggingface | filesystem
            size_gb     REAL DEFAULT 0,
            vram_gb     REAL DEFAULT 0,
            category    TEXT DEFAULT 'general',
            tags        TEXT,                    -- JSON list
            installed   INTEGER DEFAULT 0,       -- 0 = not here, 1 = local
            path        TEXT,
            status      TEXT DEFAULT 'unknown', -- unknown | ready | active | downloading | error
            meta_json   TEXT,                    -- free-form JSON blob
            updated_at  INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_catalog_source     ON catalog(source);
        CREATE INDEX IF NOT EXISTS idx_catalog_category   ON catalog(category);
        CREATE INDEX IF NOT EXISTS idx_catalog_installed  ON catalog(installed);
        CREATE INDEX IF NOT EXISTS idx_catalog_status     ON catalog(status);

        CREATE TABLE IF NOT EXISTS downloads (
            dl_id       TEXT PRIMARY KEY,
            model_id    TEXT NOT NULL,
            source      TEXT NOT NULL,
            url         TEXT,
            status      TEXT DEFAULT 'queued',  -- queued | running | done | failed | cancelled
            progress    REAL DEFAULT 0,         -- 0.0 – 1.0
            error       TEXT,
            created_at  INTEGER,
            finished_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_downloads_status ON downloads(status);
        """)
        db.commit()


def upsert(model_id: str, name: str, source: str, *, size_gb: float = 0, vram_gb: float = 0,
           category: str = "general", tags: list | None = None, installed: int = 0,
           path: str = "", status: str = "unknown", meta_json: dict | None = None):
    init_schema()
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO catalog (model_id,name,source,size_gb,vram_gb,category,tags,installed,path,status,meta_json,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(model_id) DO UPDATE SET
                name=excluded.name, source=excluded.source, size_gb=excluded.size_gb,
                vram_gb=excluded.vram_gb, category=excluded.category, tags=excluded.tags,
                installed=excluded.installed, path=excluded.path, status=excluded.status,
                meta_json=excluded.meta_json, updated_at=excluded.updated_at
        """, (model_id, name, source, size_gb, vram_gb, category,
              json.dumps(tags or []), installed, path, status,
              json.dumps(meta_json or {}), now))
        db.commit()


def get(model_id: str) -> dict | None:
    init_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM catalog WHERE model_id=?", (model_id,)).fetchone()
        return _rowdict(row)


def search(query: str | None = None, source: str | None = None, category: str | None = None,
           installed_only: bool = False, limit: int = 100, offset: int = 0) -> list[dict]:
    init_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        args: list = []
        where_clauses: list[str] = []
        if query:
            where_clauses.append("(model_id LIKE ? OR name LIKE ?)")
            args.extend([f"%{query}%", f"%{query}%"])
        if source:
            where_clauses.append("source=?")
            args.append(source)
        if category:
            where_clauses.append("category=?")
            args.append(category)
        if installed_only:
            where_clauses.append("installed=1")
        q = "SELECT * FROM catalog"
        if where_clauses:
            q += " WHERE " + " AND ".join(where_clauses)
        q += " ORDER BY updated_at DESC LIMIT ? OFFSET ?"
        args.extend([limit, offset])
        rows = db.execute(q, args).fetchall()
        return [_rowdict(r) for r in rows]


def list_categories() -> list[dict]:
    init_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""
            SELECT category, COUNT(*) AS count,
                   SUM(CASE WHEN installed=1 THEN 1 ELSE 0 END) AS installed_count
            FROM catalog GROUP BY category ORDER BY count DESC
        """).fetchall()
        return [_rowdict(r) for r in rows]


def delete(model_id: str):
    init_schema()
    with _conn() as db:
        db.execute("DELETE FROM catalog WHERE model_id=?", (model_id,))
        db.commit()


def sync_local_ollama(models: list[dict]):
    """Bulk upsert from ollama /api/tags discovery.
    models: list of {"model_id","name","size_gb","vram_gb","category","tags"}
    """
    init_schema()
    now = int(time.time())
    with _conn() as db:
        for m in models:
            db.execute("""
                INSERT INTO catalog (model_id,name,source,size_gb,vram_gb,category,tags,installed,path,status,meta_json,updated_at)
                VALUES (?,?,?,?,?,?,?,1,?,'ready',?,?)
                ON CONFLICT(model_id) DO UPDATE SET
                    name=excluded.name, size_gb=excluded.size_gb, vram_gb=excluded.vram_gb,
                    category=excluded.category, tags=excluded.tags, installed=1,
                    path=excluded.path, status='ready', meta_json=excluded.meta_json,
                    updated_at=excluded.updated_at
            """, (m["model_id"], m.get("name", m["model_id"]), "ollama",
                  m.get("size_gb", 0), m.get("vram_gb", 0),
                  m.get("category", "general"), json.dumps(m.get("tags", [])),
                  m.get("path", ""), json.dumps(m.get("meta_json", {})), now))
        db.commit()


def sync_local_filesystem(models: list[dict]):
    """Bulk upsert from filesystem scan (GGUF / safetensors / bin)."""
    init_schema()
    now = int(time.time())
    with _conn() as db:
        for m in models:
            db.execute("""
                INSERT INTO catalog (model_id,name,source,size_gb,vram_gb,category,tags,installed,path,status,meta_json,updated_at)
                VALUES (?,?,?,?,?,?,?,1,?,'ready',?,?)
                ON CONFLICT(model_id) DO UPDATE SET
                    name=excluded.name, size_gb=excluded.size_gb, vram_gb=excluded.vram_gb,
                    category=excluded.category, tags=excluded.tags, installed=1,
                    path=excluded.path, status='ready', meta_json=excluded.meta_json,
                    updated_at=excluded.updated_at
            """, (m["model_id"], m.get("name", m["model_id"]), "filesystem",
                  m.get("size_gb", 0), m.get("vram_gb", 0),
                  m.get("category", "general"), json.dumps(m.get("tags", [])),
                  m.get("path", ""), json.dumps(m.get("meta_json", {})), now))
        db.commit()


def queue_download(model_id: str, source: str, url: str | None = None) -> str:
    init_schema()
    dl_id = "dl-" + uuid.uuid4().hex[:10]
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO downloads (dl_id, model_id, source, url, status, progress, created_at)
            VALUES (?,?,?,?,?,?,?)
        """, (dl_id, model_id, source, url or "", "queued", 0, now))
        db.commit()
    return dl_id


def update_download(dl_id: str, status: str | None = None, progress: float | None = None, error: str | None = None):
    init_schema()
    now = int(time.time())
    with _conn() as db:
        if status:
            db.execute("UPDATE downloads SET status=? WHERE dl_id=?", (status, dl_id))
        if progress is not None:
            db.execute("UPDATE downloads SET progress=? WHERE dl_id=?", (progress, dl_id))
        if error:
            db.execute("UPDATE downloads SET error=? WHERE dl_id=?", (error, dl_id))
        if status in ("done", "failed", "cancelled"):
            db.execute("UPDATE downloads SET finished_at=? WHERE dl_id=?", (now, dl_id))
        db.commit()


def list_downloads(status: str | None = None, limit: int = 50) -> list[dict]:
    init_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        q = "SELECT * FROM downloads"
        args: list = []
        if status:
            q += " WHERE status=?"
            args.append(status)
        q += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        rows = db.execute(q, args).fetchall()
        return [_rowdict(r) for r in rows]


def prune_old_downloads(keep: int = 100):
    init_schema()
    with _conn() as db:
        db.execute("""
            DELETE FROM downloads WHERE dl_id NOT IN (
                SELECT dl_id FROM downloads ORDER BY created_at DESC LIMIT ?
            )
        """, (keep,))
        db.commit()
