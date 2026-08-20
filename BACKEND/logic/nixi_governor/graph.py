"""graph.py — connection graph utilities.

A connection exists between (A, B) when A.requires ∩ B.provides ≠ ∅.
This module exposes helpers for nixi to maintain that invariant.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations
import sys
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
sys.path.insert(0, str(ATLAS / "BACKEND/logic"))
from nixi_governor import store  # noqa: E402


def recompute() -> int:
    """Recompute the full connection graph from current provides/requires."""
    return store.recompute_connections()


def ascii_tree() -> str:
    """Render the live connection graph as an ASCII tree for `bin/nixi_governor graph`."""
    webapps = store.list_webapps(status="live")
    if not webapps:
        return "(no webapps launched yet)"
    conns = store.list_connections()
    conn_by_src: dict[str, list] = {}
    for c in conns:
        conn_by_src.setdefault(c["src"], []).append(c)

    lines = ["nixi governor · live connection graph", "─" * 50]
    for w in sorted(webapps, key=lambda x: x["name"]):
        port = w["port"] or "—"
        url = w["url"] or ""
        caps_prov = ", ".join(p["capability"] for p in store._conn().execute(
            "SELECT capability FROM provides WHERE webapp_name=?", (w["name"],)
        ).fetchall())
        caps_req = ", ".join(p["capability"] for p in store._conn().execute(
            "SELECT capability FROM requires WHERE webapp_name=?", (w["name"],)
        ).fetchall())
        lines.append(f"├── {w['name']}  (port {port}  pid {w['pid'] or '?'})")
        lines.append(f"│     goal     : {w['goal'] or '(unset)'}")
        if caps_prov:
            lines.append(f"│     provides : {caps_prov}")
        if caps_req:
            lines.append(f"│     requires : {caps_req}")
        if w["name"] in conn_by_src:
            for c in conn_by_src[w["name"]]:
                lines.append(f"│     ↳ [{c['capability']}] → {c['dst']}")
        lines.append("│")
    lines.append("─" * 50)
    lines.append(f"{len(webapps)} webapps · {len(conns)} connections")
    return "\n".join(lines)