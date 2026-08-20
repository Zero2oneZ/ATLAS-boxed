"""furniture_store.py — SQLite-backed priced-product store.

Tables:
  furniture_products    one row per unique priced product card
  furniture_buckets     room-bucket classification (kids/outdoor/...)

Schema is idempotent; init_schema() is called from every CRUD entry point.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import datetime
import sqlite3
from pathlib import Path
from typing import Any, Iterable

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores"
DB_PATH = DB_DIR / "furniture.sqlite"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conn(row_factory: bool = True) -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=15)
    if row_factory:
        c.row_factory = sqlite3.Row
    return c


SCHEMA = """
CREATE TABLE IF NOT EXISTS furniture_products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_slug TEXT NOT NULL,
    room_bucket   TEXT NOT NULL,
    price_usd     REAL NOT NULL,
    price_raw     TEXT NOT NULL,
    href          TEXT NOT NULL,
    href_normalized TEXT NOT NULL,
    seller        TEXT,
    src_page_hash TEXT,
    fetched_at    TEXT,
    ingested_at   TEXT,
    UNIQUE(href_normalized)
);
CREATE INDEX IF NOT EXISTS idx_furniture_bucket    ON furniture_products(room_bucket);
CREATE INDEX IF NOT EXISTS idx_furniture_category  ON furniture_products(category_slug);
CREATE INDEX IF NOT EXISTS idx_furniture_price     ON furniture_products(price_usd);
CREATE INDEX IF NOT EXISTS idx_furniture_seller    ON furniture_products(seller);

CREATE TABLE IF NOT EXISTS furniture_buckets (
    bucket    TEXT PRIMARY KEY,
    count     INTEGER DEFAULT 0,
    median    REAL,
    min_price REAL,
    max_price REAL,
    updated_at TEXT
);
"""


def init_schema() -> None:
    """Idempotent schema creation."""
    c = _conn(row_factory=False)
    c.executescript(SCHEMA)
    c.commit()


def upsert_product(row: dict[str, Any]) -> int:
    """Insert or replace a product row. Returns row id."""
    c = _conn(row_factory=False)
    now = _now()
    cur = c.execute(
        """
        INSERT INTO furniture_products
            (category_slug, room_bucket, price_usd, price_raw,
             href, href_normalized, seller, src_page_hash,
             fetched_at, ingested_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(href_normalized) DO UPDATE SET
            category_slug = excluded.category_slug,
            room_bucket   = excluded.room_bucket,
            price_usd     = excluded.price_usd,
            price_raw     = excluded.price_raw,
            seller        = COALESCE(excluded.seller, furniture_products.seller),
            src_page_hash = COALESCE(excluded.src_page_hash, furniture_products.src_page_hash)
        """,
        (
            row["category_slug"],
            row["room_bucket"],
            float(row["price_usd"]),
            row["price_raw"],
            row["href"],
            row["href_normalized"],
            row.get("seller"),
            row.get("src_page_hash"),
            row.get("fetched_at"),
            now,
        ),
    )
    c.commit()
    return cur.lastrowid or 0


def bulk_upsert(rows: Iterable[dict[str, Any]]) -> int:
    n = 0
    for r in rows:
        upsert_product(r)
        n += 1
    return n


def refresh_bucket_stats() -> None:
    """Recompute per-bucket counts + price stats."""
    c = _conn(row_factory=False)
    now = _now()
    buckets = [r[0] for r in c.execute(
        "SELECT DISTINCT room_bucket FROM furniture_products"
    ).fetchall()]
    for b in buckets:
        row = c.execute(
            """
            SELECT COUNT(*) AS n,
                   MIN(price_usd) AS lo,
                   MAX(price_usd) AS hi
            FROM furniture_products WHERE room_bucket = ?
            """,
            (b,),
        ).fetchone()
        n = row[0]
        lo = row[1]
        hi = row[2]
        if n == 0:
            continue
        # median (SQLite lacks median; pull all prices, sort in Python)
        prices = [p[0] for p in c.execute(
            "SELECT price_usd FROM furniture_products WHERE room_bucket = ? ORDER BY price_usd",
            (b,),
        ).fetchall()]
        med = prices[len(prices) // 2] if prices else None
        c.execute(
            """
            INSERT INTO furniture_buckets (bucket, count, median, min_price, max_price, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(bucket) DO UPDATE SET
                count = excluded.count,
                median = excluded.median,
                min_price = excluded.min_price,
                max_price = excluded.max_price,
                updated_at = excluded.updated_at
            """,
            (b, n, med, lo, hi, now),
        )
    c.commit()


def list_by_bucket(bucket: str | None = None) -> list[sqlite3.Row]:
    c = _conn()
    if bucket is None:
        return c.execute(
            "SELECT * FROM furniture_products ORDER BY price_usd DESC"
        ).fetchall()
    return c.execute(
        "SELECT * FROM furniture_products WHERE room_bucket = ? ORDER BY price_usd DESC",
        (bucket,),
    ).fetchall()


def list_all() -> list[sqlite3.Row]:
    return list_by_bucket(None)


def stats() -> dict[str, Any]:
    c = _conn()
    total = c.execute("SELECT COUNT(*) AS n FROM furniture_products").fetchone()["n"]
    buckets = c.execute(
        "SELECT bucket, count, median, min_price, max_price, updated_at "
        "FROM furniture_buckets ORDER BY bucket"
    ).fetchall()
    empty = c.execute(
        "SELECT category_slug FROM furniture_products WHERE 1=0"  # placeholder
    ).fetchall()
    # empty categories = ones in extract that produced 0 priced rows; the
    # caller (bin/furniture_pipeline) reads those from priced_products.json
    return {"total": total, "buckets": [dict(b) for b in buckets]}


def top_in_bucket(bucket: str, limit: int = 10) -> list[sqlite3.Row]:
    c = _conn()
    return c.execute(
        "SELECT * FROM furniture_products WHERE room_bucket = ? "
        "ORDER BY price_usd DESC LIMIT ?",
        (bucket, limit),
    ).fetchall()