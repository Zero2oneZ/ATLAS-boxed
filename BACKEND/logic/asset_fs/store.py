"""asset_fs.store — the per-user asset filesystem (2026-08-18).

Every user's creations live under users/<uid>/assets/<app>/ on disk, indexed
in stores/asset_library.sqlite with owner + lineage + layers. This is the
retention layer of THE BAZAAR (Book IX): uploads, generations, cuts, clips —
nothing dies in RAM, everything compounds in the user's library.

Columns added to the flat assets table (id, url, category, tags, caption,
status, ts): owner_id, parent_id (lineage), app, kind, layers (json), source
(generated | clipped | uploaded | shelf), path (on-disk location when copied).
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
import uuid
from pathlib import Path

ATLAS = Path(os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS"))
DB_PATH = ATLAS / "stores" / "asset_library.sqlite"
USERS_ROOT = ATLAS / "users"

APPS = ("media", "voices", "products", "profile", "clips")
SOURCES = ("generated", "clipped", "uploaded", "shelf", "imported")


def _conn():
    return sqlite3.connect(str(DB_PATH))


def _ensure_columns(db):
    cols = {r[1] for r in db.execute("PRAGMA table_info(assets)").fetchall()}
    new_cols = {
        "owner_id": "TEXT",
        "parent_id": "TEXT",
        "app": "TEXT",
        "kind": "TEXT",
        "layers": "TEXT",
        "source": "TEXT",
        "path": "TEXT",
    }
    for col, dtype in new_cols.items():
        if col not in cols:
            db.execute(f"ALTER TABLE assets ADD COLUMN {col} {dtype}")
    db.execute("CREATE INDEX IF NOT EXISTS idx_assets_owner ON assets(owner_id, app)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_assets_parent ON assets(parent_id)")
    db.commit()


def ensure_user_dirs(owner_id: str) -> dict:
    root = USERS_ROOT / owner_id / "assets"
    for app in APPS:
        (root / app).mkdir(parents=True, exist_ok=True)
    return {"root": str(root.relative_to(ATLAS))}


def ingest(owner_id: str, url: str | None = None, app: str = "media", kind: str = "image",
           parent_id: str | None = None, tags: list | None = None, caption: str = "",
           source: str = "generated", layers: dict | None = None,
           path: str | None = None, copy: bool = False) -> dict:
    """Register an asset. Reference by url, or copy a file into the user's dir."""
    if not owner_id:
        return {"ok": False, "error": "owner_id required"}
    if app not in APPS:
        app = "media"
    ensure_user_dirs(owner_id)

    final_path = path
    if copy:
        src_ref = path or url
        if src_ref and str(src_ref).startswith("data:"):
            # base64 blob from the client (the cutting floor's canvases)
            import base64 as _b64
            try:
                head, _, b64 = str(src_ref).partition(",")
                ext = ".png" if "png" in head else ".jpg"
                dst = USERS_ROOT / owner_id / "assets" / app / f"{int(time.time())}_{uuid.uuid4().hex[:6]}{ext}"
                dst.parent.mkdir(parents=True, exist_ok=True)
                with open(dst, "wb") as f:
                    f.write(_b64.b64decode(b64))
                final_path = str(dst.relative_to(ATLAS))
            except Exception:
                pass
        elif src_ref and str(src_ref).startswith(("http://", "https://")):
            # remote source (the shelf): download the bytes into the user's
            # library — nothing lives at someone else's CDN mercy.
            import urllib.request as _ur
            name = (str(src_ref).split("?")[0].rsplit("/", 1)[-1] or "image.png")
            dst = USERS_ROOT / owner_id / "assets" / app / f"{int(time.time())}_{name}"
            try:
                _rq = _ur.Request(str(src_ref), headers={"User-Agent": "Mozilla/5.0"})
                with _ur.urlopen(_rq, timeout=20) as rr, open(dst, "wb") as f:
                    f.write(rr.read())
                final_path = str(dst.relative_to(ATLAS))
            except Exception:
                pass
        elif src_ref:
            src = (ATLAS / str(src_ref)) if not os.path.isabs(str(src_ref)) else Path(str(src_ref))
            if src.exists():
                dst = USERS_ROOT / owner_id / "assets" / app / f"{int(time.time())}_{src.name}"
                shutil.copy2(src, dst)
                final_path = str(dst.relative_to(ATLAS))
                url = url or "/" + final_path

    aid = "asset-" + uuid.uuid4().hex[:10]
    with _conn() as db:
        _ensure_columns(db)
        db.execute(
            "INSERT INTO assets (id, url, category, tags, caption, status, ts, "
            "owner_id, parent_id, app, kind, layers, source, path) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (aid, url, kind, json.dumps(tags or []), caption, "active", int(time.time()),
             owner_id, parent_id, app, kind, json.dumps(layers or {}), source, final_path))
        db.commit()
    return {"ok": True, "asset_id": aid, "path": final_path}


def list_assets(owner_id: str | None = None, app: str | None = None, kind: str | None = None,
                q: str | None = None, limit: int = 100) -> list[dict]:
    with _conn() as db:
        _ensure_columns(db)
        db.row_factory = sqlite3.Row
        sql = "SELECT * FROM assets WHERE 1=1"
        args: list = []
        if owner_id:
            sql += " AND owner_id=?"; args.append(owner_id)
        if app:
            sql += " AND app=?"; args.append(app)
        if kind:
            sql += " AND kind=?"; args.append(kind)
        if q:
            sql += " AND (caption LIKE ? OR tags LIKE ?)"; args += [f"%{q}%", f"%{q}%"]
        sql += " ORDER BY ts DESC LIMIT ?"; args.append(limit)
        out = []
        for r in db.execute(sql, args).fetchall():
            d = dict(r)
            for k in ("tags", "layers"):
                try:
                    d[k] = json.loads(d.get(k) or ("[]" if k == "tags" else "{}"))
                except Exception:
                    pass
            out.append(d)
        return out


def get_asset(asset_id: str) -> dict | None:
    with _conn() as db:
        _ensure_columns(db)
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        for k in ("tags", "layers"):
            try:
                d[k] = json.loads(d.get(k) or "{}")
            except Exception:
                pass
        return d


def children_of(parent_id: str) -> list[dict]:
    with _conn() as db:
        _ensure_columns(db)
        db.row_factory = sqlite3.Row
        return [dict(r) for r in db.execute(
            "SELECT * FROM assets WHERE parent_id=? ORDER BY ts ASC", (parent_id,)).fetchall()]
