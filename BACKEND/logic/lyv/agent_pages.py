"""agent_pages.py — Personalized, shareable agent profile pages for Lyv Realty.

Each agent gets a unique slug → personalized page with photo, bio, contact info,
and social links. The page is shareable via URL and can be emailed. Agents can
swap/update their page anytime.

Table (in stores/lyv.sqlite):
  lyv_agent_pages — one row per agent profile page
"""
from __future__ import annotations

import datetime
import sqlite3
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores"
DB_PATH = DB_DIR / "lyv.sqlite"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conn() -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH))
    c.execute("PRAGMA journal_mode=WAL")
    c.row_factory = sqlite3.Row
    return c


def init_schema():
    with _conn() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS lyv_agent_pages (
                slug            TEXT PRIMARY KEY,
                agent_name      TEXT NOT NULL DEFAULT '',
                title           TEXT NOT NULL DEFAULT 'REALTOR®',
                team_name       TEXT NOT NULL DEFAULT 'Lyv Realty',
                bio             TEXT NOT NULL DEFAULT '',
                photo_url       TEXT NOT NULL DEFAULT '',
                phone           TEXT NOT NULL DEFAULT '',
                email           TEXT NOT NULL DEFAULT '',
                website         TEXT NOT NULL DEFAULT '',
                facebook        TEXT NOT NULL DEFAULT '',
                instagram       TEXT NOT NULL DEFAULT '',
                linkedin        TEXT NOT NULL DEFAULT '',
                custom_message  TEXT NOT NULL DEFAULT '',
                created_at      TEXT NOT NULL,
                updated_at      TEXT NOT NULL
            )
        """)


# ── CRUD ───────────────────────────────────────────────────────────


def create_page(data: dict) -> dict:
    """Create or update an agent page. slug is required."""
    slug = data.get("slug", "").strip().lower()
    slug = slug.replace(" ", "-").replace("_", "-")
    if not slug:
        return {"ok": False, "error": "slug is required"}

    now = _now()
    with _conn() as db:
        existing = db.execute("SELECT slug FROM lyv_agent_pages WHERE slug = ?", (slug,)).fetchone()
        if existing:
            # Update
            fields = [
                "agent_name", "title", "team_name", "bio", "photo_url",
                "phone", "email", "website", "facebook", "instagram",
                "linkedin", "custom_message",
            ]
            sets = []
            vals = []
            for f in fields:
                if f in data:
                    sets.append(f"{f} = ?")
                    vals.append(data[f])
            vals.append(now)
            vals.append(slug)
            db.execute(
                f"UPDATE lyv_agent_pages SET {', '.join(sets)}, updated_at = ? WHERE slug = ?",
                vals,
            )
            db.commit()
        else:
            db.execute(
                """INSERT INTO lyv_agent_pages
                   (slug, agent_name, title, team_name, bio, photo_url,
                    phone, email, website, facebook, instagram, linkedin,
                    custom_message, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    slug,
                    data.get("agent_name", ""),
                    data.get("title", "REALTOR®"),
                    data.get("team_name", "Lyv Realty"),
                    data.get("bio", ""),
                    data.get("photo_url", ""),
                    data.get("phone", ""),
                    data.get("email", ""),
                    data.get("website", ""),
                    data.get("facebook", ""),
                    data.get("instagram", ""),
                    data.get("linkedin", ""),
                    data.get("custom_message", ""),
                    now,
                    now,
                ),
            )
            db.commit()

        row = db.execute("SELECT * FROM lyv_agent_pages WHERE slug = ?", (slug,)).fetchone()
    return {"ok": True, "page": dict(row)}


def get_page(slug: str) -> dict | None:
    with _conn() as db:
        row = db.execute("SELECT * FROM lyv_agent_pages WHERE slug = ?", (slug,)).fetchone()
    return dict(row) if row else None


def list_pages() -> list[dict]:
    with _conn() as db:
        rows = db.execute("SELECT * FROM lyv_agent_pages ORDER BY updated_at DESC").fetchall()
    return [dict(r) for r in rows]


def delete_page(slug: str) -> dict:
    with _conn() as db:
        db.execute("DELETE FROM lyv_agent_pages WHERE slug = ?", (slug,))
        db.commit()
    return {"ok": True, "deleted": slug}


# ── Init ───────────────────────────────────────────────────────────

init_schema()
