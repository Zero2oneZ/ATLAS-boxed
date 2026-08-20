"""nixstring_portal/store.py — NixPortal content + classifieds + listings substrate.

NixPortal = reddit × craigslist × ecommerce + topics.
Tables:
  portal_threads   — posts of kind topic/classified/product/clan_recruit/help_wanted/offer
  portal_votes     — up/down votes per thread
  portal_watchlist — user saved/watched threads
  portal_listings  — ecommerce cross-link to products
  portal_replies   — nested reply tree (flattened for SQLite)

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from pathlib import Path

DB_DIR = Path("/data/Projects/ATLAS/stores")
DB_PATH = DB_DIR / "nixstring_portal.sqlite"


def _conn():
    DB_DIR.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(str(DB_PATH))


def _rowdict(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in row.keys()}


def _ensure_schema():
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS portal_threads (
            thread_id    TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            kind         TEXT NOT NULL CHECK(kind IN ('topic','classified','product','clan_recruit','help_wanted','offer')),
            title        TEXT NOT NULL,
            body         TEXT,
            tags         TEXT,                 -- JSON array
            scope        TEXT DEFAULT 'public', -- hidden|private|shared|public
            parent_id    TEXT,                  -- reply tree root
            guild_id     TEXT,                  -- branded store / clan
            product_id   TEXT,                  -- linked product
            nix_percent  INTEGER,              -- commission if product-linked
            vote_score   INTEGER DEFAULT 0,
            reply_count  INTEGER DEFAULT 0,
            view_count   INTEGER DEFAULT 0,
            status       TEXT DEFAULT 'active', -- active | paused | removed
            created_at   INTEGER,
            updated_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_pt_user ON portal_threads(user_id);
        CREATE INDEX IF NOT EXISTS idx_pt_kind ON portal_threads(kind);
        CREATE INDEX IF NOT EXISTS idx_pt_scope ON portal_threads(scope);
        CREATE INDEX IF NOT EXISTS idx_pt_guild ON portal_threads(guild_id);
        CREATE INDEX IF NOT EXISTS idx_pt_product ON portal_threads(product_id);
        CREATE INDEX IF NOT EXISTS idx_pt_parent ON portal_threads(parent_id);
        CREATE INDEX IF NOT EXISTS idx_pt_created ON portal_threads(created_at);
        CREATE INDEX IF NOT EXISTS idx_pt_status ON portal_threads(status);

        CREATE TABLE IF NOT EXISTS portal_votes (
            vote_id      TEXT PRIMARY KEY,
            thread_id    TEXT NOT NULL,
            user_id      TEXT NOT NULL,
            direction    INTEGER NOT NULL CHECK(direction IN (-1,1)),
            created_at   INTEGER,
            UNIQUE(thread_id, user_id)
        );
        CREATE INDEX IF NOT EXISTS idx_pv_thread ON portal_votes(thread_id);
        CREATE INDEX IF NOT EXISTS idx_pv_user ON portal_votes(user_id);

        CREATE TABLE IF NOT EXISTS portal_watchlist (
            watch_id     TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            thread_id    TEXT NOT NULL,
            notify_replies INTEGER DEFAULT 1,
            created_at   INTEGER,
            UNIQUE(user_id, thread_id)
        );
        CREATE INDEX IF NOT EXISTS idx_pw_user ON portal_watchlist(user_id);
        CREATE INDEX IF NOT EXISTS idx_pw_thread ON portal_watchlist(thread_id);

        CREATE TABLE IF NOT EXISTS portal_listings (
            listing_id   TEXT PRIMARY KEY,
            thread_id    TEXT NOT NULL,
            product_id   TEXT,
            price_cents  INTEGER,
            currency     TEXT DEFAULT 'USD',
            location     TEXT,
            condition    TEXT,                  -- new|used|refurb|digital
            status       TEXT DEFAULT 'active',
            created_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_pl_thread ON portal_listings(thread_id);
        CREATE INDEX IF NOT EXISTS idx_pl_product ON portal_listings(product_id);

        CREATE TABLE IF NOT EXISTS portal_replies (
            reply_id     TEXT PRIMARY KEY,
            thread_id    TEXT NOT NULL,
            user_id      TEXT NOT NULL,
            parent_reply_id TEXT,
            body         TEXT,
            vote_score   INTEGER DEFAULT 0,
            status       TEXT DEFAULT 'active',
            created_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_pr_thread ON portal_replies(thread_id);
        CREATE INDEX IF NOT EXISTS idx_pr_user ON portal_replies(user_id);
        CREATE INDEX IF NOT EXISTS idx_pr_parent ON portal_replies(parent_reply_id);
        """)
        db.commit()


# ── Threads ────────────────────────────────────────────────────────────────

def create_thread(user_id: str, kind: str, title: str, body: str = "", **kwargs) -> str:
    _ensure_schema()
    if kind not in ("topic", "classified", "product", "clan_recruit", "help_wanted", "offer"):
        raise ValueError(f"invalid kind: {kind}")
    now = int(time.time())
    tid = f"thread-{uuid.uuid4().hex[:10]}"
    tags = kwargs.get("tags", [])
    if isinstance(tags, list):
        tags = json.dumps(tags)
    with _conn() as db:
        db.execute("""
            INSERT INTO portal_threads
            (thread_id, user_id, kind, title, body, tags, scope, parent_id, guild_id,
             product_id, nix_percent, status, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (tid, user_id, kind, title, body, tags,
              kwargs.get("scope", "public"), kwargs.get("parent_id"),
              kwargs.get("guild_id"), kwargs.get("product_id"),
              kwargs.get("nix_percent"), kwargs.get("status", "active"), now, now))
        db.commit()
    return tid


def list_threads(kind: str | None = None, scope: str | None = None, guild_id: str | None = None,
                 user_id: str | None = None, tag: str | None = None, sort: str = "hot",
                 limit: int = 50, offset: int = 0) -> list[dict]:
    _ensure_schema()
    clauses, params = ["status='active'"], []
    if kind:
        clauses.append("kind=?"); params.append(kind)
    if scope:
        clauses.append("scope=?"); params.append(scope)
    if guild_id:
        clauses.append("guild_id=?"); params.append(guild_id)
    if user_id:
        clauses.append("user_id=?"); params.append(user_id)
    if tag:
        clauses.append("tags LIKE ?"); params.append(f'%"{tag}"%')
    order = {
        "new": "created_at DESC",
        "hot": "(vote_score * 2 + reply_count + view_count) DESC, created_at DESC",
        "top": "vote_score DESC, created_at DESC",
    }.get(sort, "created_at DESC")
    where = "WHERE " + " AND ".join(clauses)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM portal_threads {where} ORDER BY {order} LIMIT ? OFFSET ?",
            params + [limit, offset]
        ).fetchall()
        return [_thread_out(_rowdict(r)) for r in rows]


def get_thread(thread_id: str) -> dict | None:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM portal_threads WHERE thread_id=?", (thread_id,)).fetchone()
        if not r:
            return None
        return _thread_out(_rowdict(r))


def update_thread(thread_id: str, user_id: str, **fields) -> dict:
    _ensure_schema()
    allowed = {"title", "body", "tags", "scope", "status", "nix_percent", "product_id"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return {"ok": False, "error": "no valid fields"}
    if "tags" in updates and isinstance(updates["tags"], list):
        updates["tags"] = json.dumps(updates["tags"])
    updates["updated_at"] = int(time.time())
    sets = ", ".join(f"{k}=?" for k in updates)
    vals = list(updates.values()) + [thread_id, user_id]
    with _conn() as db:
        cur = db.execute(f"UPDATE portal_threads SET {sets} WHERE thread_id=? AND user_id=?", vals)
        db.commit()
        if cur.rowcount == 0:
            return {"ok": False, "error": "not found or not authorized"}
    return {"ok": True}


def delete_thread(thread_id: str, user_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        cur = db.execute(
            "UPDATE portal_threads SET status='removed', updated_at=? WHERE thread_id=? AND user_id=?",
            (int(time.time()), thread_id, user_id)
        )
        db.commit()
        if cur.rowcount == 0:
            return {"ok": False, "error": "not found or not authorized"}
    return {"ok": True}


def increment_views(thread_id: str):
    _ensure_schema()
    with _conn() as db:
        db.execute("UPDATE portal_threads SET view_count = view_count + 1 WHERE thread_id=?", (thread_id,))
        db.commit()


def _thread_out(d: dict) -> dict:
    for k in ("tags",):
        if d.get(k) and isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except Exception:
                d[k] = []
    return d


# ── Votes ──────────────────────────────────────────────────────────────────

def vote_thread(thread_id: str, user_id: str, direction: int) -> dict:
    _ensure_schema()
    if direction not in (-1, 1):
        return {"ok": False, "error": "direction must be -1 or 1"}
    now = int(time.time())
    with _conn() as db:
        # Remove any existing vote from this user
        old = db.execute("SELECT direction FROM portal_votes WHERE thread_id=? AND user_id=?",
                         (thread_id, user_id)).fetchone()
        if old:
            db.execute("UPDATE portal_threads SET vote_score = vote_score - ? WHERE thread_id=?",
                       (old[0], thread_id))
        # Insert / replace
        db.execute("""
            INSERT INTO portal_votes (vote_id, thread_id, user_id, direction, created_at)
            VALUES (?,?,?,?,?)
            ON CONFLICT(thread_id, user_id) DO UPDATE SET direction=excluded.direction, created_at=excluded.created_at
        """, (f"vote-{uuid.uuid4().hex[:10]}", thread_id, user_id, direction, now))
        db.execute("UPDATE portal_threads SET vote_score = vote_score + ? WHERE thread_id=?",
                   (direction, thread_id))
        db.commit()
    return {"ok": True, "direction": direction}


# ── Replies ────────────────────────────────────────────────────────────────

def create_reply(thread_id: str, user_id: str, body: str, parent_reply_id: str | None = None) -> str:
    _ensure_schema()
    rid = f"reply-{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO portal_replies (reply_id, thread_id, user_id, parent_reply_id, body, created_at)
            VALUES (?,?,?,?,?,?)
        """, (rid, thread_id, user_id, parent_reply_id, body, now))
        db.execute("UPDATE portal_threads SET reply_count = reply_count + 1, updated_at=? WHERE thread_id=?",
                   (now, thread_id))
        db.commit()
    return rid


def list_replies(thread_id: str, limit: int = 50) -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT * FROM portal_replies WHERE thread_id=? AND status='active' ORDER BY created_at ASC LIMIT ?",
            (thread_id, limit)
        ).fetchall()
        return [_rowdict(r) for r in rows]


# ── Watchlist ──────────────────────────────────────────────────────────────

def watch_thread(user_id: str, thread_id: str, notify_replies: bool = True) -> str:
    _ensure_schema()
    wid = f"watch-{uuid.uuid4().hex[:10]}"
    with _conn() as db:
        db.execute("""
            INSERT INTO portal_watchlist (watch_id, user_id, thread_id, notify_replies, created_at)
            VALUES (?,?,?,?,?)
            ON CONFLICT(user_id, thread_id) DO UPDATE SET notify_replies=excluded.notify_replies
        """, (wid, user_id, thread_id, int(notify_replies), int(time.time())))
        db.commit()
    return wid


def unwatch_thread(user_id: str, thread_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        db.execute("DELETE FROM portal_watchlist WHERE user_id=? AND thread_id=?", (user_id, thread_id))
        db.commit()
    return {"ok": True}


# ── Listings ───────────────────────────────────────────────────────────────

def create_listing(thread_id: str, price_cents: int | None = None, currency: str = "USD",
                   location: str = "", condition: str = "new", product_id: str | None = None) -> str:
    _ensure_schema()
    lid = f"listing-{uuid.uuid4().hex[:10]}"
    with _conn() as db:
        db.execute("""
            INSERT INTO portal_listings (listing_id, thread_id, product_id, price_cents, currency, location, condition, created_at)
            VALUES (?,?,?,?,?,?,?,?)
        """, (lid, thread_id, product_id, price_cents, currency, location, condition, int(time.time())))
        db.commit()
    return lid


def get_listing(thread_id: str) -> dict | None:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM portal_listings WHERE thread_id=?", (thread_id,)).fetchone()
        return _rowdict(r) if r else None


# ── Dashboard / aggregate ──────────────────────────────────────────────────

def get_portal_dashboard(user_id: str | None = None) -> dict:
    _ensure_schema()
    with _conn() as db:
        totals = db.execute("""
            SELECT kind, COUNT(*) FROM portal_threads WHERE status='active' GROUP BY kind
        """).fetchall()
        kinds = {k: c for k, c in totals}
        watches = 0
        if user_id:
            watches = db.execute("SELECT COUNT(*) FROM portal_watchlist WHERE user_id=?", (user_id,)).fetchone()[0]
    return {
        "ok": True,
        "threads_by_kind": kinds,
        "total_threads": sum(kinds.values()),
        "watchlist_count": watches,
    }


# ── Seed demo ────────────────────────────────────────────────────────────────

def seed_demo(user_id: str = "anonymous"):
    """Idempotent demo threads for NixPortal."""
    _ensure_schema()
    if list_threads(limit=1):
        return
    now = int(time.time())
    threads = [
        ("topic", "Welcome to NixPortal", "Reddit meets Craigslist meets ecommerce. Post topics, classifieds, products, clans, or help wanted.", ["welcome", "meta"]),
        ("help_wanted", "Looking for a Twitch clip editor", "Need someone to cut highlights from last week's stream. Pay in BitwiseX tokens.", ["twitch", "gig", "video"]),
        ("classified", "Selling custom prompt packs", "500 prompts for Midjourney/SDXL. Digital delivery.", ["digital", "prompts"]),
        ("clan_recruit", "Crypto SaaS builders wanted", "Building agentic storefronts for DeFi dashboards. HITL default on.", ["clan", "crypto", "saas"]),
        ("offer", "Nix this tee-shirt design for 15%", "I made a design. Resell it and keep 15%.", ["nix", "apparel", "offer"]),
    ]
    for kind, title, body, tags in threads:
        create_thread(user_id, kind, title, body, tags=tags)
    print("Seeded NixPortal:", len(list_threads(limit=100)), "threads")


if __name__ == "__main__":
    seed_demo()
