"""component_studio/store.py · SQLite registry for stackable SVG components and stacks.
"""

import sqlite3, json, os, uuid, time

DB_PATH = os.environ.get("COMPONENT_DB", "/data/Projects/ATLAS/stores/component_studio.sqlite")


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    return sqlite3.connect(DB_PATH)


def _ensure_schema():
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS components (
            component_id  TEXT PRIMARY KEY,
            name          TEXT NOT NULL,
            svg_body      TEXT NOT NULL,
            tags          TEXT,           -- JSON array
            width         INTEGER DEFAULT 200,
            height        INTEGER DEFAULT 200,
            generated_by  TEXT DEFAULT 'qwen3.5:0.8b',
            prompt        TEXT,
            stackable     INTEGER DEFAULT 1,
            status        TEXT DEFAULT 'active',
            created_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_comp_tags ON components(tags);
        CREATE INDEX IF NOT EXISTS idx_comp_status ON components(status);

        CREATE TABLE IF NOT EXISTS stacks (
            stack_id      TEXT PRIMARY KEY,
            name          TEXT NOT NULL,
            svg_body      TEXT NOT NULL,
            placements    TEXT,           -- JSON array of {component_id, x, y, z}
            width         INTEGER DEFAULT 800,
            height        INTEGER DEFAULT 600,
            status        TEXT DEFAULT 'active',
            created_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_stack_status ON stacks(status);
        """)
        db.commit()


def _rowdict(r):
    d = dict(r)
    for k in ("tags", "placements"):
        if k in d and isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except Exception:
                pass
    return d


# ── Components ───────────────────────────

def create_component(name, svg_body, tags=None, width=200, height=200,
                     generated_by="qwen3.5:0.8b", prompt="", stackable=True):
    _ensure_schema()
    now = int(time.time())
    cid = "comp-" + uuid.uuid4().hex[:10]
    tags = json.dumps(tags or [])
    with _conn() as db:
        db.execute("""
            INSERT INTO components (component_id, name, svg_body, tags, width, height,
                                    generated_by, prompt, stackable, status, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, (cid, name, svg_body, tags, width, height, generated_by, prompt,
              1 if stackable else 0, "active", now))
        db.commit()
    return cid


def list_components(tag=None, status="active", limit=50, offset=0):
    _ensure_schema()
    clauses, params = ["status=?"], [status]
    if tag:
        clauses.append("tags LIKE ?")
        params.append(f'%"{tag}"%')
    where = "WHERE " + " AND ".join(clauses)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM components {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            params + [limit, offset]
        ).fetchall()
        return [_rowdict(r) for r in rows]


def get_component(cid):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM components WHERE component_id=?", (cid,)).fetchone()
        return _rowdict(r) if r else None


def delete_component(cid):
    _ensure_schema()
    with _conn() as db:
        db.execute("UPDATE components SET status='deleted' WHERE component_id=?", (cid,))
        db.commit()


# ── Stacks ───────────────────────────────

def create_stack(name, placements, width=800, height=600):
    """placements = list of {component_id, x, y, z} — z is stacking order."""
    _ensure_schema()
    now = int(time.time())
    sid = "stack-" + uuid.uuid4().hex[:10]
    # Build composite SVG from placements
    import stacker
    svg_body = stacker.compose(placements, width=width, height=height)
    placements_json = json.dumps(placements)
    with _conn() as db:
        db.execute("""
            INSERT INTO stacks (stack_id, name, svg_body, placements, width, height, status, created_at)
            VALUES (?,?,?,?,?,?,?,?)
        """, (sid, name, svg_body, placements_json, width, height, "active", now))
        db.commit()
    return sid


def list_stacks(status="active", limit=50, offset=0):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT * FROM stacks WHERE status=? ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (status, limit, offset)
        ).fetchall()
        return [_rowdict(r) for r in rows]


def get_stack(sid):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM stacks WHERE stack_id=?", (sid,)).fetchone()
        return _rowdict(r) if r else None


def delete_stack(sid):
    _ensure_schema()
    with _conn() as db:
        db.execute("UPDATE stacks SET status='deleted' WHERE stack_id=?", (sid,))
        db.commit()
