"""gui_behavior/store.py · SQLite registry for GUI behavior templates.

A *template* is a board of colored squares (blocks). Containment is meaning:
a block geometrically inside another block IS its child. Every block carries a
described behavior (trigger / action / state), so the board explains what the
GUI *does*, not just what it looks like — one step deeper than a screenshot.

A block may carry `ref_template` — pointing at another saved template. That is
what makes templates referenceable and composable (recursive by design).

Templates can be viewed standalone (one GUI card + its behavior) or chained
into a *series* (an ordered set of boards describing a flow).
"""

import sqlite3, json, os, uuid, time

DB_PATH = os.environ.get(
    "GUI_BEHAVIOR_DB", "/data/Projects/ATLAS/stores/gui_behavior.sqlite"
)

# `description` is the one field that matters — plain language, what this square
# is or how it behaves. The rest are optional and kept for older boards.
BEHAVIOR_FIELDS = ("description", "trigger", "action", "state", "notes")


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    return db


def _ensure_schema():
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS templates (
            template_id  TEXT PRIMARY KEY,
            name         TEXT NOT NULL,
            description  TEXT DEFAULT '',
            kind         TEXT DEFAULT 'card',   -- card | screen | flow-step | primitive
            width        INTEGER DEFAULT 900,
            height       INTEGER DEFAULT 600,
            tags         TEXT DEFAULT '[]',
            version      INTEGER DEFAULT 1,
            status       TEXT DEFAULT 'active',
            created_at   INTEGER,
            updated_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_tpl_status ON templates(status);

        CREATE TABLE IF NOT EXISTS blocks (
            block_id      TEXT PRIMARY KEY,
            template_id   TEXT NOT NULL,
            parent_id     TEXT,               -- resolved from containment
            label         TEXT DEFAULT '',
            color         TEXT DEFAULT '#4b9fd5',
            role          TEXT DEFAULT '',    -- container | control | surface | feed | gate
            x INTEGER, y INTEGER, w INTEGER, h INTEGER,
            behavior      TEXT DEFAULT '{}',  -- JSON {trigger,action,state,notes}
            ref_template  TEXT,               -- another template_id (composition)
            ordinal       INTEGER DEFAULT 0,
            created_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_blk_tpl ON blocks(template_id);
        CREATE INDEX IF NOT EXISTS idx_blk_parent ON blocks(parent_id);

        -- arrows: an explicit edge between two squares (flow, data, trigger…)
        CREATE TABLE IF NOT EXISTS edges (
            edge_id      TEXT PRIMARY KEY,
            template_id  TEXT NOT NULL,
            from_block   TEXT NOT NULL,
            to_block     TEXT NOT NULL,
            label        TEXT DEFAULT '',
            color        TEXT DEFAULT '#8a93a3',
            created_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_edge_tpl ON edges(template_id);

        CREATE TABLE IF NOT EXISTS series (
            series_id    TEXT PRIMARY KEY,
            name         TEXT NOT NULL,
            description  TEXT DEFAULT '',
            frames       TEXT DEFAULT '[]',   -- JSON [{template_id, caption}]
            status       TEXT DEFAULT 'active',
            created_at   INTEGER,
            updated_at   INTEGER
        );
        """)
        db.commit()


_ensure_schema()


def _now():
    return int(time.time())


def _row(r):
    d = dict(r)
    for k in ("tags", "frames", "behavior"):
        if k in d and isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except Exception:
                d[k] = [] if k in ("tags", "frames") else {}
    return d


# ── containment → parenthood ──────────────────────────────────────────
def _contains(outer, inner):
    """True when `inner` sits fully inside `outer` (and is not the same box)."""
    if outer is inner:
        return False
    return (
        inner["x"] >= outer["x"]
        and inner["y"] >= outer["y"]
        and inner["x"] + inner["w"] <= outer["x"] + outer["w"]
        and inner["y"] + inner["h"] <= outer["y"] + outer["h"]
        and (inner["w"] * inner["h"]) < (outer["w"] * outer["h"])
    )


def resolve_parents(blocks):
    """Parent of a block = the SMALLEST block that fully contains it.

    This is the whole grammar of the dashboard: nesting is not decoration,
    it is the parent/child edge. Returns the same list with parent_id set.
    """
    for b in blocks:
        best = None
        for cand in blocks:
            if _contains(cand, b):
                if best is None or (cand["w"] * cand["h"]) < (best["w"] * best["h"]):
                    best = cand
        b["parent_id"] = best["block_id"] if best else None
    return blocks


def as_tree(blocks):
    """Nest a flat block list into a containment tree (roots first)."""
    by_id = {b["block_id"]: dict(b, children=[]) for b in blocks}
    roots = []
    for b in by_id.values():
        pid = b.get("parent_id")
        if pid and pid in by_id:
            by_id[pid]["children"].append(b)
        else:
            roots.append(b)
    def _sort(ns):
        ns.sort(key=lambda n: (n.get("ordinal", 0), n["y"], n["x"]))
        for n in ns:
            _sort(n["children"])
    _sort(roots)
    return roots


# ── templates ─────────────────────────────────────────────────────────
def save_template(payload):
    """Create or update a template plus its blocks. Blocks are replaced whole."""
    tid = payload.get("template_id") or f"tpl_{uuid.uuid4().hex[:10]}"
    now = _now()
    blocks = payload.get("blocks") or []
    for b in blocks:
        b.setdefault("block_id", f"blk_{uuid.uuid4().hex[:10]}")
        for k in ("x", "y", "w", "h"):
            b[k] = int(round(float(b.get(k, 0))))
        beh = b.get("behavior") or {}
        if isinstance(beh, str):
            beh = {"description": beh}
        b["behavior"] = {k: beh.get(k, "") for k in BEHAVIOR_FIELDS}
    resolve_parents(blocks)

    edges = payload.get("edges") or []
    known = {b["block_id"] for b in blocks}
    edges = [e for e in edges if e.get("from_block") in known and e.get("to_block") in known]
    for e in edges:
        e.setdefault("edge_id", f"edg_{uuid.uuid4().hex[:10]}")

    with _conn() as db:
        existing = db.execute(
            "SELECT version, created_at FROM templates WHERE template_id=?", (tid,)
        ).fetchone()
        version = (existing["version"] + 1) if existing else 1
        created = existing["created_at"] if existing else now
        db.execute(
            """INSERT INTO templates
               (template_id,name,description,kind,width,height,tags,version,status,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(template_id) DO UPDATE SET
                 name=excluded.name, description=excluded.description, kind=excluded.kind,
                 width=excluded.width, height=excluded.height, tags=excluded.tags,
                 version=excluded.version, status=excluded.status, updated_at=excluded.updated_at""",
            (
                tid,
                payload.get("name") or "untitled",
                payload.get("description", ""),
                payload.get("kind", "card"),
                int(payload.get("width", 900)),
                int(payload.get("height", 600)),
                json.dumps(payload.get("tags") or []),
                version,
                payload.get("status", "active"),
                created,
                now,
            ),
        )
        db.execute("DELETE FROM blocks WHERE template_id=?", (tid,))
        for i, b in enumerate(blocks):
            db.execute(
                """INSERT INTO blocks
                   (block_id,template_id,parent_id,label,color,role,x,y,w,h,behavior,ref_template,ordinal,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    b["block_id"], tid, b.get("parent_id"),
                    b.get("label", ""), b.get("color", "#4b9fd5"), b.get("role", ""),
                    b["x"], b["y"], b["w"], b["h"],
                    json.dumps(b["behavior"]),
                    b.get("ref_template") or None,
                    b.get("ordinal", i), now,
                ),
            )
        db.execute("DELETE FROM edges WHERE template_id=?", (tid,))
        for e in edges:
            db.execute(
                """INSERT INTO edges
                   (edge_id,template_id,from_block,to_block,label,color,created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (e["edge_id"], tid, e["from_block"], e["to_block"],
                 e.get("label", ""), e.get("color", "#8a93a3"), now),
            )
        db.commit()
    return get_template(tid)


def get_template(tid):
    with _conn() as db:
        t = db.execute("SELECT * FROM templates WHERE template_id=?", (tid,)).fetchone()
        if not t:
            return None
        out = _row(t)
        blocks = [
            _row(r)
            for r in db.execute(
                "SELECT * FROM blocks WHERE template_id=? ORDER BY ordinal", (tid,)
            )
        ]
        edges = [
            _row(r)
            for r in db.execute("SELECT * FROM edges WHERE template_id=?", (tid,))
        ]
    out["blocks"] = blocks
    out["edges"] = edges
    out["tree"] = as_tree(blocks)
    return out


def list_templates(status="active"):
    with _conn() as db:
        rows = db.execute(
            "SELECT t.*, (SELECT COUNT(*) FROM blocks b WHERE b.template_id=t.template_id) AS block_count "
            "FROM templates t WHERE t.status=? ORDER BY t.updated_at DESC",
            (status,),
        ).fetchall()
    return [_row(r) for r in rows]


def find_template(needle):
    """Resolve a template by id, exact name, or case-insensitive partial name."""
    if get_template(needle):
        return needle
    with _conn() as db:
        r = db.execute(
            "SELECT template_id FROM templates WHERE status='active' AND lower(name)=lower(?)",
            (needle,),
        ).fetchone()
        if not r:
            r = db.execute(
                "SELECT template_id FROM templates WHERE status='active' "
                "AND lower(name) LIKE lower(?) ORDER BY updated_at DESC",
                (f"%{needle}%",),
            ).fetchone()
    return r["template_id"] if r else None


def delete_template(tid):
    with _conn() as db:
        db.execute("UPDATE templates SET status='archived' WHERE template_id=?", (tid,))
        db.commit()
    return {"ok": True, "template_id": tid}


# ── series ────────────────────────────────────────────────────────────
def save_series(payload):
    sid = payload.get("series_id") or f"ser_{uuid.uuid4().hex[:10]}"
    now = _now()
    frames = payload.get("frames") or []
    frames = [
        {"template_id": f["template_id"], "caption": f.get("caption", "")}
        if isinstance(f, dict) else {"template_id": f, "caption": ""}
        for f in frames
    ]
    with _conn() as db:
        ex = db.execute("SELECT created_at FROM series WHERE series_id=?", (sid,)).fetchone()
        db.execute(
            """INSERT INTO series (series_id,name,description,frames,status,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(series_id) DO UPDATE SET
                 name=excluded.name, description=excluded.description,
                 frames=excluded.frames, status=excluded.status, updated_at=excluded.updated_at""",
            (sid, payload.get("name") or "untitled series", payload.get("description", ""),
             json.dumps(frames), payload.get("status", "active"),
             ex["created_at"] if ex else now, now),
        )
        db.commit()
    return get_series(sid)


def get_series(sid, expand=True):
    with _conn() as db:
        r = db.execute("SELECT * FROM series WHERE series_id=?", (sid,)).fetchone()
    if not r:
        return None
    out = _row(r)
    if expand:
        for f in out["frames"]:
            f["template"] = get_template(f["template_id"])
    return out


def list_series():
    with _conn() as db:
        rows = db.execute(
            "SELECT * FROM series WHERE status='active' ORDER BY updated_at DESC"
        ).fetchall()
    return [_row(r) for r in rows]
