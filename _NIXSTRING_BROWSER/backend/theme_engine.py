"""theme_engine — ATLAS GUI theme → CSS generator.

Reads/writes the canonical theme file at passes/theme_active_v0.json and
exposes helper functions used by BACKEND/api/gui/server.py and the MCP layer.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
THEME_PATH = ATLAS / "passes" / "theme_active_v0.json"

DEFAULT_THEME = {
    "name": "atlas-dark",
    "accent": "#00d2d3",
    "accent2": "#00b894",
    "bg": "#0b0c15",
    "bg2": "#11121f",
    "bg3": "#1e2038",
    "fg": "#c8cce0",
    "fg2": "#6b7094",
    "danger": "#ff7675",
    "warn": "#fdcb6e",
    "success": "#00b894",
    "font": "'Segoe UI', system-ui, sans-serif",
    "mono": "'SF Mono', 'Fira Code', monospace",
    "customCss": "",
}


def _load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def _save_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))


def active_theme() -> dict:
    """Return the currently active theme."""
    theme = _load_json(THEME_PATH, {})
    if not theme.get("custom"):
        return {"custom": False, "vars": DEFAULT_THEME, "name": "atlas-default"}
    return theme


def theme_css(theme_vars: dict | None = None) -> str:
    """Generate a CSS :root block from theme variables."""
    t = {**DEFAULT_THEME, **(theme_vars or {})}
    lines = [
        ":root {",
        f"  --accent: {t['accent']};",
        f"  --accent2: {t['accent2']};",
        f"  --bg: {t['bg']};",
        f"  --bg2: {t['bg2']};",
        f"  --bg3: {t['bg3']};",
        f"  --fg: {t['fg']};",
        f"  --fg2: {t['fg2']};",
        f"  --danger: {t['danger']};",
        f"  --warn: {t['warn']};",
        f"  --success: {t['success']};",
        f"  --font: {t['font']};",
        f"  --mono: {t['mono']};",
        "}",
    ]
    if t.get("customCss"):
        lines.append(t["customCss"])
    return "\n".join(lines)


def update_theme(spec: dict) -> dict:
    """Merge spec into the active theme and persist. Returns summary."""
    theme = active_theme()
    updated = {**(theme.get("vars") or {}), **spec}
    clean = {k: v for k, v in updated.items() if k in DEFAULT_THEME or k == "name"}
    record = {
        "custom": True,
        "name": spec.get("name", "custom"),
        "vars": clean,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    _save_json(THEME_PATH, record)
    return {"ok": True, "name": record["name"], "vars": clean}
