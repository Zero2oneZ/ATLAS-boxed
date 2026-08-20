#!/usr/bin/env python3
"""Sync r0/proxy_matrix_registry.json into the droplet ops_events Postgres tables.

This keeps the JSON file (local source of truth for proxy_matrix) and the droplet
DB in sync. Safe to re-run: uses ON CONFLICT upserts.

Usage:
  export DATABASE_URL="postgresql://user:pass@159.89.181.146:5432/ops_events"
  python3 BACKEND/db/ops_events/sync_registry_to_db.py
"""
from __future__ import annotations
import json
import os
import sys
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
REGISTRY = ATLAS / "r0" / "proxy_matrix_registry.json"


def _require_env() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("ERROR: DATABASE_URL not set.", file=sys.stderr)
        sys.exit(1)
    return url


def _upsert_backends(cur, backends: list[dict]):
    for be in backends:
        cur.execute(
            """
            INSERT INTO proxy_matrix_backends (name, target, paths, description, required, added_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, NOW(), NOW())
            ON CONFLICT (name) DO UPDATE SET
                target = EXCLUDED.target,
                paths = EXCLUDED.paths,
                description = EXCLUDED.description,
                required = EXCLUDED.required,
                updated_at = NOW()
            """,
            (be["name"], be["target"], be.get("paths", []), be.get("description", ""), be.get("required", False))
        )


def _upsert_domains(cur, domains: list[dict]):
    for dm in domains:
        cur.execute(
            """
            INSERT INTO proxy_matrix_domains (domain, path, backend, hub, role, notes, added_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, NOW(), NOW())
            ON CONFLICT (domain, path) DO UPDATE SET
                backend = EXCLUDED.backend,
                hub = EXCLUDED.hub,
                role = EXCLUDED.role,
                notes = EXCLUDED.notes,
                updated_at = NOW()
            """,
            (dm["domain"], dm.get("path", "/"), dm["backend"], dm["hub"], dm.get("role", ""), dm.get("notes", ""))
        )


def _upsert_hubs(cur, domains: list[dict]):
    seen = set()
    for dm in domains:
        hub = dm["hub"]
        if hub in seen:
            continue
        seen.add(hub)
        cur.execute(
            """
            INSERT INTO tenant_hubs (slug, name, domain, role, description, status, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, 'active', NOW(), NOW())
            ON CONFLICT (slug) DO UPDATE SET
                name = EXCLUDED.name,
                domain = EXCLUDED.domain,
                role = EXCLUDED.role,
                description = EXCLUDED.description,
                updated_at = NOW()
            """,
            (hub, f"{hub} hub", dm["domain"], dm.get("role", ""), dm.get("notes", ""))
        )


def main():
    url = _require_env()
    try:
        import psycopg2
    except ImportError:
        print("ERROR: psycopg2 not installed. pip install psycopg2-binary", file=sys.stderr)
        sys.exit(1)

    if not REGISTRY.exists():
        print(f"ERROR: registry not found: {REGISTRY}", file=sys.stderr)
        sys.exit(1)

    reg = json.loads(REGISTRY.read_text())
    backends = reg.get("backends", [])
    domains = reg.get("domains", [])

    conn = psycopg2.connect(url)
    conn.autocommit = False
    cur = conn.cursor()
    try:
        _upsert_backends(cur, backends)
        _upsert_hubs(cur, domains)
        _upsert_domains(cur, domains)
        conn.commit()
        print(f"OK: synced {len(backends)} backends, {len(domains)} domains to {url.split('@')[-1]}")
    except Exception as e:
        conn.rollback()
        print(f"ERROR syncing registry: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    main()
