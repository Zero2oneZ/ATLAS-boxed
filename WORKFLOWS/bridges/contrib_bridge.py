#!/usr/bin/env python3
"""contrib_bridge — atlas-server ↔ ContributionStream substrate.

Rewritten as thin wrapper over bridge_base (2026-07-26).
Public API unchanged · internals now shared.

Per doctrine:
  - contribution-stream-everything-is-typed-data
  - token-as-meter-burn-only-ledger-is-router
  - canonical-master-is-the-app
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from bridge_base import BridgeDB, BridgeLog, cid, now_ms, send_json, send_error

ATLAS = Path("/data/Projects/ATLAS")
REGISTRY_PATH = ATLAS / "passes/contrib_kind_registry_v0.json"
LEDGER_PATH = ATLAS / "intelligence" / "contributions" / "ledger.sqlite"

CONTRIB_SCHEMA = """
CREATE TABLE IF NOT EXISTS contribution_streams (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    stream_cid      TEXT NOT NULL UNIQUE,
    contributor     TEXT NOT NULL,
    kind            TEXT NOT NULL,
    kind_params     TEXT,
    target          TEXT NOT NULL,
    measure_type    TEXT NOT NULL,
    measure_value   REAL NOT NULL,
    measure_unit    TEXT,
    proof           TEXT,
    parent_stream   TEXT,
    network_path    TEXT,
    timestamp       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_streams_target ON contribution_streams(target);
CREATE INDEX IF NOT EXISTS idx_streams_contributor ON contribution_streams(contributor);
CREATE INDEX IF NOT EXISTS idx_streams_kind ON contribution_streams(kind);
"""

_db = BridgeDB(LEDGER_PATH, CONTRIB_SCHEMA)
_log = BridgeLog(ATLAS / "MASTERMIND" / "logs" / "contrib_bridge.jsonl")


class ContribBridgeError(Exception):
    pass


# ─── registry (cached JSON file) ─────────────────────────────────────

_REGISTRY_CACHE = {"mtime": 0.0, "data": None}


def load_registry() -> dict:
    try:
        mtime = REGISTRY_PATH.stat().st_mtime
    except FileNotFoundError:
        raise ContribBridgeError(f"registry not found at {REGISTRY_PATH}")
    if mtime != _REGISTRY_CACHE["mtime"]:
        _REGISTRY_CACHE["data"] = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        _REGISTRY_CACHE["mtime"] = mtime
    return _REGISTRY_CACHE["data"]


def kinds_list() -> list[dict]:
    reg = load_registry()
    out = []
    for k, v in (reg.get("kinds") or {}).items():
        if k.startswith("_") or not isinstance(v, dict):
            continue
        out.append({"kind": k, **v})
    return out


def validate_kind(kind: str) -> dict:
    reg = load_registry()
    kinds = reg.get("kinds") or {}
    if kind in ("Custom",) or (kind in kinds and not kind.startswith("_")):
        if isinstance(kinds.get(kind), dict):
            return kinds[kind]
        if kind == "Custom":
            return kinds.get("Custom") or {"category": "escape"}
    raise ContribBridgeError(f"unknown contribution kind: {kind!r}")


# ─── ledger (shared BridgeDB) ──────────────────────────────────────────


def write_stream(
    *,
    contributor: str,
    kind: str,
    target: str,
    measure: dict,
    kind_params: Optional[dict] = None,
    proof: Optional[str] = None,
    parent_stream: Optional[str] = None,
    network_path: Optional[list[str]] = None,
) -> dict:
    spec = validate_kind(kind)
    if not target or not contributor:
        raise ContribBridgeError("contributor and target are required")
    if not isinstance(measure, dict) or "type" not in measure or "value" not in measure:
        raise ContribBridgeError("measure must be {'type': str, 'value': float}")
    expected_type = spec.get("measure_type")
    if expected_type and expected_type not in ("untyped",) and measure["type"] != expected_type:
        raise ContribBridgeError(
            f"measure.type mismatch for {kind}: expected {expected_type}, got {measure['type']}"
        )

    rec = {
        "contributor": contributor,
        "kind": kind,
        "kind_params": kind_params or {},
        "target": target,
        "measure": measure,
        "proof": proof,
        "parent_stream": parent_stream,
        "network_path": network_path or [],
        "timestamp": now_ms() // 1000,
    }
    rec["stream_cid"] = cid(json.dumps({
        "contributor": rec["contributor"],
        "kind": rec["kind"],
        "kind_params": rec["kind_params"],
        "target": rec["target"],
        "measure": rec["measure"],
        "timestamp": rec["timestamp"],
    }, sort_keys=True))

    _db.insert("contribution_streams", {
        "stream_cid": rec["stream_cid"],
        "contributor": rec["contributor"],
        "kind": rec["kind"],
        "kind_params": json.dumps(rec["kind_params"]),
        "target": rec["target"],
        "measure_type": measure["type"],
        "measure_value": float(measure["value"]),
        "measure_unit": measure.get("unit") or spec.get("measure_unit"),
        "proof": rec["proof"],
        "parent_stream": rec["parent_stream"],
        "network_path": json.dumps(rec["network_path"]),
        "timestamp": rec["timestamp"],
    })
    _log.emit("stream_written", {"cid": rec["stream_cid"], "kind": kind, "target": target})
    return rec


def list_streams(
    *,
    target: Optional[str] = None,
    contributor: Optional[str] = None,
    kind: Optional[str] = None,
    since: int = 0,
    limit: int = 200,
) -> list[dict]:
    sql = "SELECT * FROM contribution_streams WHERE id > ?"
    args: list = [since]
    if target:
        sql += " AND target = ?"; args.append(target)
    if contributor:
        sql += " AND contributor = ?"; args.append(contributor)
    if kind:
        sql += " AND kind = ?"; args.append(kind)
    sql += " ORDER BY id ASC LIMIT ?"; args.append(min(limit, 1000))

    rows = _db.fetch(None, sql, tuple(args))
    out = []
    for r in rows:
        out.append({
            "id": r["id"],
            "stream_cid": r["stream_cid"],
            "contributor": r["contributor"],
            "kind": r["kind"],
            "kind_params": json.loads(r["kind_params"] or "{}"),
            "target": r["target"],
            "measure": {"type": r["measure_type"], "value": r["measure_value"], "unit": r["measure_unit"]},
            "proof": r["proof"],
            "parent_stream": r["parent_stream"],
            "network_path": json.loads(r["network_path"] or "[]"),
            "timestamp": r["timestamp"],
        })
    return out


def aggregate_by_target(target: str) -> dict:
    rows = _db.fetch(
        None,
        "SELECT kind, COUNT(*) as cnt, SUM(measure_value) as total FROM contribution_streams WHERE target = ? GROUP BY kind",
        (target,),
    )
    return {r["kind"]: {"count": r["cnt"], "total": r["total"]} for r in rows}
