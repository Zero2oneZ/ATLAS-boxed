"""cursor_lens.workbench — free doodles, labels, and captured DOM nodes.

The workbench plane lives above the browser content and below the AI hotbox.
It stores two kinds of marks:
  - nodes: captured targets with their full selector stack + label + edit history
  - strokes: freehand SVG paths (the "doodles stay free" layer)

State is persisted to streams/cursor_lens_workbench.jsonl so a session can be
replayed or promoted into a zNix later.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any

ATLAS = "/data/Projects/ATLAS"
STREAM = os.path.join(ATLAS, "streams", "cursor_lens_workbench.jsonl")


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


def add_node(
    tenant: str,
    case_id: str | None,
    label: str,
    stack: list[dict],
    box: dict,
    url: str,
    edit_history: list[dict] | None = None,
) -> dict:
    """Save a captured DOM target as a labeled workbench node."""
    ts = _now()
    node = {
        "id": _cid("node", ts, label, url),
        "ts": ts,
        "kind": "node",
        "tenant": tenant,
        "case_id": case_id,
        "label": label,
        "stack": stack,
        "box": box,
        "page": url,
        "edit_history": edit_history or [],
    }
    _stream_append(node)
    return {"ok": True, "node": node}


def add_stroke(
    tenant: str,
    case_id: str | None,
    path: str,
    color: str = "#00ffcc",
    width: float = 2,
) -> dict:
    """Append a freehand SVG stroke to the workbench layer."""
    ts = _now()
    stroke = {
        "id": _cid("stroke", ts, path),
        "ts": ts,
        "kind": "stroke",
        "tenant": tenant,
        "case_id": case_id,
        "path": path,
        "color": color,
        "width": width,
    }
    _stream_append(stroke)
    return {"ok": True, "stroke": stroke}


def list_items(tenant: str | None = None, limit: int = 50) -> dict:
    """Return recent nodes and strokes, optionally filtered by tenant."""
    if not os.path.isfile(STREAM):
        return {"ok": True, "nodes": [], "strokes": []}
    nodes, strokes = [], []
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
                if row.get("kind") == "node":
                    nodes.append(row)
                elif row.get("kind") == "stroke":
                    strokes.append(row)
    except Exception:
        pass
    return {"ok": True, "nodes": nodes[-limit:][::-1], "strokes": strokes[-limit:][::-1]}


def clear(tenant: str | None = None) -> dict:
    """Best-effort clear: rewrite the stream keeping only other tenants' rows."""
    if not os.path.isfile(STREAM):
        return {"ok": True, "kept": 0}
    kept = []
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
                    kept.append(row)
        with open(STREAM, "w", encoding="utf-8") as f:
            for row in kept:
                f.write(json.dumps(row, default=str, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return {"ok": True, "kept": len(kept)}
