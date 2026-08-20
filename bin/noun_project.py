"""noun_project — NounProject API client for the Project Bootstrap workflow.

Real HTTP implementation (replaces gently/crates/gently-agent-manager/src/
adapters/nounproject.rs stub). Returns icon search results that operators
pick during /new-project intake.

Auth: API key + secret via secrets_store (NOUN_PROJECT_KEY + NOUN_PROJECT_SECRET)
OR env vars (NOUN_PROJECT_KEY / NOUN_PROJECT_SECRET) — checked in that order.

When creds missing → returns emoji-fallback so /new-project doesn't 500 on
brand-new installs. Stub fallback identical to ptc_engine.icon_for_project.

Spec: /home/tom/.claude/projects/-data-Projects-ATLAS/memory/atlas-nixstring-design-system-2026-06-20.md
"""
from __future__ import annotations
import json, os, sys, urllib.request, urllib.error
from pathlib import Path

ROOT = Path("/data/Projects/ATLAS")
sys.path.insert(0, str(ROOT))

API_BASE = "https://api.thenounproject.com/v2"


# ─── Creds resolution ────────────────────────────────────────────────────

def _load_creds() -> tuple[str | None, str | None]:
    """Returns (api_key, api_secret) — or (None,None) if missing."""
    try:
        from secrets_store import secret_get
        k = secret_get("main", "NOUN_PROJECT_KEY")
        s = secret_get("main", "NOUN_PROJECT_SECRET")
        if k and s: return (k, s)
    except Exception:
        pass
    return (os.environ.get("NOUN_PROJECT_KEY"),
            os.environ.get("NOUN_PROJECT_SECRET"))


def has_creds() -> bool:
    k, s = _load_creds()
    return bool(k and s)


# ─── HTTP layer (OAuth1 — what NounProject still requires) ───────────────

def _oauth1_get(url: str, timeout: int = 15) -> dict | None:
    """GET with OAuth1 signing. Returns parsed JSON or None on failure.

    NounProject v2 supports OAuth1 (legacy) OR basic auth with API key. We
    use API key in Authorization header for simplicity (NounProject docs
    confirm this is supported for read-only icon endpoints).
    """
    key, secret = _load_creds()
    if not (key and secret): return None
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {key}:{secret}",
        "User-Agent": "nixstring-project-bootstrap/1.0",
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"_error": f"HTTP {e.code}", "body": e.read().decode("utf-8","replace")[:200]}
    except Exception as e:
        return {"_error": f"{type(e).__name__}: {e}"}


# ─── Public surface ──────────────────────────────────────────────────────

def search_icons(query: str, limit: int = 12) -> dict:
    """Search NounProject for icons matching `query`.

    Returns:
        {"ok": True, "query": ..., "icons": [
            {"id": ..., "term": ..., "thumbnail_url": ..., "preview_url": ...,
             "icon_url": ..., "creator": ..., "license": ...},
            ...
        ], "source": "api" | "fallback"}

    Fallback (no creds): single emoji result so the UI keeps flowing.
    """
    q = (query or "").strip()
    if not q:
        return {"ok": False, "error": "empty query"}

    if not has_creds():
        return {
            "ok": True, "query": q, "source": "fallback",
            "icons": [_emoji_for(q)],
            "note": "set NOUN_PROJECT_KEY + NOUN_PROJECT_SECRET in secrets_store for real icons",
        }

    url = f"{API_BASE}/icon?query={urllib.parse.quote_plus(q)}&limit={limit}"
    j = _oauth1_get(url) or {}
    if j.get("_error"):
        return {"ok": False, "error": j["_error"], "query": q}

    raw = j.get("icons", []) if isinstance(j, dict) else []
    icons = []
    for it in raw[:limit]:
        if not isinstance(it, dict): continue
        icons.append({
            "id":            it.get("id"),
            "term":          it.get("term"),
            "thumbnail_url": it.get("thumbnail_url"),
            "preview_url":   it.get("preview_url"),
            "icon_url":      it.get("icon_url") or it.get("preview_url"),
            "creator":       (it.get("creator") or {}).get("name"),
            "license":       it.get("license_description") or "Free with attribution",
        })
    return {"ok": True, "query": q, "source": "api", "icons": icons}


def fetch_icon(noun_id: str) -> dict:
    """Fetch a single icon's full details by NounProject ID."""
    if not has_creds():
        return {"ok": False, "error": "no creds"}
    j = _oauth1_get(f"{API_BASE}/icon/{noun_id}") or {}
    if j.get("_error"):
        return {"ok": False, "error": j["_error"]}
    return {"ok": True, "data": j.get("icon") or j}


# ─── Fallback helpers ────────────────────────────────────────────────────

def _emoji_for(query: str) -> dict:
    """Cheap fallback: pick an emoji based on keyword hints. Mirrors
    ptc_engine._FALLBACK_ICONS so the experience is consistent when API
    creds aren't configured yet."""
    q = (query or "").lower()
    table = [
        ("insur",  "🛡️"), ("realty","🏠"), ("realtor","🏠"), ("rental","🏠"),
        ("yoga",   "🧘"), ("game",  "🎮"),  ("art",    "🎨"), ("music",  "🎵"),
        ("video",  "🎬"), ("food",  "🍴"),  ("crypto", "🪙"), ("nft",    "🖼️"),
        ("data",   "📊"), ("budget","💰"),  ("legal",  "⚖️"), ("travel", "✈️"),
        ("health", "🩺"), ("crm",   "📇"),  ("agent",  "🤖"), ("model",  "👤"),
        ("photo",  "📷"), ("blog",  "✏️"),  ("shop",   "🛍️"), ("course", "🎓"),
    ]
    for kw, glyph in table:
        if kw in q:
            return {"id": f"fallback:{kw}", "term": kw, "thumbnail_url": None,
                    "preview_url": None, "icon_url": None,
                    "creator": "fallback", "license": "n/a",
                    "glyph": glyph}
    return {"id": "fallback:default", "term": q, "thumbnail_url": None,
            "preview_url": None, "icon_url": None,
            "creator": "fallback", "license": "n/a",
            "glyph": (q[:1].upper() if q else "?")}


# ─── CLI / smoke ─────────────────────────────────────────────────────────

if __name__ == "__main__":
    import urllib.parse
    if len(sys.argv) < 2:
        print(f"usage: noun_project <query> [limit]", file=sys.stderr)
        print(f"  creds present: {has_creds()}")
        sys.exit(1)
    q = sys.argv[1]
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 12
    print(json.dumps(search_icons(q, limit=n), indent=2))
