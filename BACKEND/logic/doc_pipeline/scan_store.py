"""Persist room scans keyed by crystal hash (the moat — same scan = same id = cache hit).

`room.ingest_room_scan` returns the compiled .bb blob in-memory; nothing stores it. This
module writes the scan result to `stores/room_scans/<crystal>.json` keyed by the L1
crystal (blake2b of the payload — deterministic), so a re-POST of the same scan returns
the SAME id, and the SVG/manifest endpoints can load it back by id.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
STORE_DIR = ATLAS / "stores" / "room_scans"


def _path(crystal: str) -> Path:
    return STORE_DIR / f"{crystal}.json"


def save(scan_result: dict[str, Any]) -> dict[str, Any]:
    """Persist a scan_result (from room.ingest_room_scan) keyed by its crystal."""
    crystal = scan_result["crystal"]
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    rec = {
        "crystal": crystal,
        "crystal_hash": scan_result.get("crystal_hash", crystal),
        "blob_b64": base64.b64encode(scan_result["blob"]).decode("ascii"),
        "blob_bytes": scan_result["blob_bytes"],
        "record_count": scan_result["record_count"],
        "mesh_cid": scan_result.get("mesh_cid"),
        "floorplan_svgbb": scan_result["floorplan_svgbb"],
        "walls": scan_result["walls"], "doors": scan_result["doors"],
        "windows": scan_result["windows"], "furniture_extracted": scan_result["furniture_extracted"],
    }
    _path(crystal).write_text(json.dumps(rec, indent=2))
    return {"ok": True, "id": crystal, "crystal": crystal,
            "record_count": rec["record_count"], "cached": False,
            "walls": rec["walls"], "doors": rec["doors"], "windows": rec["windows"],
            "furniture_extracted": rec["furniture_extracted"],
            "floorplan_svgbb": rec["floorplan_svgbb"]}


def load(crystal: str) -> dict[str, Any] | None:
    """Load a scan by crystal id → scan_result with `blob` as bytes (ready for read_blob)."""
    p = _path(crystal)
    if not p.exists():
        return None
    rec = json.loads(p.read_text())
    rec["blob"] = base64.b64decode(rec["blob_b64"])
    return rec


def list_scans() -> list[dict[str, Any]]:
    if not STORE_DIR.exists():
        return []
    out = []
    for p in sorted(STORE_DIR.glob("*.json")):
        try:
            r = json.loads(p.read_text())
            out.append({"crystal": r["crystal"], "record_count": r["record_count"],
                        "furniture_extracted": r.get("furniture_extracted", 0),
                        "mesh_cid": r.get("mesh_cid")})
        except Exception:
            continue
    return out


def exists(crystal: str) -> bool:
    return _path(crystal).exists()