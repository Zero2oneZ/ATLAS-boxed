"""znix/store.py · zNix chain + card persistence

Tables:
- znix_chains — saved card chains (collections of cards)
- znix_cards  — individual cards in chains
"""

import sqlite3, json, os, uuid, time

DB_PATH = os.environ.get("ZNIX_DB", "/data/Projects/ATLAS/stores/znix.sqlite")

def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    return sqlite3.connect(DB_PATH)

def _ensure_schema():
    db = _conn()
    db.executescript("""
    CREATE TABLE IF NOT EXISTS znix_chains (
        id          TEXT PRIMARY KEY,
        label       TEXT NOT NULL DEFAULT 'Untitled Chain',
        card_ids    TEXT NOT NULL DEFAULT '[]',
        created_by  TEXT DEFAULT 'anonymous',
        created_at  REAL NOT NULL DEFAULT (unixepoch()),
        updated_at  REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE TABLE IF NOT EXISTS znix_cards (
        id          TEXT PRIMARY KEY,
        chain_id    TEXT NOT NULL REFERENCES znix_chains(id),
        card_type   TEXT NOT NULL DEFAULT 'generic',
        title       TEXT NOT NULL DEFAULT '',
        body        TEXT DEFAULT '',
        image_url   TEXT DEFAULT '',
        src_url     TEXT DEFAULT '',
        meta        TEXT DEFAULT '{}',
        sort_order  INTEGER NOT NULL DEFAULT 0,
        created_at  REAL NOT NULL DEFAULT (unixepoch())
    );
    CREATE INDEX IF NOT EXISTS idx_cards_chain ON znix_cards(chain_id, sort_order);
    """)
    db.commit()
    db.close()

_ensure_schema()

# ── Chains ──────────────────────────────────────────────────────────────

def list_chains(limit=50, offset=0):
    db = _conn()
    rows = db.execute(
        "SELECT id, label, card_ids, created_by, created_at, updated_at FROM znix_chains ORDER BY updated_at DESC LIMIT ? OFFSET ?",
        (limit, offset)).fetchall()
    db.close()
    return [{"id": r[0], "label": r[1], "card_ids": json.loads(r[2]), "created_by": r[3], "created_at": r[4], "updated_at": r[5]} for r in rows]

def get_chain(chain_id):
    db = _conn()
    r = db.execute("SELECT id, label, card_ids, created_by, created_at, updated_at FROM znix_chains WHERE id=?", (chain_id,)).fetchone()
    db.close()
    if not r: return None
    return {"id": r[0], "label": r[1], "card_ids": json.loads(r[2]), "created_by": r[3], "created_at": r[4], "updated_at": r[5]}

def save_chain(label, card_ids, created_by="anonymous", chain_id=None):
    db = _conn()
    cid = chain_id or str(uuid.uuid4())[:8]
    now = time.time()
    db.execute(
        "INSERT OR REPLACE INTO znix_chains (id, label, card_ids, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, COALESCE((SELECT created_at FROM znix_chains WHERE id=?), ?), ?)",
        (cid, label, json.dumps(card_ids), created_by, cid, now, now))
    db.commit()
    db.close()
    return cid

def delete_chain(chain_id):
    db = _conn()
    db.execute("DELETE FROM znix_cards WHERE chain_id=?", (chain_id,))
    db.execute("DELETE FROM znix_chains WHERE id=?", (chain_id,))
    db.commit()
    db.close()

# ── Cards ────────────────────────────────────────────────────────────────

def list_cards(chain_id):
    db = _conn()
    rows = db.execute(
        "SELECT id, chain_id, card_type, title, body, image_url, src_url, meta, sort_order, created_at FROM znix_cards WHERE chain_id=? ORDER BY sort_order",
        (chain_id,)).fetchall()
    db.close()
    return [{"id": r[0], "chain_id": r[1], "card_type": r[2], "title": r[3], "body": r[4], "image_url": r[5], "src_url": r[6], "meta": json.loads(r[7]), "sort_order": r[8], "created_at": r[9]} for r in rows]

def save_card(chain_id, card_type, title, body="", image_url="", src_url="", meta=None, sort_order=0, card_id=None):
    db = _conn()
    cid = card_id or str(uuid.uuid4())[:8]
    db.execute(
        "INSERT OR REPLACE INTO znix_cards (id, chain_id, card_type, title, body, image_url, src_url, meta, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (cid, chain_id, card_type, title, body, image_url, src_url, json.dumps(meta or {}), sort_order))
    # Update chain's card_ids
    ids = [r[0] for r in db.execute("SELECT id FROM znix_cards WHERE chain_id=? ORDER BY sort_order", (chain_id,)).fetchall()]
    db.execute("UPDATE znix_chains SET card_ids=?, updated_at=? WHERE id=?", (json.dumps(ids), time.time(), chain_id))
    db.commit()
    db.close()
    return cid

def delete_card(card_id):
    db = _conn()
    r = db.execute("SELECT chain_id FROM znix_cards WHERE id=?", (card_id,)).fetchone()
    if r:
        chain_id = r[0]
        db.execute("DELETE FROM znix_cards WHERE id=?", (card_id,))
        ids = [r2[0] for r2 in db.execute("SELECT id FROM znix_cards WHERE chain_id=? ORDER BY sort_order", (chain_id,)).fetchall()]
        db.execute("UPDATE znix_chains SET card_ids=?, updated_at=? WHERE id=?", (json.dumps(ids), time.time(), chain_id))
    db.commit()
    db.close()
