"""ptc_engine — Project Theme Controller (Python shim, 2026-06-20).

Pre-Rust implementation of the PTC engine. Resolves a Project ID to a
deterministic OKLCH hue + scheme per the nixstring design system.

Curated table first (atlas/lyv/tensorchain/hive); falls back to
deterministic-by-blake2b(project_id) hash → golden-angle hue derivation.
Stable across processes: same project_id → same hue, forever.

This is the SHIM that unblocks frontend wiring today. The eventual Rust
crate `gently-ptc` (see docs/gently-patches/ptc-phase-a.md) will replace
this with palette-crate-backed OKLCH operations + contrast clamping +
proper deterministic blake3 (not blake2b).

Doctrine:
- One hue per Project (OKLCH 0-360)
- Tri = single hue. Quad = primary (h) + gateway (h2 = (h+150)%360)
- Curated table is FIRST authority; auto-hue only for unknown projects
- Golden angle 137.508° maximizes distinctness across N auto-assigned projects

Spec: /home/tom/.claude/projects/-data-Projects-ATLAS/memory/atlas-nixstring-design-system-2026-06-20.md
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Optional


# ─── Curated hue table — Tom's brand-locked choices ──────────────────────
# These are non-negotiable per the design system memo. Adding more hues:
# pick visually-distinct values (≥30° apart from existing) and document why.
CURATED_HUES: dict[str, float] = {
    "atlas":       172.0,
    "lyv":          28.0,
    "tensorchain": 268.0,
    "hive":         96.0,
    # nixstring (platform itself) — also defaults to atlas teal until renamed.
    "nixstring":   172.0,
    # Common dogfood / demo tenants
    "main":        172.0,   # default tenant on local dev
    "lennox":      215.0,   # MA insurance navy + brass accent vibe
}

# Per-Project scheme override (tri vs quad). Default = tri.
CURATED_SCHEMES: dict[str, str] = {
    # If a Project always operates as a gateway/tier surface, mark quad here.
    # e.g. "lennox": "quad",
}

# Golden angle (the irrational that maximizes distinctness in N samples
# around a circle). Same constant Babylonian/Fibonacci spirals use.
_GOLDEN_DEG = 137.508


# ─── Public API ──────────────────────────────────────────────────────────

def hue_for_project(project_id: str) -> float:
    """Return the canonical OKLCH hue (0-360) for `project_id`.

    Curated table wins; otherwise deterministic by blake2b(project_id).
    Result is stable across processes + sessions.
    """
    pid = (project_id or "").strip().lower()
    if pid in CURATED_HUES:
        return CURATED_HUES[pid]
    # Golden-angle derivation seeded by the project_id hash.
    digest = hashlib.blake2b(pid.encode("utf-8"), digest_size=8).digest()
    seed = int.from_bytes(digest, "big") % 360
    # Apply golden angle to seed for further dispersal
    return round((seed * _GOLDEN_DEG) % 360, 1)


def gateway_hue(h: float) -> float:
    """Return h2 = (h + 150) % 360 — the second hue for quad scheme."""
    return (h + 150.0) % 360.0


def scheme_for_project(project_id: str) -> str:
    """Return 'tri' (1 hue) or 'quad' (2 hues, gateway tier)."""
    return CURATED_SCHEMES.get((project_id or "").strip().lower(), "tri")


def theme_for_project(project_id: str, mode: str = "system") -> dict:
    """Full theme blob for a project. Frontend consumes this.

    Returns:
        {
          "project_id": "...",
          "h": 172.0,
          "h2": 322.0,
          "scheme": "tri" | "quad",
          "mode": "system" | "light" | "dark",
          "css_vars": "--scene-h: 172; --scene-h2: 322;",
          "data_attrs": {"scheme": "tri", "theme": "system"},
          "curated": True | False
        }
    """
    pid = (project_id or "").strip().lower()
    h = hue_for_project(pid)
    h2 = gateway_hue(h)
    scheme = scheme_for_project(pid)
    return {
        "project_id": pid,
        "h": h,
        "h2": h2,
        "scheme": scheme,
        "mode": mode,
        "css_vars": f"--scene-h: {h}; --scene-h2: {h2};",
        "data_attrs": {
            "scheme": scheme,
            "theme":  mode if mode in ("light", "dark") else "",
        },
        "curated": pid in CURATED_HUES,
    }


def all_curated() -> list[dict]:
    """For admin UIs: enumerate all curated Project→theme mappings."""
    return [theme_for_project(pid) for pid in sorted(CURATED_HUES.keys())]


# ─── Per-Project icon assignment (NounProject stub) ──────────────────────
# Real NounProject API integration is queued in PTC Phase C — see
# docs/gently-patches/ptc-phase-a.md. This shim returns a placeholder so
# the frontend can render `data-icon` attributes today.

_FALLBACK_ICONS: dict[str, str] = {
    "atlas":       "🌐",
    "lyv":         "🏠",
    "tensorchain": "🔗",
    "hive":        "🐝",
    "lennox":      "🛡️",
    "nixstring":   "🅝",
    "main":        "🅝",
}

def icon_for_project(project_id: str) -> dict:
    """Return icon assignment for project_id. Stub: emoji fallback."""
    pid = (project_id or "").strip().lower()
    return {
        "project_id": pid,
        "source":     "fallback" if pid not in _FALLBACK_ICONS else "curated",
        "glyph":      _FALLBACK_ICONS.get(pid, pid[:1].upper() if pid else "?"),
        "noun_id":    None,   # STUB — populate via NounProject API in Phase C
        "license":    None,
    }


# ─── CLI / smoke ─────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        pid = sys.argv[1]
        print(json.dumps(theme_for_project(pid), indent=2))
        print("---")
        print(json.dumps(icon_for_project(pid), indent=2))
    else:
        print(json.dumps({"curated": all_curated()}, indent=2))
