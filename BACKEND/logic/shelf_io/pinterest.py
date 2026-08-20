"""shelf_io.pinterest — Pinterest search for the right-rail shelf (2026-08-18).

v1 is a server-side scrape proxy (no auth, public search). Pinterest's official
API is gated behind app review; the fully-personalized route runs through the
shell's logged-in browser session (NixBrowser tab) — that is v2 and is noted
in THE BAZAAR as the owner's call.

Two fetch strategies, in order:
  1. The unofficial BaseSearchResource JSON endpoint
  2. HTML fallback: pinimg URLs lifted from the search page markup

Every result: {id, image_url, title, link}. Images on i.pinimg.com load
cross-origin in <img> tags without CORS trouble; byte-copies go through
/api/assets/ingest (which downloads remote URLs when copy:true).
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


def _get(url: str, timeout: int = 15) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _via_resource(query: str) -> list[dict]:
    data = json.dumps({"options": {"query": query, "scope": "pins", "page_size": 25},
                       "context": {}})
    url = ("https://www.pinterest.com/resource/BaseSearchResource/get/?source_url="
           + urllib.parse.quote(f"/search/pins/?q={query}")
           + "&data=" + urllib.parse.quote(data))
    raw = _get(url)
    d = json.loads(raw.decode("utf-8", errors="replace"))
    results = (d.get("resource_response") or {}).get("data", {}).get("results") or []
    out = []
    for r in results:
        imgs = (r.get("images") or {})
        img = imgs.get("orig") or imgs.get("736x") or {}
        if not img.get("url"):
            continue
        out.append({
            "id": r.get("id"),
            "image_url": img["url"],
            "title": (r.get("title") or r.get("grid_title") or "")[:140],
            "link": "https://www.pinterest.com/pin/" + str(r.get("id") or ""),
        })
    return out


def _via_html(query: str) -> list[dict]:
    url = "https://www.pinterest.com/search/pins/?q=" + urllib.parse.quote(query)
    raw = _get(url).decode("utf-8", errors="replace")
    urls = []
    for m in re.finditer(r'https://i\.pinimg\.com/736x/[a-z0-9/._-]+\.jpg', raw):
        if m.group(0) not in urls:
            urls.append(m.group(0))
    return [{"id": u.rsplit("/", 1)[-1].split(".")[0], "image_url": u,
             "title": "", "link": "https://www.pinterest.com/search/pins/?q=" + urllib.parse.quote(query)}
            for u in urls[:25]]


def search(query: str) -> dict:
    query = (query or "").strip()
    if not query:
        return {"ok": False, "error": "query required"}
    try:
        items = _via_resource(query)
        if items:
            return {"ok": True, "items": items, "via": "resource"}
    except Exception:
        pass
    try:
        items = _via_html(query)
        return {"ok": bool(items), "items": items, "via": "html"}
    except Exception as e:
        return {"ok": False, "error": str(e)}
