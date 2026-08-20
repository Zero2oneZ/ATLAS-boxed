"""cursor_lens.monitor — lightweight browser DOM monitoring for data ingestion.

Watches a selector/region and emits cursor_lens stream records when the DOM text
or child count changes.  Designed for the Tier-2 "monitor" target in the mouse
hotbox.  On the backend we poll via the tab_views IPC channel (dom:grab); in
the overlay we can also inject a tiny observer that POSTs back.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import threading
from typing import Any

ATLAS = "/data/Projects/ATLAS"
STREAM = os.path.join(ATLAS, "streams", "cursor_lens.jsonl")
WATCH_STORE = os.path.join(ATLAS, "stores", "cursor_lens_watches.json")

_watches: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


def _now() -> float:
    return time.time()


def _cid(*parts: Any) -> str:
    s = "|".join(str(p) for p in parts)
    return hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()[:16]


def _stream_append(rec: dict) -> None:
    try:
        os.makedirs(os.path.dirname(STREAM), exist_ok=True)
        with open(STREAM, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _load_watches() -> dict[str, Any]:
    try:
        if os.path.isfile(WATCH_STORE):
            with open(WATCH_STORE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def _save_watches(data: dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(WATCH_STORE), exist_ok=True)
        with open(WATCH_STORE, "w", encoding="utf-8") as f:
            json.dump(data, f, default=str, ensure_ascii=False)
    except Exception:
        pass


def watch(
    selector: str | None,
    tenant: str = "main",
    case_id: str | None = None,
    url: str = "",
    target: dict | None = None,
    mode: str = "dom",
) -> dict:
    """Register a watch on a selector/region.  Returns watch_id."""
    watch_id = _cid("watch", _now(), selector or "", url, tenant)
    rec = {
        "id": watch_id,
        "ts": _now(),
        "kind": "watch",
        "tenant": tenant,
        "case_id": case_id,
        "selector": selector or "",
        "url": url,
        "mode": mode,
        "target": target,
        "active": True,
    }
    with _lock:
        store = _load_watches()
        store[watch_id] = rec
        _save_watches(store)
        _watches[watch_id] = rec
    _stream_append(rec)
    return {"ok": True, "watch_id": watch_id, "watch": rec}


def unwatch(watch_id: str) -> dict:
    """Stop a watch."""
    with _lock:
        store = _load_watches()
        rec = store.pop(watch_id, None)
        _watches.pop(watch_id, None)
        _save_watches(store)
    if rec:
        rec["active"] = False
        rec["ts"] = _now()
        _stream_append(rec)
    return {"ok": True, "removed": rec is not None, "watch_id": watch_id}


def list_watches(tenant: str | None = None) -> dict:
    """Return active watches, optionally filtered by tenant."""
    store = _load_watches()
    items = [w for w in store.values() if w.get("active")]
    if tenant:
        items = [w for w in items if w.get("tenant") == tenant]
    return {"ok": True, "count": len(items), "watches": items}


def ingest_change(watch_id: str, snapshot: dict) -> dict:
    """Called by the overlay/native bridge when a watched region changes."""
    with _lock:
        store = _load_watches()
        rec = store.get(watch_id)
        if not rec or not rec.get("active"):
            return {"ok": False, "error": "watch not active"}
    change = {
        "ts": _now(),
        "kind": "monitor_change",
        "tenant": rec.get("tenant", "main"),
        "case_id": rec.get("case_id"),
        "watch_id": watch_id,
        "selector": rec.get("selector"),
        "url": rec.get("url"),
        "snapshot": snapshot,
    }
    _stream_append(change)
    return {"ok": True, "change": change}
