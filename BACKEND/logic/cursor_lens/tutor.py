"""cursor_lens.tutor — streaming tutorial engine for the Power Glove.

Double-alt toggles persistent streaming guidance. The tutor reads the current
collector context chain and generates context-aware guidance that follows the
cursor. It shit-talks — casual, conversational, reactive to music/video.

SSE endpoint: GET /api/cursor/lens/tutor/stream
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

ATLAS = "/data/Projects/ATLAS"
TUTOR_STORE = os.path.join(ATLAS, "stores", "cursor_lens_tutor.json")


def _now() -> float:
    return time.time()


def _load_context(tenant: str) -> dict[str, Any]:
    """Load the current collector context chain."""
    try:
        ctx_path = os.path.join(ATLAS, "stores", "cursor_lens_context.json")
        if os.path.isfile(ctx_path):
            with open(ctx_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("tenant") == tenant:
                return {k: v for k, v in data.items() if k != "tenant"}
    except Exception:
        pass
    return {}


def _load_power_glove_state(tenant: str) -> dict[str, Any]:
    """Load the current Power Glove state."""
    try:
        pg_path = os.path.join(ATLAS, "stores", "cursor_lens_power_glove.json")
        if os.path.isfile(pg_path):
            with open(pg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data.get(tenant, {})
    except Exception:
        pass
    return {}


def generate_guidance(tenant: str = "main") -> list[dict]:
    """Generate context-aware guidance messages based on current state.

    Returns a list of {icon, message, action} tuples the frontend can render
    as a streaming tutorial overlay.
    """
    ctx = _load_context(tenant)
    pg = _load_power_glove_state(tenant)
    pg_state = pg.get("state", "IDLE")
    guidance: list[dict] = []

    # What domain are we in?
    domain = ctx.get("domain")
    framework = ctx.get("framework")
    colors = ctx.get("colors", {})
    fonts = ctx.get("fonts", {})

    if pg_state == "IDLE":
        guidance.append({
            "icon": "🖐",
            "message": "hold Alt to activate the Power Glove",
            "action": "arm",
        })
        if domain:
            guidance.append({
                "icon": "🎯",
                "message": f"you're in {domain.replace('_', ' ')} territory — I'll watch for patterns",
                "action": None,
            })
    elif pg_state == "ARMED":
        guidance.append({
            "icon": "⚡",
            "message": "Power Glove armed — move to collect, drag to render",
            "action": "move",
        })
    elif pg_state == "COLLECTING":
        if colors.get("dominant"):
            guidance.append({
                "icon": "🎨",
                "message": f"collecting palette: {', '.join(colors.get('foreground', [])[:2])}",
                "action": None,
            })
        if fonts.get("dominant_family"):
            guidance.append({
                "icon": "🔤",
                "message": f"font: {fonts['dominant_family']}",
                "action": None,
            })
        if framework:
            guidance.append({
                "icon": "🧩",
                "message": f"detected {framework} — left-drag to capture a component",
                "action": "drag_start",
            })
    elif pg_state == "DRAWING":
        guidance.append({
            "icon": "✏️",
            "message": "drawing region — release to render",
            "action": "drag_end",
        })
    elif pg_state == "WIREFRAME":
        guidance.append({
            "icon": "📝",
            "message": "wireframe mode — release to open text layer",
            "action": "drag_end",
        })
    elif pg_state == "CONTEXT_MENU":
        guidance.append({
            "icon": "💡",
            "message": "dwell detected — showing workflow suggestions",
            "action": "execute",
        })
    elif pg_state == "TUTORIAL":
        guidance.append({
            "icon": "📡",
            "message": "tutorial active — I'll guide you through",
            "action": None,
        })

    return guidance


def tutor_stream(tenant: str = "main") -> str:
    """Generate an SSE event stream of guidance messages.

    Returns a string suitable for an SSE response. The frontend connects to
    GET /api/cursor/lens/tutor/stream and receives guidance events.
    """
    guidance = generate_guidance(tenant)
    events: list[str] = []
    for g in guidance:
        events.append(f"data: {json.dumps(g, ensure_ascii=False)}")
    # Add a keepalive comment
    events.append(f": keepalive {_now()}")
    return "\n\n".join(events) + "\n\n"


def tutor_state(tenant: str = "main") -> dict[str, Any]:
    """Return the current tutorial state for the frontend."""
    return {
        "ok": True,
        "guidance": generate_guidance(tenant),
        "ts": _now(),
    }
