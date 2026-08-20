"""Ingest ATLAS data points so designs connect to everything else."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")


def _read_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _run_dcc_json(*args: str) -> Any:
    dcc = ATLAS / "bin" / "dcc"
    if not dcc.exists():
        return None
    try:
        result = subprocess.run(
            [str(dcc), "--json", *args],
            capture_output=True,
            text=True,
            timeout=30,
            env={**os.environ, "DCC_AGENT": os.environ.get("DCC_AGENT", "design_loop-z21")},
        )
        if result.returncode != 0 or not result.stdout.strip():
            return None
        return json.loads(result.stdout)
    except Exception:
        return None


def _file_tree(limit: int = 200) -> list[str]:
    try:
        result = subprocess.run(
            ["git", "ls-files"],
            cwd=ATLAS,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0:
            lines = [l for l in result.stdout.splitlines() if l.strip()]
            return lines[:limit]
    except Exception:
        pass
    return []


def ingest() -> dict[str, Any]:
    """Collect a lightweight but rich snapshot of ATLAS state."""
    data: dict[str, Any] = {
        "atlas_root": str(ATLAS),
        "timestamp": None,
        "proxy_registry": _read_json(ATLAS / "BACKEND" / "registry" / "proxy_matrix_registry.json"),
        "layout": _read_json(ATLAS / "FRONTEND" / "navigator" / "layout_proposal_v3.json"),
        "dcc": {
            "status": _run_dcc_json("status"),
            "agents": _run_dcc_json("agents"),
            "claims": _run_dcc_json("claims"),
            "conflicts": _run_dcc_json("conflicts"),
        },
        "git_status": None,
        "file_tree": _file_tree(),
    }

    # Git status (porcelain) if available
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=ATLAS,
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode == 0:
            data["git_status"] = [l for l in result.stdout.splitlines() if l.strip()][:50]
    except Exception:
        pass

    # Agent identity manifests
    identities = ATLAS / "stores" / "agent_identities"
    if identities.exists():
        data["agent_identity_files"] = [str(p.relative_to(ATLAS)) for p in identities.glob("*.xml")][:20]

    # Trim empty/null entries to keep prompt compact
    data = {k: v for k, v in data.items() if v is not None and v != []}
    return data


def compact_summary(data: dict[str, Any], max_chars: int = 4000) -> str:
    """Render a compact plain-text summary suitable for a local LLM prompt."""
    lines = ["# ATLAS data snapshot"]
    reg = data.get("proxy_registry")
    if isinstance(reg, dict):
        routes = reg.get("routes") or reg.get("services") or []
        lines.append(f"- proxy routes: {len(routes)}")
        for r in routes[:8]:
            if isinstance(r, dict):
                lines.append(f"  • {r.get('name') or r.get('path')} -> {r.get('backend') or r.get('target')}")

    layout = data.get("layout")
    if isinstance(layout, dict):
        buckets = list(layout.keys())[:12]
        lines.append(f"- layout buckets: {', '.join(buckets)}")

    dcc = data.get("dcc", {})
    for key in ("agents", "conflicts"):
        val = dcc.get(key)
        if val:
            lines.append(f"- dcc {key}: {len(val) if isinstance(val, list) else 'ok'}")

    gs = data.get("git_status")
    if gs:
        lines.append(f"- git changes: {len(gs)}")

    tree = data.get("file_tree")
    if tree:
        lines.append(f"- tracked files: {len(tree)}")

    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n... (truncated)"
    return text
