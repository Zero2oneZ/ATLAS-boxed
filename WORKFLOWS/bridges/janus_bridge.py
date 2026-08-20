#!/usr/bin/env python3
"""janus_bridge — JANUS's 3-mode gateway bridge for atlas-server.

Rewritten as thin wrapper over bridge_base (2026-07-26).
Public API unchanged · internals now shared.

Per doctrine `janus-3-mode-gateway-client-render`:
  - explicit consent per dispatch
  - visible dispatch card
  - time-boxed expiry
  - no DOM access beyond declared extract path
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from bridge_base import BridgeDB, BridgeLog, cid, now_ms, send_json, send_error

ATLAS = Path("/data/Projects/ATLAS")
DISPATCH_DB = ATLAS / "intelligence" / "orcs" / "state" / "janus.sqlite"
DEFAULT_EXPIRY_S = 30
RESULT_RETENTION_S = 600

JANUS_SCHEMA = """
CREATE TABLE IF NOT EXISTS dispatches (
    dispatch_id    TEXT PRIMARY KEY,
    service        TEXT NOT NULL,
    descriptor     TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'pending',
    result         TEXT,
    client_id      TEXT,
    requested_by   TEXT,
    rotation_id    INTEGER,
    created_at     INTEGER NOT NULL,
    expires_at     INTEGER NOT NULL,
    completed_at   INTEGER
);
CREATE INDEX IF NOT EXISTS idx_dispatches_status ON dispatches(status);
CREATE INDEX IF NOT EXISTS idx_dispatches_service ON dispatches(service);
CREATE INDEX IF NOT EXISTS idx_dispatches_created ON dispatches(created_at);
"""

_db = BridgeDB(DISPATCH_DB, JANUS_SCHEMA)
_log = BridgeLog(ATLAS / "MASTERMIND" / "logs" / "janus_bridge.jsonl")


class JanusBridgeError(Exception):
    pass


# ─── public API (unchanged) ─────────────────────────────────────────

def create_dispatch(
    *,
    service: str,
    request: dict,
    client_hints: Optional[dict] = None,
    requested_by: str = "anonymous",
    expiry_s: int = DEFAULT_EXPIRY_S,
    rotation_id: Optional[int] = None,
) -> dict:
    if not service or not isinstance(request, dict):
        raise JanusBridgeError("service + request{} required")
    if "method" not in request or "url" not in request:
        raise JanusBridgeError("request must have method + url")
    if "credentials" not in request:
        request["credentials"] = "include"

    now = now_ms() // 1000
    descriptor_inner = {
        "service":       service,
        "request":       request,
        "client_hints":  client_hints or {"expected_status_codes": [200], "extract": "json"},
        "expires_at":    now + max(5, min(int(expiry_s), 300)),
        "rotation_id":   rotation_id,
    }
    dispatch_id = cid(json.dumps({**descriptor_inner, "_nonce": f"{now}:{requested_by}"}))

    full_descriptor = {
        "dispatch_id": dispatch_id,
        "callback":    f"/api/janus/dispatch/{dispatch_id}/result",
        **descriptor_inner,
    }

    _db.insert("dispatches", {
        "dispatch_id": dispatch_id,
        "service":     service,
        "descriptor":  json.dumps(full_descriptor),
        "status":      "pending",
        "requested_by": requested_by,
        "rotation_id": rotation_id,
        "created_at":  now,
        "expires_at":  descriptor_inner["expires_at"],
    })
    _log.emit("dispatch_created", {"dispatch_id": dispatch_id, "service": service})

    return {
        "dispatch_id": dispatch_id,
        "descriptor":  full_descriptor,
        "status":      "pending",
        "created_at":  now,
    }


def list_pending(*, limit: int = 50) -> list[dict]:
    now = now_ms() // 1000
    # auto-expire
    with _db.connect() as conn:
        conn.execute(
            "UPDATE dispatches SET status='expired' WHERE status='pending' AND expires_at < ?",
            (now,),
        )
        conn.commit()

    rows = _db.fetch(
        "dispatches",
        "WHERE status='pending' AND expires_at >= ? ORDER BY created_at ASC LIMIT ?",
        (now, limit),
    )
    return [
        {
            "dispatch_id":  r["dispatch_id"],
            "service":      r["service"],
            "descriptor":   json.loads(r["descriptor"]),
            "requested_by": r["requested_by"],
            "rotation_id":  r["rotation_id"],
            "created_at":   r["created_at"],
            "expires_at":   r["expires_at"],
        }
        for r in rows
    ]


def post_result(
    *,
    dispatch_id: str,
    ok: bool,
    status: int,
    result: dict | list | str | None,
    client_id: Optional[str] = None,
) -> dict:
    now = now_ms() // 1000
    row = _db.fetch_one("dispatches", "WHERE dispatch_id=?", (dispatch_id,))
    if not row:
        raise JanusBridgeError(f"unknown dispatch_id: {dispatch_id}")
    if row["status"] != "pending":
        raise JanusBridgeError(f"dispatch already {row['status']} · cannot accept result")
    if row["expires_at"] < now:
        with _db.connect() as conn:
            conn.execute("UPDATE dispatches SET status='expired' WHERE dispatch_id=?", (dispatch_id,))
            conn.commit()
        raise JanusBridgeError("dispatch expired before result arrived")

    with _db.connect() as conn:
        conn.execute(
            "UPDATE dispatches SET status='completed', result=?, client_id=?, completed_at=? WHERE dispatch_id=?",
            (json.dumps({"ok": ok, "status": status, "result": result}), client_id, now, dispatch_id),
        )
        conn.commit()
    _log.emit("dispatch_completed", {"dispatch_id": dispatch_id, "ok": ok})
    return {"dispatch_id": dispatch_id, "status": "completed", "completed_at": now}


def get_dispatch(dispatch_id: str) -> dict:
    row = _db.fetch_one("dispatches", "WHERE dispatch_id=?", (dispatch_id,))
    if not row:
        raise JanusBridgeError(f"unknown dispatch_id: {dispatch_id}")
    out = dict(row)
    out["descriptor"] = json.loads(out["descriptor"])
    if out.get("result"):
        out["result"] = json.loads(out["result"])
    return out


def deny_dispatch(dispatch_id: str, client_id: Optional[str] = None) -> dict:
    now = now_ms() // 1000
    with _db.connect() as conn:
        conn.execute(
            "UPDATE dispatches SET status='denied', client_id=?, completed_at=? "
            "WHERE dispatch_id=? AND status='pending'",
            (client_id, now, dispatch_id),
        )
        conn.commit()
    _log.emit("dispatch_denied", {"dispatch_id": dispatch_id})
    return {"dispatch_id": dispatch_id, "status": "denied"}
