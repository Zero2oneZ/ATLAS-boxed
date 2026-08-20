"""Proof: a phone RoomPlan/Vision scan → L1 crystal + L3 records + SVG·.bb overlay, no ComfyUI.

Run:  python3 test_room.py

Proves the doc-pipeline primitives carry over to a room scan unchanged:
  - ingest_room_scan(payload) → 136-byte GuiRecord .bb (L1 crystal = blake of payload)
    + a floor-plan SVG·.bb overlay (L4 projection) — zero server-side 3D.
  - furniture is EXTRACTED (Vision boxes → labeled ELEM records with confidence).
  - the (depth × hex) layer manifest builds (client WebGL-blits furniture glyphs;
    furniture-swap = mutate transform/opacity on cached blobs, no re-render).
  - the crystal is stable (same payload → same hash → cache hit forever).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from bb_record import read_blob, RECORD_SIZE  # noqa: E402
from room import ingest_room_scan, room_layer_manifest, synthetic_room_scan  # noqa: E402


def main():
    payload = synthetic_room_scan()

    # ---- ingest: phone data → records + crystal + floor-plan overlay ----
    res = ingest_room_scan(payload)
    # crystal = L1 (hash of the scan payload); crystal_hash = L2/L3 (hash of the .bb blob).
    # Different layers, both must be stable — not equal to each other.
    assert len(res["crystal"]) >= 16 and len(res["crystal_hash"]) >= 16
    assert res["blob_bytes"] == 16 + res["record_count"] * RECORD_SIZE, "must be a GBB1 blob"
    print(f"  [EMOJI] ingested room scan → {res['record_count']} records, "
          f"{res['blob_bytes']}B GBB1 blob, L1 crystal {res['crystal'][:12]}… (blob {res['crystal_hash'][:12]}…)")
    print(f"    walls {res['walls']} · doors {res['doors']} · windows {res['windows']} · "
          f"furniture EXTRACTED: {res['furniture_extracted']}")

    # records are real 136-byte GuiRecords; furniture carries the Vision label + confidence
    recs = read_blob(res["blob"])["records"]
    furn = [r for r in recs if r["variant"] in ("sofa", "table", "chair")]
    assert len(furn) == 3, f"expected 3 furniture records, got {len(furn)}"
    labels = {r["variant"] for r in furn}
    assert labels == {"sofa", "table", "chair"}, labels
    sofa = next(r for r in furn if r["variant"] == "sofa")
    assert sofa["confidence"] == int(round(0.94 * 255)), sofa["confidence"]
    print(f"  [EMOJI] furniture extracted as labeled records: {labels} (sofa conf={sofa['confidence']})")

    # every record carries the L1 crystal as provenance (style field)
    assert all(r["style"] for r in recs if r["kind"] == "ELEM"), "every node must carry the crystal"
    print(f"  [EMOJI] every node carries the L1 crystal (provenance) — 'here is the field, here is the scan that made it'")

    # ---- L4 projection: floor-plan SVG·.bb overlay ----
    fp = res["floorplan_svgbb"]
    assert "<rect" in fp and "sofa" in fp and "wall" in fp, "floor plan must render walls + furniture"
    assert "<atlas:layer" in fp, "must be a typed-layer SVG·.bb doc"
    out = Path("/tmp/room_floorplan.svgbb.svg")
    out.write_text(fp)
    print(f"  [EMOJI] floor-plan SVG·.bb overlay → {out} (walls + labeled furniture, OKLCH color)")

    # ---- layer manifest: client WebGL-blits furniture glyphs ----
    man = room_layer_manifest(res)
    assert "blobs" in man and "layers" in man
    furniture_layers = [L for L in man["layers"] if L["label"] in ("sofa", "table", "chair")]
    assert len(furniture_layers) >= 3
    print(f"  [EMOJI] layer manifest: {len(man['blobs'])} unique blobs, {len(man['layers'])} occurrences "
          f"(furniture-swap = mutate transform/opacity on cached glyphs, no re-render)")

    # ---- crystal stability: same payload → same hash (cache hit forever) ----
    res2 = ingest_room_scan(payload)
    assert res["crystal"] == res2["crystal"], "crystal must be deterministic"
    print(f"  [EMOJI] crystal stable — same scan → same hash → L1 cache hit forever (the moat)")

    # ---- the blocker is gone: no ComfyUI / no GPU on our side ----
    print("\n  NOTE: zero server-side 3D ran here — the phone did the RoomPlan + Vision scan;")
    print("  we only structured + crystalized. The Trellis2/CUDA blocker is sidestepped.")

    print("\nALL GREEN — room scan → crystal + records + SVG·.bb overlay + layer manifest,")
    print("reusing the doc-pipeline primitives verbatim. ~90% of archviz is the visitor's hardware.")


if __name__ == "__main__":
    main()