"""cursor_lens.tools — the mouse's persistent tool palette.

Tier 1 tools are per-mouse actions: they determine what left-drag / right-drag /
release do.  The active tool is persisted per tenant so the mouse feels like a
real instrument.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Any

ATLAS = "/data/Projects/ATLAS"
TOOL_STORE = os.path.join(ATLAS, "stores", "cursor_lens_tool.json")
_lock = threading.Lock()

TOOL_RING: list[dict[str, Any]] = [
    {
        "key": "pen",
        "label": "pen",
        "icon": "✎",
        "color": "#ff6b6b",
        "verb": "mouse.pen",
        "mode": "draw",
        "describe": "freehand ink / direct draw",
    },
    {
        "key": "lens",
        "label": "lens",
        "icon": "👁",
        "color": "#4b9fd5",
        "verb": "mouse.see",
        "mode": "see",
        "describe": "ask the lens what this is",
    },
    {
        "key": "nixassist",
        "label": "nixassist",
        "icon": "🤖",
        "color": "#39ff14",
        "verb": "mouse.research_nixassist",
        "describe": "push capture into NIxAssist research project",
    },
    {
        "key": "paint",
        "label": "paint",
        "icon": "▣",
        "color": "#d56b6b",
        "verb": "mouse.pen",
        "mode": "paint",
        "describe": "paint a region on the canvas",
    },
    {
        "key": "ingest",
        "label": "ingest",
        "icon": "⇣",
        "color": "#7ad57a",
        "verb": "mouse.ingest",
        "mode": "text",
        "describe": "vacuum text / dom / style from region",
    },
    {
        "key": "circle",
        "label": "circle",
        "icon": "○",
        "color": "#a67ad5",
        "verb": "mouse.pen",
        "mode": "circle",
        "describe": "draw a circle selection",
    },
    {
        "key": "brush",
        "label": "brush",
        "icon": "🖌",
        "color": "#feca57",
        "verb": "mouse.pen",
        "mode": "brush",
        "describe": "freehand brush stroke",
    },
    # ── NIxAssist research tools (2026-08-03) ──
    {
        "key": "source",
        "label": "source",
        "icon": "🔗",
        "color": "#48dbfb",
        "verb": "mouse.research",
        "mode": "source",
        "describe": "add link to bibliography",
    },
    {
        "key": "note",
        "label": "note",
        "icon": "📝",
        "color": "#7ad57a",
        "verb": "mouse.research",
        "mode": "note",
        "describe": "capture text as research note",
    },
    {
        "key": "section",
        "label": "section",
        "icon": "📄",
        "color": "#4b9fd5",
        "verb": "mouse.research",
        "mode": "section",
        "describe": "capture text as document section",
    },
    {
        "key": "snippet",
        "label": "snippet",
        "icon": "💻",
        "color": "#a67ad5",
        "verb": "mouse.research",
        "mode": "snippet",
        "describe": "save code block as snippet",
    },
    {
        "key": "todo",
        "label": "todo",
        "icon": "✅",
        "color": "#ff9f43",
        "verb": "mouse.research",
        "mode": "todo",
        "describe": "create todo from selection",
    },
    {
        "key": "graph",
        "label": "graph",
        "icon": "📈",
        "color": "#4bd5c8",
        "verb": "mouse.research",
        "mode": "graph",
        "describe": "text → mermaid graph section",
    },
    {
        "key": "infer",
        "label": "infer",
        "icon": "🧠",
        "color": "#d54b9f",
        "verb": "mouse.research",
        "mode": "infer",
        "describe": "run inference on captured text",
    },
]

# Tier-2 targets for the active tool.
_TARGET_REGISTRY: list[dict[str, Any]] = [
    {
        "key": "click",
        "label": "click",
        "icon": "🖱",
        "color": "#00d2d3",
        "verb": "mouse.command",
        "payload": {"command": "click"},
        "describe": "click the element / link",
        "tools": ["lens", "pen"],
    },
    {
        "key": "webhook",
        "label": "hook",
        "icon": "⇡",
        "color": "#d54b9f",
        "verb": "mouse.command",
        "payload": {"command": "webhook"},
        "describe": "send region to webhook",
        "tools": ["lens", "ingest", "nixassist"],
    },
    {
        "key": "database",
        "label": "db",
        "icon": "🗄",
        "color": "#54a0ff",
        "verb": "mouse.command",
        "payload": {"command": "database"},
        "describe": "save capture to database",
        "tools": ["lens", "ingest", "nixassist"],
    },
    {
        "key": "pin",
        "label": "pin",
        "icon": "📌",
        "color": "#ff9ff3",
        "verb": "mouse.command",
        "payload": {"command": "pin"},
        "describe": "pin to frontend workbench",
        "tools": ["pen", "paint", "brush", "circle"],
    },
    {
        "key": "monitor",
        "label": "watch",
        "icon": "👁",
        "color": "#ff6b6b",
        "verb": "mouse.monitor",
        "payload": {"command": "watch"},
        "describe": "monitor element for changes",
        "tools": ["lens"],
    },
    # NIxAssist targets — only shown when the nixassist tool is active.
    {
        "key": "source",
        "label": "source",
        "icon": "📚",
        "color": "#f4a300",
        "verb": "mouse.research_source",
        "describe": "add link/text to bibliography",
        "tools": ["nixassist"],
    },
    {
        "key": "note",
        "label": "note",
        "icon": "📝",
        "color": "#7ad57a",
        "verb": "mouse.research_note",
        "describe": "save text as research note",
        "tools": ["nixassist"],
    },
    {
        "key": "section",
        "label": "section",
        "icon": "📄",
        "color": "#4b9fd5",
        "verb": "mouse.research_section",
        "describe": "create section in active project",
        "tools": ["nixassist"],
    },
    {
        "key": "snippet",
        "label": "snippet",
        "icon": "💻",
        "color": "#a67ad5",
        "verb": "mouse.research_snippet",
        "describe": "save code block as snippet",
        "tools": ["nixassist"],
    },
    {
        "key": "todo",
        "label": "todo",
        "icon": "☑",
        "color": "#ff9f43",
        "verb": "mouse.research_todo",
        "describe": "make a todo from text",
        "tools": ["nixassist"],
    },
    {
        "key": "graph",
        "label": "graph",
        "icon": "📈",
        "color": "#00d2d3",
        "verb": "mouse.research_graph",
        "describe": "convert text to mermaid section",
        "tools": ["nixassist"],
    },
    {
        "key": "infer",
        "label": "infer",
        "icon": "⚡",
        "color": "#39d0ff",
        "verb": "mouse.research_infer",
        "describe": "run inference on captured text",
        "tools": ["nixassist"],
    },
]


def _load_store() -> dict[str, Any]:
    try:
        if os.path.isfile(TOOL_STORE):
            with open(TOOL_STORE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def _save_store(data: dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(TOOL_STORE), exist_ok=True)
        with open(TOOL_STORE, "w", encoding="utf-8") as f:
            json.dump(data, f, default=str, ensure_ascii=False)
    except Exception:
        pass


def ring() -> list[dict[str, Any]]:
    """Return the ordered Tier-1 tool ring."""
    return [dict(t) for t in TOOL_RING]


def targets() -> list[dict[str, Any]]:
    """Return the ordered Tier-2 target ring."""
    return [dict(t) for t in _TARGET_REGISTRY]


def targets_for_tool(tool_key: str | None) -> list[dict[str, Any]]:
    """Return targets that are valid for the given active tool.

    A target without a 'tools' list is considered universal and shown for any
    tool.  A target with a 'tools' list is only shown when that tool is active.
    """
    out = []
    for t in _TARGET_REGISTRY:
        tools = t.get("tools")
        if tools is None or tool_key in tools:
            out.append(dict(t))
    return out


def default_tool() -> dict[str, Any]:
    return dict(TOOL_RING[0])


def active_tool(tenant: str = "main") -> dict[str, Any]:
    """Return the active tool for this tenant, defaulting to pen."""
    with _lock:
        store = _load_store()
        key = store.get(tenant, {}).get("active") or TOOL_RING[0]["key"]
        for t in TOOL_RING:
            if t["key"] == key:
                return dict(t)
        return default_tool()


def set_tool(tenant: str, key: str) -> dict[str, Any]:
    """Set the active tool by key."""
    with _lock:
        store = _load_store()
        store.setdefault(tenant, {})
        if any(t["key"] == key for t in TOOL_RING):
            store[tenant]["active"] = key
        _save_store(store)
    return active_tool(tenant)


def rotate_tool(tenant: str, direction: int = 1) -> dict[str, Any]:
    """Rotate the active tool in the ring by +1/-1."""
    with _lock:
        store = _load_store()
        store.setdefault(tenant, {})
        current = store[tenant].get("active") or TOOL_RING[0]["key"]
        keys = [t["key"] for t in TOOL_RING]
        try:
            idx = keys.index(current)
        except ValueError:
            idx = 0
        new_idx = (idx + direction) % len(keys)
        store[tenant]["active"] = keys[new_idx]
        _save_store(store)
    return active_tool(tenant)


def tool_by_key(key: str) -> dict[str, Any] | None:
    for t in TOOL_RING:
        if t["key"] == key:
            return dict(t)
    return None


def target_by_key(key: str) -> dict[str, Any] | None:
    for t in _TARGET_REGISTRY:
        if t["key"] == key:
            return dict(t)
    return None


def resolve_action(tool_key: str, target_key: str | None, ctx: dict[str, Any]) -> dict[str, Any]:
    """Merge an active tool with an optional Tier-2 target into one action.

    If no target is selected, the tool executes by itself.  If a target is
    selected, the target's verb/payload overrides the tool's verb but keeps
    the tool's color/icon for UI continuity.
    """
    tool = tool_by_key(tool_key) or default_tool()
    target = target_by_key(target_key) if target_key else None

    verb = tool.get("verb", "mouse.command")
    payload: dict[str, Any] = {"mode": tool.get("mode", "see")} if tool.get("mode") else {}
    describe = tool.get("describe", "")
    color = tool.get("color", "#00ffcc")

    if target:
        verb = target.get("verb", verb)
        payload.update(dict(target.get("payload") or {}))
        # compose a human-readable combined description
        describe = f"{tool['label']} → {target['label']}"

    payload.update({
        "tool": tool_key,
        "target": target_key,
        "ctx_target": ctx.get("target"),
        "box": ctx.get("box"),
        "text": ctx.get("text"),
        "url": ctx.get("url"),
        "case_id": ctx.get("case_id"),
        "tenant": ctx.get("tenant", "main"),
    })

    return {
        "ok": True,
        "tool": tool_key,
        "target": target_key,
        "verb": verb,
        "payload": payload,
        "describe": describe,
        "color": color,
        "icon": tool.get("icon", ""),
    }
