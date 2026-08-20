"""cursor_lens.primitives — design primitives for the AI mouse hotbox.

Unified interface to the free design APIs ATLAS already has wired:
  - Pinterest image search     → bin/media_pinterest
  - The Noun Project icons     → bin/noun_project.py
  - Google Fonts catalog       → fonts.google.com API
  - Local media_pool search    → stores/media_pool.sqlite + MEDIA/pool

All results share one shape so the overlay can render them in a search shelf
without caring which backend produced them.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

ATLAS = "/data/Projects/ATLAS"


def _run_bin(cmd: list[str], timeout: int = 30) -> dict:
    """Run an ATLAS bin script and return parsed JSON."""
    try:
        full = ["python3", f"{ATLAS}/bin/{cmd[0]}"] + cmd[1:]
        out = subprocess.run(full, capture_output=True, text=True, timeout=timeout, cwd=ATLAS)
        if out.returncode != 0 and not out.stdout.strip():
            return {"ok": False, "error": out.stderr.strip()[:200]}
        return json.loads(out.stdout.strip())
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def search_images(query: str, limit: int = 12) -> dict:
    """Pinterest-style image search."""
    return _run_bin(["media_pinterest", "search", query, "--limit", str(limit)], timeout=45)


def search_icons(query: str, limit: int = 12) -> dict:
    """The Noun Project icon search."""
    try:
        sys.path.insert(0, f"{ATLAS}/bin")
        import noun_project as np
        return np.search_icons(query, limit=limit)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def search_fonts(query: str, limit: int = 12) -> dict:
    """Google Fonts catalog search. Returns real CSS URLs so previews render."""
    try:
        # Google Fonts API v2 CSS endpoint — loadable via <link href=...>.
        css_url = f"https://fonts.googleapis.com/css2?family={urllib.request.quote(query)}:wght@400;700&display=swap"
        # Verify the family exists by asking for the CSS; non-existent families still return 200 with a fallback.
        req = urllib.request.Request(css_url, headers={"User-Agent": "ATLAS-cursor-lens/1.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            css = r.read().decode("utf-8", "replace")
        if "font-family" in css:
            return {"ok": True, "kind": "font", "query": query, "items": [
                {"kind": "font", "title": query, "url": css_url, "css": css_url, "thumb": None}
            ]}
    except Exception:
        pass
    # Offline fallback with real CSS URLs.
    fallback = [
        {"kind": "font", "title": "Inter", "url": "https://fonts.googleapis.com/css2?family=Inter:wght@400;700&display=swap", "thumb": None},
        {"kind": "font", "title": "Roboto", "url": "https://fonts.googleapis.com/css2?family=Roboto:wght@400;700&display=swap", "thumb": None},
        {"kind": "font", "title": "Open Sans", "url": "https://fonts.googleapis.com/css2?family=Open+Sans:wght@400;700&display=swap", "thumb": None},
        {"kind": "font", "title": "Lato", "url": "https://fonts.googleapis.com/css2?family=Lato:wght@400;700&display=swap", "thumb": None},
        {"kind": "font", "title": "Montserrat", "url": "https://fonts.googleapis.com/css2?family=Montserrat:wght@400;700&display=swap", "thumb": None},
        {"kind": "font", "title": "Syne", "url": "https://fonts.googleapis.com/css2?family=Syne:wght@400;700&display=swap", "thumb": None},
    ]
    return {"ok": True, "kind": "font", "query": query, "items": fallback[:limit], "source": "fallback"}


def search_local_media(query: str, limit: int = 12) -> dict:
    """Best-effort local media_pool search by filename/path matching."""
    pool = Path(ATLAS) / "MEDIA" / "pool"
    matches = []
    try:
        for p in pool.rglob("*"):
            if not p.is_file():
                continue
            if query.lower() in p.name.lower():
                matches.append({
                    "kind": "local_image",
                    "title": p.name,
                    "url": f"/media/{p.relative_to(Path(ATLAS) / 'MEDIA')}",
                    "thumb": f"/media/{p.relative_to(Path(ATLAS) / 'MEDIA')}",
                    "path": str(p),
                })
            if len(matches) >= limit:
                break
    except Exception:
        pass
    return {"ok": True, "kind": "local_media", "query": query, "items": matches}


def search(kind: str, query: str, limit: int = 12) -> dict:
    """Dispatch to the right primitive search."""
    if kind == "image":
        return search_images(query, limit)
    if kind == "icon":
        return search_icons(query, limit)
    if kind == "font":
        return search_fonts(query, limit)
    if kind == "local":
        return search_local_media(query, limit)
    if kind == "all":
        out = {"ok": True, "kind": "all", "query": query, "sections": []}
        for k in ("image", "icon", "font", "local"):
            r = search(k, query, limit // 2)
            if r.get("ok"):
                out["sections"].append({"kind": k, "items": r.get("items", r.get("icons", []))})
        return out
    return {"ok": False, "error": f"unknown kind: {kind}"}


def build_css_dict(selection: list[dict]) -> dict:
    """Turn selected primitives into a CSS/HTMX dict ready for injection."""
    fonts = [s for s in selection if s.get("kind") == "font"]
    icons = [s for s in selection if s.get("kind") == "icon"]
    images = [s for s in selection if s.get("kind") in ("image", "local_image")]
    css = {
        "fonts": [{"family": f["title"], "url": f["url"]} for f in fonts],
        "icons": [{"name": i.get("title", i.get("term", "icon")), "url": i.get("icon_url") or i.get("thumbnail_url")} for i in icons],
        "images": [{"name": img.get("title", "image"), "url": img.get("url") or img.get("image_url")} for img in images],
    }
    return {"ok": True, "css_dict": css}
