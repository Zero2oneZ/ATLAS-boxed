#!/usr/bin/env python3
"""orc_bridge — atlas-server ↔ Orc-Argent bridge.

Rewritten as thin wrapper over bridge_base (2026-07-26).
Public API unchanged · internals now shared.

Per doctrine `nixstring-gui-canonical-tauri-deprecated`:
  - ONE GUI: the nixstring browser surface.
  - Orc-Argent becomes a pure backend toolkit (CLI + ledger + types).
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Optional

from bridge_base import BridgeLog, guarded_subprocess

ORC_BINARY = os.environ.get(
    "ATLAS_ORC_BIN",
    "/data/Projects/Orc-Argent-Jurisdiction-Manager/target/release/orc",
)

_log = BridgeLog(Path("/data/Projects/ATLAS/MASTERMIND/logs/orc_bridge.jsonl"))


class OrcBridgeError(Exception):
    pass


def _ledger_path(project_root: str) -> Path:
    return Path(project_root).expanduser().resolve() / ".orcx" / "ledger" / "orc-ledger.db"


def _open_ledger(project_root: str) -> sqlite3.Connection:
    db = _ledger_path(project_root)
    if not db.exists():
        raise OrcBridgeError(f"no .orcx ledger at {db}")
    conn = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


# ─── read-only ledger ───────────────────────────────────────────────────

def agents_list(project_root: str) -> list[dict]:
    with _open_ledger(project_root) as conn:
        rows = conn.execute(
            "SELECT id, scope_path, capability, issued_at, issued_by, signature "
            "FROM jurisdictions ORDER BY issued_at ASC"
        ).fetchall()
        return [
            {
                "agent_id": r["id"],
                "scope_path": r["scope_path"],
                "capability": r["capability"],
                "issued_at": r["issued_at"],
                "issued_by": r["issued_by"],
                "signature": r["signature"],
                "state_svg_url": f"/api/orc/agent/{r['id']}/state.svg",
            }
            for r in rows
        ]


def agent_state_svg(project_root: str, agent_id: str) -> bytes:
    if "/" in agent_id or ".." in agent_id or "\\" in agent_id:
        raise OrcBridgeError(f"refusing suspicious agent_id: {agent_id!r}")
    root = Path(project_root).expanduser().resolve()
    svg = root / ".orcx" / "agents" / agent_id / "state.svg"
    if not svg.exists():
        raise OrcBridgeError(f"no state.svg for agent {agent_id} at {svg}")
    return svg.read_bytes()


def events_since(project_root: str, since: int = 0, limit: int = 200) -> list[dict]:
    with _open_ledger(project_root) as conn:
        rows = conn.execute(
            "SELECT id, agent_id, event_type, target_path, timestamp, signature, entry_box "
            "FROM events WHERE id > ? ORDER BY id ASC LIMIT ?",
            (int(since), int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]


def manifest_compose_cids(project_root: str) -> list[dict]:
    root = Path(project_root).expanduser().resolve()
    mf = root / ".orcx" / "manifest.jsonl"
    if not mf.exists():
        return []
    out = []
    for line in mf.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            j = json.loads(line)
        except Exception:
            continue
        if j.get("type") == "compose_cid":
            out.append(j)
    return out


# ─── ledger writes (via `orc` CLI) ───────────────────────────────────

def _run_orc(args: list[str], cwd: str) -> tuple[int, str, str]:
    return guarded_subprocess([ORC_BINARY, *args], timeout=60, cwd=cwd)


def init_project(path: str, *, text: Optional[str] = None,
                 vertical: Optional[str] = None, with_card: bool = True) -> dict:
    root = Path(path).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    args = ["init", str(root)]
    if with_card:
        args.append("--with-card")
        if text:
            args.extend(["--text", text])
        if vertical:
            args.extend(["--vertical", vertical])
    rc, out, err = _run_orc(args, cwd=str(root))
    if rc != 0:
        raise OrcBridgeError(f"orc init failed (rc={rc}): {err.strip() or out.strip()}")
    _log.emit("project_init", {"path": str(root)})
    return {
        "ok": True,
        "path": str(root),
        "stdout": out,
        "compose_cids": manifest_compose_cids(str(root)),
    }


def commission_agent(project_root: str, *, template: str, scope: str,
                     capability: str = "read") -> dict:
    root = Path(project_root).expanduser().resolve()
    args = [
        "commission",
        "--template", template,
        "--scope", scope,
        "--capability", capability,
    ]
    rc, out, err = _run_orc(args, cwd=str(root))
    if rc != 0:
        raise OrcBridgeError(f"orc commission failed (rc={rc}): {err.strip() or out.strip()}")
    with _open_ledger(str(root)) as conn:
        row = conn.execute(
            "SELECT id, scope_path, capability, issued_at FROM jurisdictions "
            "ORDER BY issued_at DESC LIMIT 1"
        ).fetchone()
    if not row:
        raise OrcBridgeError("orc commission completed but no jurisdiction row found")
    _log.emit("agent_commissioned", {"agent_id": row["id"], "scope": scope})
    return {
        "ok": True,
        "agent_id": row["id"],
        "scope_path": row["scope_path"],
        "capability": row["capability"],
        "issued_at": row["issued_at"],
        "state_svg_url": f"/api/orc/agent/{row['id']}/state.svg",
    }
