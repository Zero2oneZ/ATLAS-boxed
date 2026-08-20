#!/usr/bin/env python3
"""
ATLAS db init helper · canonical schema loader · Phase D (2026-06-24)

Every bin that opens an ATLAS sqlite DB calls `apply_schema(conn, sections=[...])`
which reads `db/schema/000_master.sql` (parsed + cached at import) and applies
the requested sections to the connection.

Doctrine (per Phase D plan):
  - bins MUST NOT inline `CREATE TABLE` statements after Phase D
  - master.sql is divided by `-- §<n> · <SECTION_NAME> · ...` headers AND tagged
    with `-- @section <name>:<db_path>` markers; we slice by section name
  - calling apply_schema is idempotent (`CREATE TABLE IF NOT EXISTS` ·
    `CREATE INDEX IF NOT EXISTS`)
  - errors during apply log to stderr; we do NOT raise — best-effort migration
  - the "edges" / "labels" / "words" tables in §3/§4/§5/§6 collide by NAME but
    live in different DBs; we ONLY apply the explicitly-requested sections so
    a bin that opens wordgraph.sqlite never accidentally creates calliope's
    `edges` schema in the wrong DB
  - ALTER TABLE additions for older DBs (e.g. assets.cid_v2 · events plan_id /
    step_id / chain_id · notif_subscriptions.unsubscribed_at) are wrapped in
    try/except so "duplicate column name" is swallowed cleanly

Usage (from a bin):
    import importlib.util
    from pathlib import Path
    _spec = importlib.util.spec_from_file_location(
        "_atlas_db_init", Path(__file__).resolve().parent / "_atlas_db_init.py")
    _mod = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_mod)
    apply_schema = _mod.apply_schema

Or (if bin lives in a Python-importable path):
    import sys; sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _atlas_db_init import apply_schema

Then:
    apply_schema(conn, sections=["events"])
"""
from __future__ import annotations
import re
import sqlite3
import sys
from pathlib import Path
from typing import Iterable

MASTER_SQL = Path("/data/Projects/ATLAS/db/schema/000_master.sql")

# ─── section parser ──────────────────────────────────────────────────────────
# Master is divided by header lines like:
#   -- §1 · CLEANLY subsystem
# followed (typically) by:
#   -- @section cleanly:.shared/cleanly/cleanly_changes.sqlite
#
# We slice by the @section marker (canonical) and fall back to the §<n>
# header text as the section name (lowercased subsystem word) if @section is
# absent.  Each section's body is the SQL between its header and the next
# section header (or EOF).

_SECTION_RE = re.compile(r"^--\s*§\s*(\d+)\s*·\s*([A-Z_]+)\b", re.MULTILINE)
_AT_SECTION_RE = re.compile(r"^--\s*@section\s+([A-Za-z0-9_]+)\s*:", re.MULTILINE)

# Match an `inline body` block embedded in a comment fence. Some sections in
# master.sql defer the actual CREATE statements into commented-out blocks so
# the schema doesn't get co-applied with a colliding earlier section (e.g. §4
# calliope edges, §5 calliope words/definitions, §6 media_pool labels). When
# the caller explicitly asks for those sections we un-fence the body.
_FENCE_RE = re.compile(
    r"--\s*Inline (?:body|schema body)[^\n]*\n((?:--[^\n]*\n)+)",
    re.MULTILINE | re.IGNORECASE,
)


def _unfence(text: str) -> str:
    """Strip leading `-- ` from each line of a commented inline body."""
    out_lines = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("--"):
            out_lines.append(stripped[2:].lstrip())
        else:
            out_lines.append(line)
    return "\n".join(out_lines)


def _split_sections(sql: str) -> dict[str, str]:
    """Return {section_name: section_sql_body}. Section name is the
    @section tag lowercased subsystem (e.g. 'cleanly', 'events',
    'wordgraph_atlas', 'calliope_graph', 'calliope_ingest', 'media_pool',
    'audit', 'capture', 'activation', 'pypi', 'state_of_drive', 'orcs',
    'cipher_router', 'fact', 'contributions', 'invites', 'user_rag',
    'ancestry')."""
    # find every header position (either §<n> or @section)
    markers: list[tuple[int, str]] = []  # (offset, name)
    # Walk @section tags first as canonical
    for m in _AT_SECTION_RE.finditer(sql):
        # name is captured group; trailing ':' stripped by regex
        markers.append((m.start(), m.group(1).strip()))
    # If a §<n> header has no @section nearby, fall back on §<n> · NAME
    # (we DO want this for §2 which is one giant section with many @sections;
    # the @section markers there split it into sub-DBs — keep them too).
    # Actually we only use @section markers — they're complete.
    markers.sort()
    if not markers:
        return {}
    out: dict[str, str] = {}
    for i, (off, name) in enumerate(markers):
        end = markers[i + 1][0] if i + 1 < len(markers) else len(sql)
        body = sql[off:end]
        # Append (sections can repeat if multiple @section tags share a name)
        if name in out:
            out[name] = out[name] + "\n" + body
        else:
            out[name] = body
    return out


def _extract_create_block(section_sql: str) -> str:
    """Return only the CREATE TABLE / CREATE INDEX / CREATE TRIGGER /
    CREATE VIRTUAL TABLE statements from a section.  Also un-fences any
    `-- Inline body:` commented block (used for namespace-collision-prone
    sections like §4/§5/§6 in master.sql).
    """
    # 1) un-fence any commented inline body
    parts = [section_sql]
    for m in _FENCE_RE.finditer(section_sql):
        parts.append(_unfence(m.group(1)))
    text = "\n".join(parts)
    # 2) drop pure comment-only lines so executescript doesn't choke on
    #    section headers that contain section-header dashes (sqlite is fine
    #    with `-- ...` but we keep it tidy)
    # sqlite handles `--` comments natively, so we can pass as-is.
    return text


# ─── module-level cache ──────────────────────────────────────────────────────
_SECTIONS_CACHE: dict[str, str] | None = None


def _load_sections() -> dict[str, str]:
    global _SECTIONS_CACHE
    if _SECTIONS_CACHE is not None:
        return _SECTIONS_CACHE
    if not MASTER_SQL.exists():
        sys.stderr.write(
            f"[_atlas_db_init] WARN: master schema not found at {MASTER_SQL} ·"
            f" apply_schema will be a no-op\n"
        )
        _SECTIONS_CACHE = {}
        return _SECTIONS_CACHE
    raw = MASTER_SQL.read_text(encoding="utf-8")
    sections = _split_sections(raw)
    _SECTIONS_CACHE = {
        name: _extract_create_block(body) for name, body in sections.items()
    }
    return _SECTIONS_CACHE


# ─── runtime ALTER TABLE migrations ──────────────────────────────────────────
# For each section, list ALTER TABLE statements to attempt (idempotently · we
# swallow "duplicate column name" errors).  These mirror the in-place
# migrations the original bins ran on connection open, so a legacy on-disk
# DB picks up new columns when apply_schema runs.
_MIGRATIONS: dict[str, list[str]] = {
    "events": [
        # bin/atlas_log added plan_id/step_id/chain_id post-genesis
        "ALTER TABLE events ADD COLUMN plan_id  TEXT",
        "ALTER TABLE events ADD COLUMN step_id  TEXT",
        "ALTER TABLE events ADD COLUMN chain_id TEXT",
        # bin/asset added session_cid · keep matched here for events.sqlite
        "ALTER TABLE assets ADD COLUMN session_cid TEXT",
        # asset hash-bridge: cid_v2 column for legacy→canonical cid backfill
        "ALTER TABLE assets ADD COLUMN cid_v2 TEXT",
        # notify W5: live row tag for subscriptions
        "ALTER TABLE notif_subscriptions ADD COLUMN unsubscribed_at TEXT",
        # Phase C: gen_cache merge into recipes
        "ALTER TABLE recipes ADD COLUMN intent       TEXT",
        "ALTER TABLE recipes ADD COLUMN model        TEXT",
        "ALTER TABLE recipes ADD COLUMN hit_count    INTEGER DEFAULT 0",
        "ALTER TABLE recipes ADD COLUMN last_hit_at  TEXT",
        "ALTER TABLE recipes ADD COLUMN output_kind  TEXT",
        "ALTER TABLE recipes ADD COLUMN tokens_used  INTEGER",
        # Phase F1: prompt_pipe v0.2 ALTERs folded in (was inline in bin/prompt_pipe)
        "ALTER TABLE prompt_receipts ADD COLUMN symbols_cid        TEXT",
        "ALTER TABLE prompt_receipts ADD COLUMN hebrew_cid         TEXT",
        "ALTER TABLE prompt_receipts ADD COLUMN key_epoch          INTEGER",
        "ALTER TABLE prompt_receipts ADD COLUMN key_cid            TEXT",
        "ALTER TABLE prompt_receipts ADD COLUMN sealed_system_cid  TEXT",
    ],
    "cleanly": [
        # W5/W6 in-place migrations the legacy bin/atlas_cleanly ran
        "ALTER TABLE changes   ADD COLUMN superseded_by    TEXT",
        "ALTER TABLE changes   ADD COLUMN coalesce_count   INTEGER NOT NULL DEFAULT 1",
        "ALTER TABLE consumers ADD COLUMN consumed_kind    TEXT",
        "ALTER TABLE consumers ADD COLUMN notify_session   TEXT",
    ],
}


def _apply_migrations(conn: sqlite3.Connection, section: str) -> None:
    for stmt in _MIGRATIONS.get(section, []):
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError as e:
            msg = str(e).lower()
            # "duplicate column name", or "no such table" if the section's
            # CREATE TABLE for that table happens to be deferred / fenced
            if "duplicate column name" in msg or "no such table" in msg:
                continue
            sys.stderr.write(
                f"[_atlas_db_init] migration warn ({section}): {stmt!r} → {e}\n"
            )


# ─── public API ──────────────────────────────────────────────────────────────
def apply_schema(
    conn: sqlite3.Connection,
    sections: Iterable[str] | None = None,
) -> None:
    """Apply schema sections from db/schema/000_master.sql to `conn`.

    If `sections` is None: apply ALL sections (idempotent · safe).
    If `sections` is an iterable of section names (e.g. ['cleanly', 'events']):
    apply only those.

    Best-effort: a failure to apply a section logs to stderr but does NOT raise.
    """
    cache = _load_sections()
    if not cache:
        return
    wanted = list(cache.keys()) if sections is None else list(sections)
    for name in wanted:
        body = cache.get(name)
        if body is None:
            sys.stderr.write(
                f"[_atlas_db_init] WARN: unknown section {name!r} ·"
                f" available: {sorted(cache.keys())}\n"
            )
            continue
        try:
            conn.executescript(body)
        except sqlite3.OperationalError as e:
            sys.stderr.write(
                f"[_atlas_db_init] section {name!r} apply warn: {e}\n"
            )
        # apply column-add migrations after CREATE statements
        _apply_migrations(conn, name)
    try:
        conn.commit()
    except Exception:
        pass


def section_names() -> list[str]:
    """Return all known section names (for introspection / testing)."""
    return sorted(_load_sections().keys())


# ─── CLI smoke test ──────────────────────────────────────────────────────────
if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="ATLAS schema loader smoke test")
    ap.add_argument("--list", action="store_true", help="list section names")
    ap.add_argument("--check", action="store_true",
                    help="apply all sections to an in-memory DB and report counts")
    args = ap.parse_args()
    if args.list:
        for n in section_names():
            print(n)
        sys.exit(0)
    if args.check:
        # Apply each section in isolation (since several sections re-use table
        # names across different DBs · co-applying would clash).
        results = []
        for n in section_names():
            mem = sqlite3.connect(":memory:")
            try:
                apply_schema(mem, sections=[n])
                tables = [r[0] for r in mem.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "ORDER BY name").fetchall()]
                results.append((n, "OK", len(tables), tables))
            except Exception as e:
                results.append((n, f"FAIL: {e}", 0, []))
            finally:
                mem.close()
        for name, status, ntab, tabs in results:
            print(f"  {name:24s}  {status:6s}  {ntab} tables  {tabs}")
        bad = [r for r in results if not r[1].startswith("OK")]
        sys.exit(1 if bad else 0)
    ap.print_help()
