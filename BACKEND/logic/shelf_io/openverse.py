"""shelf_io.openverse — image search for the right-rail shelf (2026-08-18).

Backend: Wikimedia Commons API (no key, no login wall, license metadata per
image — legally clean feedstock for a commerce pipeline). The module name and
search() contract predate the backend swap: Openverse gated its API behind
registration (401s from 2026); Pinterest runs in shell mode (the logged-in
browser session) as the personalized upgrade path.

Every item: {id, image_url (thumb), full_url, title, link, license, creator}.
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request

API = "https://commons.wikimedia.org/w/api.php"
UA = "ATLAS-nixstring-shelf/1.0 (contact: tom@zero2onez.io)"


def search(query: str, limit: int = 24) -> dict:
    query = (query or "").strip()
    if not query:
        return {"ok": False, "error": "query required"}
    params = {
        "action": "query", "format": "json",
        "generator": "search", "gsrsearch": f"filetype:bitmap {query}",
        "gsrnamespace": "6", "gsrlimit": str(min(limit, 40)),
        "prop": "imageinfo", "iiprop": "url|size|extmetadata",
        "iiurlwidth": "400",
    }
    try:
        req = urllib.request.Request(API + "?" + urllib.parse.urlencode(params),
                                     headers={"User-Agent": UA, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read().decode())
        items = []
        pages = (d.get("query") or {}).get("pages") or {}
        for p in pages.values():
            ii = (p.get("imageinfo") or [{}])[0]
            if not ii.get("url"):
                continue
            meta = ii.get("extmetadata") or {}
            license_short = (meta.get("LicenseShortName") or {}).get("value") or ""
            artist = (meta.get("Artist") or {}).get("value") or ""
            import re as _re
            artist = _re.sub(r"<[^>]+>", "", artist)[:60]
            items.append({
                "id": str(p.get("pageid")),
                "image_url": ii.get("thumburl") or ii["url"],
                "full_url": ii["url"],
                "title": (p.get("title") or "").replace("File:", "")[:140],
                "link": ii.get("descriptionurl") or "",
                "license": license_short,
                "creator": artist,
            })
        return {"ok": True, "items": items, "via": "wikimedia-commons"}
    except Exception as e:
        return {"ok": False, "error": str(e)}
