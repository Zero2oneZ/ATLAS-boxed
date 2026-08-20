"""cursor_lens.session — the twin session: a replayable visual mouse context.

Every meaningful cursor event (stack sample, menu open, executed edge) is appended
to streams/cursor_lens_session.jsonl.  The session is the ground truth for what
the mouse saw, what it could do, and what it did — enough to recreate a capture
or label a compositing node later.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any

ATLAS = "/data/Projects/ATLAS"
STREAM = os.path.join(ATLAS, "streams", "cursor_lens_session.jsonl")


def _now() -> float:
    return time.time()


def _frame_id(ts: float, cx: float, cy: float, url: str) -> str:
    s = f"{ts:.3f}|{cx}|{cy}|{url}"
    return hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()[:16]


def _stream_append(rec: dict) -> None:
    try:
        os.makedirs(os.path.dirname(STREAM), exist_ok=True)
        with open(STREAM, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")
    except Exception:
        pass


def append_frame(
    tenant: str,
    case_id: str | None,
    cx: float,
    cy: float,
    stack: list[dict],
    url: str,
    active_edge: dict | None = None,
    action: dict | None = None,
    edit: dict | None = None,
) -> dict:
    """Record one visual-context frame into the twin session."""
    ts = _now()
    rec: dict[str, Any] = {
        "ts": ts,
        "frame_id": _frame_id(ts, cx, cy, url),
        "kind": "frame",
        "tenant": tenant,
        "case_id": case_id,
        "cx": cx,
        "cy": cy,
        "page": url,
        "stack": stack,
        "stack_depth": len(stack),
    }
    if active_edge:
        rec["active_edge"] = {k: active_edge.get(k) for k in ("key", "label", "verb", "describe") if k in active_edge}
    if action:
        rec["action"] = action
    if edit:
        rec["edit"] = edit
    _stream_append(rec)
    resp = {"ok": True, "frame_id": rec["frame_id"], "stream": STREAM}
    if action:
        resp["action"] = action
    return resp


def append_action(
    tenant: str,
    case_id: str | None,
    cx: float,
    cy: float,
    stack: list[dict],
    url: str,
    edge: dict,
    payload: dict | None = None,
) -> dict:
    """Record an executed action (an edge that became real)."""
    return append_frame(
        tenant=tenant,
        case_id=case_id,
        cx=cx,
        cy=cy,
        stack=stack,
        url=url,
        active_edge=edge,
        action={
            "verb": edge.get("verb"),
            "key": edge.get("key"),
            "payload": payload or {},
        },
    )


def recent(limit: int = 30, tenant: str | None = None) -> list[dict]:
    if not os.path.isfile(STREAM):
        return []
    rows: list[dict] = []
    try:
        with open(STREAM, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if tenant and row.get("tenant") != tenant:
                    continue
                rows.append(row)
    except Exception:
        pass
    return rows[-limit:][::-1]


def by_selector(selector: str, limit: int = 20, tenant: str | None = None) -> list[dict]:
    """Return frames whose captured stack contains the given selector."""
    if not selector:
        return []
    rows = recent(limit * 4, tenant=tenant)
    hits = []
    for r in rows:
        stack = r.get("stack") or []
        if any(selector in (item.get("selector") or "") for item in stack):
            hits.append(r)
            if len(hits) >= limit:
                break
    return hits


def latest_frame(tenant: str = "main") -> dict | None:
    for r in recent(limit=1, tenant=tenant):
        return r
    return None
