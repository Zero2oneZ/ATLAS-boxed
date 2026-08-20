"""cursor_lens.organizer — background clustering + reorganization.

Lightweight: runs as a thread, reorders captures by tag/page/recency, and
emits events through the ATLAS event spine (imported lazily so it can be
called from server.py)."""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Any

import history as _history

ATLAS = "/data/Projects/ATLAS"
CLUSTER_STORE = os.path.join(ATLAS, "stores", "cursor_lens_clusters.json")
_lock = threading.Lock()
_last_run = 0


def _emit(t: str, payload: dict):
    """Best-effort emit to the ATLAS event spine if server.py is running."""
    try:
        import sys
        p = os.path.join(ATLAS, "bin")
        if p not in sys.path:
            sys.path.insert(0, p)
        import server
        if hasattr(server, "_emit"):
            server._emit(t, payload)
    except Exception:
        pass


def _page_host(page: str) -> str:
    try:
        from urllib.parse import urlparse
        return (urlparse(page or "").netloc or page or "unknown").strip()
    except Exception:
        return page or "unknown"


def _label_bucket(label: str) -> str:
    """Crude noun-phrase bucket for grouping captures by label/topic."""
    if not label:
        return "uncategorized"
    head = label.strip().split(".")[0].split(":")[0]
    words = head.split()
    if len(words) <= 2:
        return head.lower()[:40] or "uncategorized"
    # take first content words, skip leading articles
    skip = {"a", "an", "the", "this", "that", "some"}
    keep = [w for w in words[:4] if w.lower() not in skip]
    return " ".join(keep).lower()[:40] or "uncategorized"


def rich_clusters(tenant: str | None = None) -> dict[str, Any]:
    """Return multi-axis grouping of cursor captures for the Graphics Board rail.

    Axes: by_tag_page (existing), by_label, by_page, by_verb, by_time (today/this session).
    """
    rows = _history._iter_stream(tenant)
    by_tag_page: dict[str, list[dict]] = {}
    by_label: dict[str, list[dict]] = {}
    by_page: dict[str, list[dict]] = {}
    by_verb: dict[str, list[dict]] = {}
    today = []
    now = time.time()
    for r in rows:
        tags = r.get("tags") or ["misc"]
        page = r.get("page") or "unknown"
        tag_key = f"{tags[0]}:{page}"
        by_tag_page.setdefault(tag_key, []).append(r)

        host = _page_host(page)
        by_page.setdefault(host, []).append(r)

        # derive a meaningful label; avoid vision-failure placeholders.
        _bad_substrings = ("no screenshot", "insufficient visual", "insufficient context", "no actionable", "no identifiable", "unable to", "i cannot", "no visual context", "no visual information", "coordinates are", "negative y", "screen region is above", "off-screen", "offscreen", "no clear actionable", "cannot determine", "cannot analyze", "no sensible action", "no ui element", "no valid screen region", "no visible ui", "above viewport", "off-screen above", "coordinates y=", "region is above", "region is off-screen")
        label = ""
        if r.get("tool"):
            label = f"{r.get('tool')}→{r.get('target') or 'target'}"
        elif r.get("verb"):
            label = r.get("verb")
        else:
            raw = r.get("describe") or r.get("region_summary") or ""
            raw_lower = raw.lower()
            if raw and not any(b in raw_lower for b in _bad_substrings):
                label = raw
        bucket = _label_bucket(label)
        by_label.setdefault(bucket, []).append(r)

        verb = (r.get("verb") or r.get("action", {}).get("verb") or "look").strip()
        by_verb.setdefault(verb, []).append(r)

        ts = r.get("ts")
        if ts and (now - (ts if isinstance(ts, (int, float)) else 0)) < 86400:
            today.append(r)

    def _summarize(name: str, items: list[dict]) -> dict:
        return {
            "count": len(items),
            "last": items[-1] if items else None,
            "items": items[-20:][::-1],
        }

    return {
        "count": len(rows),
        "today": today[-30:][::-1],
        "groups": {k: _summarize(k, v) for k, v in by_tag_page.items()},
        "by_label": {k: _summarize(k, v) for k, v in by_label.items()},
        "by_page": {k: _summarize(k, v) for k, v in by_page.items()},
        "by_verb": {k: _summarize(k, v) for k, v in by_verb.items()},
    }


def reorganize(tenant: str | None = None, force: bool = False) -> dict[str, Any]:
    """Run clustering and write the canonical cluster store. Rate-limited."""
    global _last_run
    with _lock:
        now = time.time()
        if not force and now - _last_run < 20:
            return {"ok": True, "skipped": True, "ts": now}
        _last_run = now
        c = rich_clusters(tenant)
        try:
            os.makedirs(os.path.dirname(CLUSTER_STORE), exist_ok=True)
            with open(CLUSTER_STORE, "w", encoding="utf-8") as f:
                json.dump({"ts": now, **c}, f, default=str, ensure_ascii=False)
        except Exception as e:
            return {"ok": False, "error": str(e)}
        _emit("cursor.lens.cluster", {"tenant": tenant, "count": c.get("count", 0), "groups": list((c.get("groups") or {}).keys())})
        return {"ok": True, "ts": now, **c}


def start_organizer_loop(interval: int = 30, tenant: str | None = None):
    """Start a daemon thread that re-clusters on a schedule."""
    def loop():
        while True:
            try:
                reorganize(tenant, force=False)
            except Exception:
                pass
            time.sleep(interval)
    t = threading.Thread(target=loop, daemon=True, name="cursor_lens_organizer")
    t.start()
    return t
