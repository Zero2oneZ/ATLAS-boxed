"""cursor_lens.overlay — hotbox menu geometry + action-DAG state.

The overlay is driven by the DAG: the menu shows only valid actions for what the
mouse is targeting.  It supports two rings:
  level 1: context-aware actions
  level 2: modifier stack / design primitives / output
And a vertical y-axis pullback ring for out-of-flow actions.
"""
from __future__ import annotations

import json
import math
import os
import time
from typing import Any

try:
    from . import dag
    from . import tools as _tools
except ImportError:
    import dag
    import tools as _tools

ATLAS = "/data/Projects/ATLAS"
STREAM = os.path.join(ATLAS, "streams", "cursor_lens.jsonl")

PANEL_RADIUS = 74
LEVEL2_RADIUS = 120
PULLBACK_RADIUS = 54
WEDGE_RADIUS = 19
TOOL_RADIUS = 56
TARGET_RADIUS = 110


def _now() -> float:
    return time.time()


def _stream_append(rec: dict) -> None:
    try:
        os.makedirs(os.path.dirname(STREAM), exist_ok=True)
        with open(STREAM, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _ring_spec(cx: float, cy: float, edges: list, radius: float, offset_angle: float = -math.pi / 2) -> list[dict]:
    count = len(edges) or 1
    items = []
    for i, e in enumerate(edges):
        angle = offset_angle + (2 * math.pi * i) / count
        items.append({
            "key": e["key"],
            "label": e.get("label", e["key"]),
            "icon": e.get("icon", ""),
            "color": e.get("color", "#4b9fd5"),
            "verb": e.get("verb", ""),
            "describe": e.get("describe", ""),
            "x": cx + radius * math.cos(angle),
            "y": cy + radius * math.sin(angle),
            "r": WEDGE_RADIUS,
            "angle": angle,
        })
    return items


def tool_ring_spec(cx: float, cy: float, tools: list, active_key: str) -> list[dict]:
    """Tier-1 tool ring: small hex wedges oriented around the cursor."""
    count = len(tools) or 1
    items = []
    for i, t in enumerate(tools):
        angle = -math.pi / 2 + (2 * math.pi * i) / count
        items.append({
            "key": t["key"],
            "label": t.get("label", t["key"]),
            "icon": t.get("icon", ""),
            "color": t.get("color", "#4b9fd5"),
            "active": t["key"] == active_key,
            "x": cx + TOOL_RADIUS * math.cos(angle),
            "y": cy + TOOL_RADIUS * math.sin(angle),
            "r": 16,
            "angle": angle,
        })
    return items


def target_ring_spec(cx: float, cy: float, targets: list) -> list[dict]:
    """Tier-2 target ring: action destinations for the active tool."""
    count = len(targets) or 1
    items = []
    for i, t in enumerate(targets):
        angle = -math.pi / 2 + (2 * math.pi * i) / count
        items.append({
            "key": t["key"],
            "label": t.get("label", t["key"]),
            "icon": t.get("icon", ""),
            "color": t.get("color", "#8a93a3"),
            "verb": t.get("verb", ""),
            "describe": t.get("describe", ""),
            "x": cx + TARGET_RADIUS * math.cos(angle),
            "y": cy + TARGET_RADIUS * math.sin(angle),
            "r": WEDGE_RADIUS,
            "angle": angle,
        })
    return items


def menu_spec(cx: float = 0, cy: float = 0,
              level1: list | None = None,
              level2: list | None = None,
              pullback: list | None = None,
              level: int = 1,
              tools: list | None = None,
              active_tool: dict | None = None,
              targets: list | None = None) -> dict:
    """Build the hotbox spec: center hub + active ring + optional level-2 ring
    + optional pullback ring below."""
    level1 = level1 or []
    level2 = level2 or []
    pullback = pullback or []
    active_edges = level2 if level == 2 else level1
    active_tool = active_tool or _tools.default_tool()

    spec = {
        "center": {"x": cx, "y": cy, "r": 22,
                   "label": active_tool.get("label", "more"),
                   "icon": active_tool.get("icon", "⬡"),
                   "color": active_tool.get("color", "#00ffcc"),
                   "describe": active_tool.get("describe", "")},
        "level": level,
        "level1": _ring_spec(cx, cy, level1, PANEL_RADIUS),
        "level2": _ring_spec(cx, cy, level2, LEVEL2_RADIUS),
        "pullback": _ring_spec(cx, cy + 18, pullback, PULLBACK_RADIUS, offset_angle=math.pi / 2),
        "tools": tool_ring_spec(cx, cy, tools or _tools.ring(), active_tool.get("key", "pen")),
        "targets": target_ring_spec(cx, cy, targets or []),
        "active_tool": active_tool,
    }
    return spec


def box_from_drag(x1: float, y1: float, x2: float, y2: float) -> dict:
    x = min(x1, x2); y = min(y1, y2)
    return {"x": x, "y": y, "w": abs(x2 - x1), "h": abs(y2 - y1),
            "x1": x1, "y1": y1, "x2": x2, "y2": y2}


def region_for_box(box: dict, page_url: str, tenant: str = "main", actor: str = "gui") -> dict:
    rec = {"ts": _now(), "kind": "box", "tenant": tenant, "actor": actor,
           "page": page_url, "box": box}
    _stream_append(rec)
    return rec


def latest_box(tenant: str = "main") -> dict | None:
    try:
        if os.path.isfile(STREAM):
            with open(STREAM, "r", encoding="utf-8", errors="replace") as f:
                for line in reversed(f.readlines()):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except Exception:
                        continue
                    if row.get("kind") == "box" and row.get("tenant") == tenant:
                        return row
    except Exception:
        pass
    return None


def _top_target(ctx: dict) -> dict | None:
    """Use the explicit target, or the first visible item in the provided stack."""
    if ctx.get("target"):
        return ctx["target"]
    stack = ctx.get("stack") or []
    for item in stack:
        if item.get("visible", True):
            return item
    return None


def overlay_state(ctx: dict) -> dict:
    """Full boot payload for the canvas overlay."""
    level = int(ctx.get("level", 1))
    tenant = ctx.get("tenant", "main")
    active_tool = _tools.active_tool(tenant)
    # If the caller tells us which tool is active, trust it (overlay knows the
    # live wheel state).  Otherwise fall back to the persisted active tool.
    active_key = ctx.get("active_tool") or active_tool.get("key", "pen")
    enriched_ctx = {**ctx, "target": _top_target(ctx), "active_tool": active_key}
    level1 = dag.prerealize(enriched_ctx)
    level2 = dag.prerealize_level2(enriched_ctx)
    pullback = dag.prerealize_pullback(enriched_ctx)
    targets = dag.prerealize_targets(enriched_ctx)
    cx = float(ctx.get("cx", 0))
    cy = float(ctx.get("cy", 0))
    return {
        "ok": True,
        "tenant": tenant,
        "case_id": ctx.get("case_id"),
        "level": level,
        "menu": menu_spec(cx, cy, level1, level2, pullback, level=level,
                          tools=_tools.ring(), active_tool=active_tool, targets=targets),
        "edges": level2 if level == 2 else level1,
        "pullback": pullback,
        "targets": targets,
        "active_tool": active_tool,
        "default_edge": dag.default_edge(enriched_ctx),
        "latest_box": latest_box(tenant),
        "stream": STREAM,
    }


def set_mode(mode: str, tenant: str = "main", actor: str = "gui") -> dict:
    """Back-compat alias: set the active mouse tool by key."""
    return _tools.set_tool(tenant, mode)


def cycle_mode(direction: int = 1, tenant: str = "main", actor: str = "gui") -> dict:
    """Back-compat alias: rotate the active mouse tool."""
    return _tools.rotate_tool(tenant, direction)


def set_tool(tenant: str, key: str) -> dict:
    return _tools.set_tool(tenant, key)


def rotate_tool(tenant: str, direction: int = 1) -> dict:
    return _tools.rotate_tool(tenant, direction)


def active_tool(tenant: str = "main") -> dict:
    return _tools.active_tool(tenant)
