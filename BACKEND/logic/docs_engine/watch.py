"""docs_engine/watch.py — read the live sources, hash them, snapshot them.

Every public docs page is a *view* over a live ATLAS source. This module reads
each source, computes a deterministic source_hash (sha256 of canonical
content), and returns a Snapshot carrying both the hash and the structured
data the face is rendered from.

Sources (per DOCS/atlas/PUBLIC_DOCS_ENGINE_2026-08-19.md):
  fleet_manifest   BACKEND/registry/fleet_manifest.json   (json file)
  genesis_chain    stores/genesis_chain.sqlite            (sqlite, read-only)
  nixflix_dags     WORKFLOWS/nixflix/dag/                 (directory of DAGs)
  novelty_corpus   stores/novelty.sqlite                  (sqlite, read-only)

The .bb content form of a doc is the canonical JSON of its snapshot data;
the .bb cid is sha256 of that canonical form. Same content -> same cid ->
no swap (that is drift.py's job to detect).

Sibling stores (genesis_chain) are loaded by file location via importlib —
BACKEND/logic has sys.path shadowing traps, so no bare `import store`.
Stdlib only. sqlite sources are opened read-only (uri mode=ro) so watching
never disturbs a live store (no -wal/-shm side effects).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

ATLAS = Path(os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS"))

# ── .bb canonical form ───────────────────────────────────────────────────────

def canonical_json(data: Any) -> str:
    """Deterministic JSON — sorted keys, no spaces. The .bb content form."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def bb_cid(data: Any) -> str:
    """The .bb content id: sha256 of the canonical content form."""
    return hashlib.sha256(canonical_json(data).encode()).hexdigest()


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ── snapshot ─────────────────────────────────────────────────────────────────

@dataclass
class Snapshot:
    slug: str                 # doc slug, e.g. "fleet_manifest"
    source_hash: str          # sha256 of the source's canonical content
    data: dict                # structured data the face is rendered from
    read_at: float = field(default_factory=time.time)
    error: Optional[str] = None

    @property
    def cid(self) -> str:
        """The .bb cid of this snapshot's content."""
        return bb_cid(self.data)


# ── source readers ───────────────────────────────────────────────────────────
# Each reader returns (content_for_hashing: bytes|str, data: dict).
# content_for_hashing must be a deterministic function of the source content.

def _read_json_file(path: Path) -> tuple[bytes, dict]:
    raw = path.read_bytes()
    doc = json.loads(raw.decode())
    services = doc.get("services", [])
    tiers: dict[str, list[str]] = {}
    for svc in services:
        tiers.setdefault(str(svc.get("tier", "?")), []).append(svc.get("name", "?"))
    for names in tiers.values():
        names.sort()
    data = {
        "kind": "fleet_manifest",
        "path": str(path),
        "generated_at": doc.get("generated_at"),
        "service_count": len(services),
        "tiers": tiers,
        "services": [
            {
                "name": s.get("name"),
                "port": s.get("port"),
                "tier": s.get("tier"),
                "kind": s.get("kind", "server"),
                "cwd": s.get("cwd"),
            }
            for s in services
        ],
    }
    return raw, data


def _open_ro(path: Path) -> sqlite3.Connection:
    """Open a sqlite db read-only via URI — never creates -wal/-shm."""
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def _sqlite_content_hash(path: Path) -> str:
    """Deterministic hash of a sqlite db's *content* (not its file bytes —
    file bytes churn on checkpoints; content is the truth the doc renders)."""
    h = hashlib.sha256()
    with _open_ro(path) as db:
        tables = [
            r[0]
            for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        ]
        for t in tables:
            cur = db.execute(f'SELECT * FROM "{t}" ORDER BY rowid')
            cols = [d[0] for d in cur.description]
            h.update(t.encode() + b"\0")
            h.update(canonical_json(cols).encode() + b"\0")
            for row in cur:
                h.update(canonical_json(dict(zip(cols, row))).encode() + b"\n")
    return h.hexdigest()


def _read_genesis_chain(path: Path) -> tuple[str, dict]:
    if not path.exists():
        return "MISSING", {"kind": "genesis_chain", "path": str(path), "present": False}

    content_hash = _sqlite_content_hash(path)
    roots = []
    total_links = checkpoints = proofs = 0
    with _open_ro(path) as db:
        db.row_factory = sqlite3.Row
        tables = {r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "chain_links" in tables:
            total_links = db.execute("SELECT COUNT(*) c FROM chain_links").fetchone()["c"]
            for row in db.execute(
                """SELECT genesis_hash g, COUNT(*) c,
                          MIN(created_at) mn, MAX(created_at) mx
                   FROM chain_links GROUP BY genesis_hash ORDER BY genesis_hash"""
            ):
                tip = db.execute(
                    """SELECT hash FROM chain_links
                       WHERE genesis_hash = ? ORDER BY id DESC LIMIT 1""",
                    (row["g"],),
                ).fetchone()
                roots.append({
                    "genesis_hash": row["g"],
                    "links": row["c"],
                    "first_at": row["mn"],
                    "last_at": row["mx"],
                    "tip": tip["hash"] if tip else None,
                    "verify": _verify_chain(db, row["g"]),
                })
        if "chain_checkpoints" in tables:
            checkpoints = db.execute("SELECT COUNT(*) c FROM chain_checkpoints").fetchone()["c"]
        if "chain_proofs" in tables:
            proofs = db.execute("SELECT COUNT(*) c FROM chain_proofs").fetchone()["c"]

    data = {
        "kind": "genesis_chain",
        "path": str(path),
        "present": True,
        "total_links": total_links,
        "checkpoints": checkpoints,
        "proofs": proofs,
        "roots": roots,
    }
    return content_hash, data


def _verify_chain(db: sqlite3.Connection, genesis_hash: str) -> dict:
    """Replay a chain: recompute each link's hash from its canonical payload
    and check prev linkage. Equivalent to genesis_chain.store.verify() —
    reimplemented stdlib-only because store.py imports `cryptography` at
    module top and the docs host may not have it. If ChainStore is loadable
    (via _chain_store_class), the engine prefers it; this is the fallback and
    the cross-check."""
    rows = db.execute(
        """SELECT hash, prev_hash, canonical_json FROM chain_links
           WHERE genesis_hash = ? ORDER BY id ASC""",
        (genesis_hash,),
    ).fetchall()
    if not rows:
        return {"ok": False, "links_verified": 0, "error": "no links"}
    prev = "0" * 64
    for i, row in enumerate(rows):
        payload = json.loads(row["canonical_json"])
        expected = hashlib.sha256(canonical_json(payload).encode()).hexdigest()
        if row["hash"] != expected:
            return {"ok": False, "links_verified": i,
                    "error": f"hash mismatch at position {i}"}
        if row["prev_hash"] != prev:
            return {"ok": False, "links_verified": i,
                    "error": f"prev_hash mismatch at position {i}"}
        prev = row["hash"]
    return {"ok": True, "links_verified": len(rows), "tip": prev, "error": None}


def _chain_store_class(db_path: str):
    """Load genesis_chain/store.py by file location (never a bare import).
    Returns ChainStore bound to db_path, or None if unloadable (e.g. the
    `cryptography` package is absent on this host)."""
    store_py = ATLAS / "BACKEND" / "logic" / "genesis_chain" / "store.py"
    if not store_py.exists():
        return None
    try:
        import sys
        spec = importlib.util.spec_from_file_location(
            "_docs_engine_genesis_chain_store", str(store_py))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod.ChainStore(db_path=str(db_path))
    except Exception:
        return None


def _read_nixflix_dags(dag_dir: Path) -> tuple[str, dict]:
    if not dag_dir.is_dir():
        return "MISSING", {"kind": "nixflix_dags", "dir": str(dag_dir),
                           "present": False, "count": 0, "dags": []}
    h = hashlib.sha256()
    dags = []
    for f in sorted(dag_dir.glob("*.json")):
        raw = f.read_bytes()
        h.update(f.name.encode() + b":" + _sha256_bytes(raw).encode() + b"\n")
        entry = {"file": f.name, "id": f.stem}
        try:
            doc = json.loads(raw.decode())
            for k, out in (("__id", "id"), ("__name", "name"), ("__kind", "kind"),
                           ("__stage", "stage"), ("__version", "version")):
                if doc.get(k) is not None:
                    entry[out] = doc[k]
        except Exception as e:
            entry["parse_error"] = str(e)
        dags.append(entry)
    data = {
        "kind": "nixflix_dags",
        "dir": str(dag_dir),
        "present": True,
        "count": len(dags),
        "dags": dags,
    }
    return h.hexdigest(), data


def _read_novelty_corpus(path: Path) -> tuple[str, dict]:
    if not path.exists():
        return "MISSING", {"kind": "novelty_corpus", "path": str(path),
                           "present": False, "works": 0}

    content_hash = _sqlite_content_hash(path)
    works = 0
    by_kind: dict[str, int] = {}
    avg_novelty = None
    recent = []
    with _open_ro(path) as db:
        db.row_factory = sqlite3.Row
        tables = {r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "works" in tables:
            works = db.execute("SELECT COUNT(*) c FROM works").fetchone()["c"]
            for row in db.execute(
                "SELECT kind, COUNT(*) c FROM works GROUP BY kind ORDER BY kind"
            ):
                by_kind[row["kind"] or "?"] = row["c"]
            avg_novelty = db.execute("SELECT AVG(novelty) a FROM works").fetchone()["a"]
            for row in db.execute(
                """SELECT work_id, kind, novelty, created_at
                   FROM works ORDER BY created_at DESC LIMIT 10"""
            ):
                recent.append(dict(row))

    data = {
        "kind": "novelty_corpus",
        "path": str(path),
        "present": True,
        "works": works,
        "by_kind": by_kind,
        "avg_novelty": avg_novelty,
        "recent": recent,
    }
    return content_hash, data


# ── source registry ──────────────────────────────────────────────────────────
# slug -> (relative path, reader). Paths are repo-relative and overridable via
# the `paths` argument of watch_all() (tests point them at tempdirs).

SOURCES: dict[str, tuple[str, Callable[[Path], tuple[Any, dict]]]] = {
    "fleet_manifest": ("BACKEND/registry/fleet_manifest.json", _read_json_file),
    "genesis_chain": ("stores/genesis_chain.sqlite", _read_genesis_chain),
    "nixflix_dags": ("WORKFLOWS/nixflix/dag", _read_nixflix_dags),
    "novelty_corpus": ("stores/novelty.sqlite", _read_novelty_corpus),
}


def watch(slug: str, path: Optional[Path] = None) -> Snapshot:
    """Read one source and return its Snapshot (hash + data)."""
    if slug not in SOURCES:
        raise KeyError(f"unknown source slug: {slug}")
    rel, reader = SOURCES[slug]
    p = path or (ATLAS / rel)
    try:
        content, data = reader(p)
        if isinstance(content, bytes):
            source_hash = _sha256_bytes(content)
        elif content == "MISSING":
            source_hash = _sha256_bytes(b"")
        else:
            source_hash = content  # reader already computed a content hash
        return Snapshot(slug=slug, source_hash=source_hash, data=data)
    except Exception as e:
        return Snapshot(slug=slug, source_hash=_sha256_bytes(b"ERROR"),
                        data={"kind": slug, "present": False},
                        error=str(e))


def watch_all(paths: Optional[dict[str, Path]] = None) -> dict[str, Snapshot]:
    """Read every registered source. `paths` overrides repo defaults (tests)."""
    out = {}
    for slug in SOURCES:
        p = paths.get(slug) if paths else None
        out[slug] = watch(slug, p)
    return out
