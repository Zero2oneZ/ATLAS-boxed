"""ARCHVIZ room scan → L1 crystal + L3 records + SVG·.bb floor-plan overlay.

The visitor's phone (ARKit RoomPlan + Vision on LiDAR) does the expensive 3D and SENDS
the structured result. We ingest it directly — no ComfyUI, no server-side reconstruction
(this dissolves the Trellis2/CUDA blocker in view/BACKEND/logic/media_pipeline/archviz.py).

The doc-pipeline primitives carry over unchanged — same law (crystallize once → route,
don't transform → project on demand):
  - `page` (z) → the room's elevation layer / scan index
  - `bbox` [0,1000) → the 2D footprint (top-down floor plan) or 3D box (voxel.py)
  - `variant` → label (wall / door / window / sofa / bed / chair …)
  - `state` → temporal (BECM awaiting / IS__ committed)
  - `confidence` → Vision detection confidence
  - `style` → L1 crystal hash (which scan produced this — provenance)

RoomPlan payload shape (simplified from Apple's parametric Room model):
  { dimensions:{w,h}, walls:[{start,end,height}], doors:[{pos,w,h}],
    windows:[{pos,w,h,elevation}], furniture:[{label,pos,dimensions,confidence,box3d}],
    mesh_cid }

ingest_room_scan(payload) → compiles to a 136-byte GuiRecord .bb (L1 crystal = blake of
the payload) + an SVG·.bb floor-plan overlay (L4 projection, pulled on demand).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

try:
    from bb_record import (DocRecord, compile_records, page_node, block_rowx,
                           field_elem)
    from svg_emit import emit_svgbb
    from layer_cache import build_cache, serialize_manifest
except ImportError:
    from .bb_record import (DocRecord, compile_records, page_node, block_rowx,  # type: ignore
                            field_elem)
    from .svg_emit import emit_svgbb  # type: ignore
    from .layer_cache import build_cache, serialize_manifest  # type: ignore

import hashlib

ROOM_NORM = 1000   # the [0,1000) normalized space the record uses


def _nx(x_m: float, room_w_m: float) -> int:
    return int(round(x_m / max(room_w_m, 1e-6) * ROOM_NORM))


def _ny(y_m: float, room_h_m: float) -> int:
    return int(round(y_m / max(room_h_m, 1e-6) * ROOM_NORM))


def _crystal(payload: dict) -> str:
    return hashlib.blake2b(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(),
        digest_size=16).hexdigest()


def ingest_room_scan(payload: dict) -> dict[str, Any]:
    """RoomPlan/Vision payload → L3 records (136-byte GuiRecord .bb) + L1 crystal.

    No GPU, no ComfyUI — the phone already did the 3D. We only structure + crystallize.
    Returns the crystal hash, the compiled .bb blob, the record count, and a floor-plan
    SVG·.bb overlay (an L4 projection)."""
    dims = payload.get("dimensions", {})
    rw = float(dims.get("width", 5.0))    # meters
    rh = float(dims.get("length", 4.0))   # meters (floor-plan depth)
    crystal = _crystal(payload)

    recs: list[DocRecord] = [page_node("room", page=0, crystal=crystal)]

    # walls → ROWX blocks (structural container) + an ELEM per wall (the 2D extent).
    # Walls are line-thin in one dimension; pad by a wall thickness (~0.1 m) so they
    # render as thin rects, not zero-area boxes that get skipped.
    thick_x = max(6, _nx(0.1, rw) // 2)
    thick_y = max(6, _ny(0.1, rh) // 2)
    for i, w in enumerate(payload.get("walls", [])):
        s, e = w.get("start", [0, 0]), w.get("end", [0, 0])
        lx, ly = _nx(s[0], rw), _ny(s[1], rh)
        rxx, ry = _nx(e[0], rw), _ny(e[1], rh)
        if rxx < lx: lx, rxx = rxx, lx
        if ry < ly: ly, ry = ry, ly
        lx, ly, rxx, ry = lx - thick_x, ly - thick_y, rxx + thick_x, ry + thick_y
        recs.append(field_elem(f"wall_{i}", "room", page=0, order=i, label="wall",
                               bbox=(lx, ly, rxx, ry), confidence=255,
                               content=f"wall_{w.get('id', i)}", crystal=crystal))

    # doors / windows → ELEM (labeled; confidence 255 = structural, from RoomPlan)
    for i, d in enumerate(payload.get("doors", [])):
        p = d.get("position", [0, 0]); dw = float(d.get("width", 0.9))
        cx, cy = _nx(p[0], rw), _ny(p[1], rh)
        recs.append(field_elem(f"door_{i}", "room", page=0, order=100 + i, label="door",
                               bbox=(cx - 15, cy - 8, cx + 15, cy + 8), confidence=255,
                               content=f"door_{d.get('id', i)}", crystal=crystal))
    for i, w in enumerate(payload.get("windows", [])):
        p = w.get("position", [0, 0]); ww = float(w.get("width", 1.2))
        cx, cy = _nx(p[0], rw), _ny(p[1], rh)
        recs.append(field_elem(f"win_{i}", "room", page=0, order=200 + i, label="window",
                               bbox=(cx - 20, cy - 6, cx + 20, cy + 6), confidence=240,
                               content=f"win_{w.get('id', i)}", crystal=crystal))

    # furniture → ELEM with the Vision label + detection confidence (the extraction)
    for i, f in enumerate(payload.get("furniture", [])):
        p = f.get("position", [0, 0])
        d3 = f.get("dimensions", [0.8, 0.8, 0.8])
        conf = int(round(float(f.get("confidence", 0.85)) * 255))
        cx, cy = _nx(p[0], rw), _ny(p[1], rh)
        fw = _nx(d3[0], rw) // 2
        fh = _ny(d3[1], rh) // 2
        recs.append(field_elem(f"furn_{i}", "room", page=0, order=300 + i,
                               label=f.get("label", "object"),
                               bbox=(cx - fw, cy - fh, cx + fw, cy + fh),
                               confidence=conf,
                               content=f"furn_{f.get('id', i)}", crystal=crystal))

    blob, crystal_hash = compile_records(recs)
    # L4 projection: a top-down floor-plan SVG·.bb overlay (walls + labeled furniture)
    from bb_record import read_blob
    records = read_blob(blob)["records"]
    floorplan = emit_svgbb(records, page_w=ROOM_NORM,
                           page_h=int(ROOM_NORM * rh / rw) or ROOM_NORM,
                           page=0, page_cid=payload.get("mesh_cid"))
    return {
        "crystal": crystal, "crystal_hash": crystal_hash,
        "record_count": len(recs), "blob_bytes": len(blob), "blob": blob,
        "floorplan_svgbb": floorplan,
        "furniture_extracted": len(payload.get("furniture", [])),
        "walls": len(payload.get("walls", [])),
        "doors": len(payload.get("doors", [])),
        "windows": len(payload.get("windows", [])),
    }


def room_layer_manifest(scan_result: dict) -> dict:
    """The (depth × hex) layer cache manifest for the room — the object the client
    WebGL-blits with per-occurrence transform+opacity (furniture-swap preview = mutate
    transform/opacity on cached furniture glyphs, no re-render)."""
    from bb_record import read_blob
    records = read_blob(scan_result["blob"])["records"]
    page_h = int(ROOM_NORM * 0.8)
    cache = build_cache(records, page_w=ROOM_NORM, page_h=page_h, page=0,
                        page_cid=scan_result.get("mesh_cid"))
    return serialize_manifest(cache)


# ---- synthetic RoomPlan-shaped payload for the proof ----
def synthetic_room_scan() -> dict:
    """A living room: 4 walls, 1 door, 2 windows, 3 furniture pieces (Vision-detected).
    Mimics the JSON an ARKit RoomPlan + Vision scan would POST to /api/archviz/listing."""
    return {
        "crystal_ref": "room-scan-001",
        "dimensions": {"width": 5.0, "length": 4.0, "height": 2.7},
        "walls": [
            {"id": "w0", "start": [0, 0], "end": [5.0, 0], "height": 2.7},
            {"id": "w1", "start": [5.0, 0], "end": [5.0, 4.0], "height": 2.7},
            {"id": "w2", "start": [5.0, 4.0], "end": [0, 4.0], "height": 2.7},
            {"id": "w3", "start": [0, 4.0], "end": [0, 0], "height": 2.7},
        ],
        "doors": [{"id": "d0", "position": [0.5, 4.0], "width": 0.9, "height": 2.1}],
        "windows": [
            {"id": "win0", "position": [2.0, 0.0], "width": 1.2, "height": 1.0, "elevation": 1.0},
            {"id": "win1", "position": [5.0, 2.0], "width": 1.2, "height": 1.0, "elevation": 1.0},
        ],
        "furniture": [
            {"id": "f0", "label": "sofa", "position": [2.5, 3.2], "dimensions": [2.0, 0.9, 0.8],
             "confidence": 0.94, "box3d": [1.5, 2.8, 0, 2.0, 0.9, 0.8]},
            {"id": "f1", "label": "table", "position": [2.5, 2.0], "dimensions": [1.0, 0.6, 0.45],
             "confidence": 0.88, "box3d": [2.0, 1.7, 0, 1.0, 0.6, 0.45]},
            {"id": "f2", "label": "chair", "position": [0.8, 1.0], "dimensions": [0.6, 0.6, 1.0],
             "confidence": 0.79, "box3d": [0.5, 0.7, 0, 0.6, 0.6, 1.0]},
        ],
        "mesh_cid": "room-scan-001.ply",
    }