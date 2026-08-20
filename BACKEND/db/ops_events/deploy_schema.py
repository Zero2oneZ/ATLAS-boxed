#!/usr/bin/env python3
"""Deploy ops_events proxy_matrix + tenant hub schema to the droplet Postgres.

Reads DATABASE_URL from environment or vault. Safe to re-run: uses IF NOT EXISTS
and ON CONFLICT upserts for seed data.

Usage:
  export DATABASE_URL="postgresql://user:pass@159.89.181.146:5432/ops_events"
  python3 BACKEND/db/ops_events/deploy_schema.py

Or from the ATLAS vault:
  DATABASE_URL=$(bin/vault get ops_events_database_url) python3 ...
"""
from __future__ import annotations
import os
import sys
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
SCHEMA = ATLAS / "BACKEND" / "db" / "ops_events" / "000_proxy_matrix_schema.sql"


def _require_env() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("ERROR: DATABASE_URL not set. Get it from the vault or droplet config.", file=sys.stderr)
        sys.exit(1)
    return url


def _apply(url: str, sql_path: Path):
    try:
        import psycopg2
    except ImportError as e:
        print(f"ERROR: psycopg2 not installed: {e}", file=sys.stderr)
        print("Install: pip install psycopg2-binary", file=sys.stderr)
        sys.exit(1)

    conn = psycopg2.connect(url)
    conn.autocommit = False
    cur = conn.cursor()
    sql = sql_path.read_text(encoding="utf-8")
    try:
        cur.execute(sql)
        conn.commit()
        print(f"OK: applied {sql_path} to {url.split('@')[-1]}")
    except Exception as e:
        conn.rollback()
        print(f"ERROR applying schema: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        cur.close()
        conn.close()


def main():
    url = _require_env()
    if not SCHEMA.exists():
        print(f"ERROR: schema not found: {SCHEMA}", file=sys.stderr)
        sys.exit(1)
    _apply(url, SCHEMA)


if __name__ == "__main__":
    main()
