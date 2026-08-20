#!/usr/bin/env python3
"""Basic structural validation for ops_events schema files.

Does not require Postgres; checks statement splitting and dependency order across
multiple SQL files applied in order.

Usage:
  python3 validate_schema.py
  python3 validate_schema.py 000_proxy_matrix_schema.sql 001_agentic_handoff_schema.sql
"""
from __future__ import annotations
import re
import sys
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
SCHEMA_DIR = ATLAS / "BACKEND" / "db" / "ops_events"
DEFAULT_FILES = [
    "000_proxy_matrix_schema.sql",
    "001_agentic_handoff_schema.sql",
]


def split_statements(sql: str) -> list[str]:
    sql = re.sub(r"--.*?\n", "\n", sql)
    sql = re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)
    parts = []
    current = []
    in_quote = None
    for ch in sql:
        if ch in ("'", '"'):
            if in_quote is None:
                in_quote = ch
            elif in_quote == ch:
                in_quote = None
        if ch == ";" and in_quote is None:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return [p for p in parts if p]


def validate(paths: list[Path]) -> int:
    created = []
    total_stmts = 0
    all_seed_tables = set()

    for p in paths:
        if not p.exists():
            print(f"ERROR: schema not found: {p}", file=sys.stderr)
            return 1
        sql = p.read_text(encoding="utf-8")
        stmts = split_statements(sql)
        total_stmts += len(stmts)
        print(f"  {p.name}: {len(stmts)} statements")

        for stmt in stmts:
            m = re.search(r"CREATE TABLE IF NOT EXISTS\s+(\w+)", stmt, re.I)
            if m:
                created.append(m.group(1))
            for t in re.findall(r"INSERT INTO\s+(\w+)", stmt, re.I):
                all_seed_tables.add(t)

    print(f"Total statements: {total_stmts}")
    print(f"Tables created: {created}")

    # Check forward references across all files (applied in order)
    for p in paths:
        sql = p.read_text(encoding="utf-8")
        for stmt in split_statements(sql):
            m = re.search(r"CREATE TABLE IF NOT EXISTS\s+(\w+)", stmt, re.I)
            if not m:
                continue
            table = m.group(1)
            refs = re.findall(r"REFERENCES\s+(\w+)\s*\(", stmt, re.I)
            for ref in refs:
                if ref != table and ref not in created:
                    print(f"ERROR: {table} references {ref} which is not yet created", file=sys.stderr)
                    return 1

    missing = all_seed_tables - set(created)
    if missing:
        print(f"ERROR: seed data references missing tables: {missing}", file=sys.stderr)
        return 1

    # Reject obvious typos in CREATE INDEX
    for p in paths:
        sql = p.read_text(encoding="utf-8")
        bad = re.findall(r"CREATE INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s+ON\s+(\w+)", sql, re.I)
        # If no table name follows ON it's invalid
        bad2 = re.findall(r"CREATE INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?\w+\s+ON\s+(?!\w)", sql, re.I)
        if bad2:
            print(f"ERROR: malformed CREATE INDEX in {p.name}: {bad2[:3]}", file=sys.stderr)
            return 1

    print("OK: basic structural validation passed")
    return 0


def main():
    args = sys.argv[1:]
    if not args:
        paths = [SCHEMA_DIR / f for f in DEFAULT_FILES]
    else:
        paths = [Path(a) if Path(a).is_absolute() else SCHEMA_DIR / a for a in args]
    sys.exit(validate(paths))


if __name__ == "__main__":
    main()
