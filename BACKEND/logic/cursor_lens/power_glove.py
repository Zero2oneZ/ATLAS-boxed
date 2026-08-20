"""cursor_lens.power_glove — alt-hold state machine for the Power Glove.

The Power Glove is the creative layer of the AI mouse. Where ctrl+space opens
the utility hotbox (quick actions), alt-hold activates the Power Glove — a
bidirectional communication layer between human, AI, and digital mediums.

States:
  IDLE          → alt not pressed, normal mouse
  ARMED         → alt pressed, particles collapse to cursor (atomic animation)
  COLLECTING    → mouse moves while armed, shadow collects designs/fonts/functionality
  DRAWING       → left-drag while armed, rectangle for text-to-image render
  WIREFRAME     → right-drag while armed, layer wireframe text output
  CONTEXT_MENU  → dwell 2s while armed, workflow suggestions from collected context
  EXECUTE       → release alt, run the suggested workflow or inject the render
  TUTORIAL      → double-alt, persistent streaming guidance
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

ATLAS = "/data/Projects/ATLAS"
STATE_STORE = os.path.join(ATLAS, "stores", "cursor_lens_power_glove.json")

VALID_STATES = ("IDLE", "ARMED", "COLLECTING", "DRAWING", "WIREFRAME",
                "CONTEXT_MENU", "EXECUTE", "TUTORIAL")


def _now() -> float:
    return time.time()


def _load_state(tenant: str = "main") -> dict[str, Any]:
    try:
        if os.path.isfile(STATE_STORE):
            with open(STATE_STORE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data.get(tenant, {})
    except Exception:
        pass
    return {"state": "IDLE", "armed_at": 0, "last_move": 0, "dwell_start": 0,
            "drag_start": None, "collected": [], "mode": None}


def _save_state(tenant: str, state: dict) -> None:
    try:
        os.makedirs(os.path.dirname(STATE_STORE), exist_ok=True)
        data = {}
        if os.path.isfile(STATE_STORE):
            with open(STATE_STORE, "r", encoding="utf-8") as f:
                data = json.load(f)
        data[tenant] = state
        with open(STATE_STORE, "w", encoding="utf-8") as f:
            json.dump(data, f, default=str, ensure_ascii=False)
    except Exception:
        pass


def get_state(tenant: str = "main") -> dict[str, Any]:
    """Return the current Power Glove state for this tenant."""
    return dict(_load_state(tenant))


def arm(tenant: str = "main") -> dict[str, Any]:
    """Alt pressed — transition IDLE → ARMED."""
    state = _load_state(tenant)
    state["state"] = "ARMED"
    state["armed_at"] = _now()
    state["last_move"] = _now()
    state["dwell_start"] = _now()
    state["drag_start"] = None
    state["mode"] = None
    _save_state(tenant, state)
    return {"ok": True, "state": "ARMED", "animation": "particles_collapse",
            "color": "#39ff14", "ts": state["armed_at"]}


def move(cx: float, cy: float, tenant: str = "main") -> dict[str, Any]:
    """Mouse moved while armed — transition to COLLECTING."""
    state = _load_state(tenant)
    if state["state"] not in ("ARMED", "COLLECTING", "CONTEXT_MENU"):
        return {"ok": False, "error": f"not armed, state={state['state']}"}
    now = _now()
    state["state"] = "COLLECTING"
    state["last_move"] = now
    state["cx"] = cx
    state["cy"] = cy
    # Reset dwell timer on move
    state["dwell_start"] = now
    _save_state(tenant, state)
    return {"ok": True, "state": "COLLECTING", "cx": cx, "cy": cy, "ts": now}


def dwell(tenant: str = "main") -> dict[str, Any]:
    """Cursor hasn't moved for 2s while armed — transition to CONTEXT_MENU."""
    state = _load_state(tenant)
    if state["state"] not in ("ARMED", "COLLECTING"):
        return {"ok": False, "error": f"not armed, state={state['state']}"}
    now = _now()
    dwell_time = now - state.get("dwell_start", now)
    if dwell_time < 2.0:
        return {"ok": False, "error": f"dwell not long enough: {dwell_time:.1f}s"}
    state["state"] = "CONTEXT_MENU"
    _save_state(tenant, state)
    # Load context chain for workflow suggestions
    try:
        import collector
        ctx = collector.context_chain(tenant).get("context", {})
    except Exception:
        ctx = {}
    return {"ok": True, "state": "CONTEXT_MENU", "context": ctx, "ts": now}


def start_drag(x: float, y: float, button: str = "left", tenant: str = "main") -> dict[str, Any]:
    """Drag started while armed — transition to DRAWING or WIREFRAME."""
    state = _load_state(tenant)
    if state["state"] not in ("ARMED", "COLLECTING"):
        return {"ok": False, "error": f"not armed, state={state['state']}"}
    now = _now()
    if button == "left":
        state["state"] = "DRAWING"
    else:
        state["state"] = "WIREFRAME"
    state["drag_start"] = {"x": x, "y": y, "ts": now}
    state["mode"] = "render" if button == "left" else "wireframe"
    _save_state(tenant, state)
    return {"ok": True, "state": state["state"], "drag_start": state["drag_start"],
            "mode": state["mode"], "ts": now}


def end_drag(x: float, y: float, tenant: str = "main") -> dict[str, Any]:
    """Drag ended — return the rectangle for render/inject."""
    state = _load_state(tenant)
    drag_start = state.get("drag_start")
    if not drag_start:
        return {"ok": False, "error": "no drag in progress"}
    box = {
        "x": min(drag_start["x"], x),
        "y": min(drag_start["y"], y),
        "w": abs(x - drag_start["x"]),
        "h": abs(y - drag_start["y"]),
    }
    mode = state.get("mode", "render")
    state["state"] = "ARMED"  # back to armed after drag
    state["drag_start"] = None
    state["mode"] = None
    _save_state(tenant, state)
    return {"ok": True, "box": box, "mode": mode, "ts": _now()}


def execute(tenant: str = "main") -> dict[str, Any]:
    """Alt released — transition to EXECUTE, then back to IDLE."""
    state = _load_state(tenant)
    prev_state = state["state"]
    state["state"] = "IDLE"
    state["armed_at"] = 0
    state["drag_start"] = None
    state["mode"] = None
    _save_state(tenant, state)
    return {"ok": True, "state": "IDLE", "prev_state": prev_state,
            "animation": "particles_explode", "ts": _now()}


def toggle_tutorial(tenant: str = "main") -> dict[str, Any]:
    """Double-alt — toggle TUTORIAL mode."""
    state = _load_state(tenant)
    if state["state"] == "TUTORIAL":
        state["state"] = "IDLE"
        _save_state(tenant, state)
        return {"ok": True, "state": "IDLE", "tutorial": False}
    state["state"] = "TUTORIAL"
    _save_state(tenant, state)
    return {"ok": True, "state": "TUTORIAL", "tutorial": True}


def cancel(tenant: str = "main") -> dict[str, Any]:
    """Escape pressed — cancel whatever, back to IDLE."""
    state = _load_state(tenant)
    state["state"] = "IDLE"
    state["armed_at"] = 0
    state["drag_start"] = None
    state["mode"] = None
    _save_state(tenant, state)
    return {"ok": True, "state": "IDLE", "ts": _now()}
