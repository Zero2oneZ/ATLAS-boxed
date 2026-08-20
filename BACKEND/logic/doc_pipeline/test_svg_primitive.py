"""Proof: the SVG primitive defaults to depth + color value, stacked + self-loading.

Run:  python3 test_svg_primitive.py

Proves:
  1. emit_depth_color_svg() is the DEFAULT — every element carries data-z (depth) +
     data-color (its OKLCH value); no element lacks either.
  2. depths stack in <g class="depth" data-z="N"> groups; the raster (all pixels of
     all colors at that depth) is the <image> in each group.
  3. load_depth_color_svg() reads depth+color straight off the SVG — self-describing,
     no external manifest needed.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from bb_record import (  # noqa: E402
    compile_records, read_blob,
    page_node, block_rowx, field_elem, projection_elem,
)
from svg_primitive import emit_depth_color_svg, load_depth_color_svg, depth_color_summary  # noqa: E402


def _synthetic_records():
    crystal = "scan_001"
    return [
        page_node("pg1", page=0, crystal=crystal),
        block_rowx("blk0", "pg1", page=0, order=0, label="para", crystal=crystal),
        field_elem("fld_pol", "blk0", page=0, order=0, label="pol_num",
                   bbox=(120, 88, 540, 152), confidence=240, content="t1", crystal=crystal),
        field_elem("fld_named", "blk0", page=0, order=1, label="named_in",
                   bbox=(120, 160, 700, 210), confidence=235, content="t2", crystal=crystal),
        page_node("pg2", page=1, crystal=crystal),
        block_rowx("blk1", "pg2", page=1, order=0, label="table", crystal=crystal),
        field_elem("fld_lim", "blk1", page=1, order=0, label="limit",
                   bbox=(50, 40, 950, 400), confidence=219, content="t3", crystal=crystal),
    ]


def main():
    records = read_blob(compile_records(_synthetic_records())[0])["records"]

    svg = emit_depth_color_svg(records, page_cids={0: "page0.raster", 1: "page1.raster"})
    out = Path("/tmp/doc_depth_color.svg")
    out.write_text(svg)

    # ---- 1. DEFAULT: every element carries depth + color value ----
    items = load_depth_color_svg(svg)
    assert items, "no depth+color elements loaded"
    assert all(it["z"] is not None and it["color"] for it in items), \
        "every element must carry data-z + data-color (the default primitive)"
    print(f"  [EMOJI] DEFAULT: all {len(items)} elements carry data-z (depth) + data-color (value)")

    # ---- 2. depths stack; raster = all pixels of all colors per depth ----
    summary = depth_color_summary(svg)
    assert summary["depths"] == [0, 1], f"expected 2 stacked depths, got {summary['depths']}"
    assert summary["elements_per_depth"][0] >= 2 and summary["elements_per_depth"][1] >= 1
    print(f"  [EMOJI] depths stacked: {summary['depths']} → elements/depth {summary['elements_per_depth']}")
    assert 'href="cid:page0.raster"' in svg and 'href="cid:page1.raster"' in svg, \
        "each depth must carry its raster (all pixels of all colors)"
    print("  [EMOJI] each depth carries its <image> raster (all pixels of all colors at that z)")
    print(f"  [EMOJI] {summary['unique_color_values']} unique color values across the stack")

    # ---- 3. self-describing: depth+color load straight off the SVG ----
    rect_items = [it for it in items if it["tag"] == "rect"]
    sample = next(it for it in rect_items if it["label"] == "pol_num")
    assert sample["z"] == 0 and sample["color"].startswith("oklch(") and sample["conf"] == 240
    print(f"  [EMOJI] self-loading: pol_num → z={sample['z']} color={sample['color'][:22]}… conf={sample['conf']} bbox={sample['bbox']}")
    # the raster elements load too (data-color="raster")
    raster_items = [it for it in items if it["color"] == "raster"]
    assert len(raster_items) == 2, "both depth rasters must load"
    print(f"  [EMOJI] raster layers load as data-color=\"raster\" at z={[r['z'] for r in raster_items]}")

    assert svg.count('data-type="depth-color-svg"') == 1
    print(f"\n  wrote: {out}  ← open to see the stacked depth+color SVG")
    print("\nALL GREEN — the SVG primitive defaults to depth + color value, stacked + self-loading.")


if __name__ == "__main__":
    main()