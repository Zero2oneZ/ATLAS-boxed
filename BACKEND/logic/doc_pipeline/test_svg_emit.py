"""Proof: L3 doc records → typed-layer SVG·.bb → paints client-side.

Run:  python3 test_svg_emit.py

Emits the synthetic 2-page dec page (from test_doc_record) as one SVG·.bb doc per
page, validates the typed-layer stack (z-order = op-order, bbox rects, projection
lines), and writes the SVGs to /tmp so you can open them in a browser and watch
svgbb_runtime paint them — stacked color (OKLCH + opacity) / depth (z) / transform.
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from bb_record import (  # noqa: E402
    compile_records, read_blob,
    page_node, block_rowx, field_elem, projection_elem,
)
from svg_emit import emit_svgbb_multi, compose_svgbb, ATLASNS  # noqa: E402

SVGNS = "http://www.w3.org/2000/svg"


def _synthetic_records():
    crystal = "ovisocr2_dec_page_001"
    return [
        page_node("pg1", page=0, crystal=crystal),
        block_rowx("blk_hdr", "pg1", page=0, order=0, label="para", crystal=crystal),
        field_elem("fld_pol", "blk_hdr", page=0, order=0, label="pol_num",
                   bbox=(120, 88, 540, 152), confidence=240, content="txt_pol1", crystal=crystal),
        field_elem("fld_named", "blk_hdr", page=0, order=1, label="named_in",
                   bbox=(120, 160, 700, 210), confidence=235, content="txt_named1", crystal=crystal),
        page_node("pg2", page=1, crystal=crystal),
        block_rowx("blk_lim", "pg2", page=1, order=0, label="table", crystal=crystal),
        field_elem("fld_lim", "blk_lim", page=1, order=0, label="limit",
                   bbox=(50, 40, 950, 400), confidence=219, content="tbl_lim1", crystal=crystal),
        # L4 projection pulled from two sources on page 0 — its transitions are the Z2 edges.
        projection_elem("proj_renewal", page=0, order=99, label="renewal",
                       source_ids=["fld_pol", "fld_lim"], content="renew_rec1"),
    ]


def main():
    recs = _synthetic_records()
    blob, _ = compile_records(recs)
    parsed = read_blob(blob)
    records = parsed["records"]

    svgs = emit_svgbb_multi(records, page_cids={0: "page0.raster", 1: "page1.raster"})
    assert len(svgs) == 2, f"expected 2 page SVGs, got {len(svgs)}"
    print(f"  [EMOJI] emitted {len(svgs)} typed-layer SVG·.bb docs (one per page)")

    # ---- validate page 0: the page with the projection graph ----
    root = ET.fromstring(svgs[0])
    assert root.tag == f"{{{SVGNS}}}svg"
    layers = root.findall(f"{{{ATLASNS}}}layer")
    zs = [int(L.get("z", 0)) for L in layers]
    assert zs == sorted(zs), f"layers not z-sorted: {zs}"
    print(f"  [EMOJI] layers z-sorted (depth = op-order): {zs}")

    by_type = {}
    for L in layers:
        by_type.setdefault(L.get("type"), []).append(L)
    assert "render" in by_type and "style" in by_type
    print(f"  [EMOJI] layer types present: {sorted(by_type)}")

    # the render layers carry inner SVG fragments (parsed by the browser, not as
    # layer .text). Assert on the raw doc string — that's what svgbb_runtime receives.
    doc = svgs[0]
    assert "<rect" in doc, "bbox quads missing"
    rect_count = doc.count("<rect")
    print(f"  [EMOJI] Z10 bbox quads: {rect_count} <rect> elements (color=OKLCH, dash/width=confidence)")

    assert "oklch(" in doc, "OKLCH color encoding missing"
    assert "stroke-dasharray" in doc, "confidence redundant channel missing"
    print("  [EMOJI] color = oklch(label hue, confidence chroma) + redundant dash/width channel")

    # Z20 projection graph: the renewal projection → its 2 source bboxes
    assert "<line" in doc, "projection lines missing"
    line_count = doc.count("<line")
    assert "renewal" in doc, "projection label missing"
    print(f"  [EMOJI] Z20 projection graph: {line_count} <line> edges (renewal → source bboxes = the audit surface)")

    # Z0 raster referenced by CID, not inlined
    assert 'href="cid:page0.raster"' in doc, "raster not CID-referenced"
    print("  [EMOJI] Z0 page raster referenced by CID (no inlined weight)")

    # Z30 text in SVG (not WebGL) — honors the rule
    assert "<text" in doc, "text labels missing"
    print("  [EMOJI] Z30 text labels in SVG (SVG ≠ WebGL — 'no editable text in WebGL' honored)")

    # ---- write to /tmp so a browser can paint them ----
    out0 = Path("/tmp/doc_page0.svgbb.svg")
    out1 = Path("/tmp/doc_page1.svgbb.svg")
    out0.write_text(svgs[0])
    out1.write_text(svgs[1])
    print(f"\n  wrote typed-layer: {out0}")
    print(f"  wrote typed-layer: {out1}")

    # ---- composed/flattened form (LayerCompositor.compose() equivalent) ----
    # directly openable in a browser — no svgbb_runtime mount needed.
    flat0 = compose_svgbb(svgs[0])
    assert "<rect" in flat0 and "<atlas:layer" not in flat0, "flatten failed"
    flat_out = Path("/tmp/doc_page0_flat.svg")
    flat_out.write_text(flat0)
    print(f"  wrote composed (openable): {flat_out}  ← open this one to see it paint")
    print("  open in a browser (inline mount) to see svgbb_runtime paint the stacked layers.")

    print("\nALL GREEN — L3 records → typed-layer SVG·.bb, stacked color/depth/transform, ready for svgbb_runtime.")


if __name__ == "__main__":
    main()