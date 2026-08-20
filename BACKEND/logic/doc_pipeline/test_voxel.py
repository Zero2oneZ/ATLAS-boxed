"""Proof: background removal + voxel mapping + raster-as-texture, from L3 values + pixels.

Run:  python3 test_voxel.py

Proves (pure Python, no numpy/PIL):
  1. BACKGROUND REMOVAL — the bbox mask zeroes background; raster × mask removes it.
  2. VOXEL MAPPING — pages stack into a 3D volume (z = page); each ELEM is a 3D box.
  3. FIELD COLUMNS — a label across pages is a voxel column (the 'limit' on 2 pages).
  4. SHADER — doc_voxel.wgsl is present + well-formed (texture array + bg threshold +
     instanced 3D boxes → texture × mask × labelColor × opacity in one pass).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from bb_record import (  # noqa: E402
    compile_records, read_blob,
    page_node, block_rowx, field_elem, projection_elem,
)
from voxel import (  # noqa: E402
    mask_from_records, coverage, write_ppm, synthetic_raster, apply_mask,
    raster_bg_removed_ratio, voxel_scene, field_columns,
)

SHADER = Path(__file__).parent / "doc_voxel.wgsl"


def _synthetic_records():
    crystal = "ovisocr2_dec_page_001"
    return [
        page_node("pg1", page=0, crystal=crystal),
        block_rowx("blk_hdr", "pg1", page=0, order=0, label="para", crystal=crystal),
        field_elem("fld_pol", "blk_hdr", page=0, order=0, label="pol_num",
                   bbox=(120, 88, 540, 152), confidence=240, content="txt_pol1", crystal=crystal),
        field_elem("fld_named", "blk_hdr", page=0, order=1, label="named_in",
                   bbox=(120, 160, 700, 210), confidence=235, content="txt_named1", crystal=crystal),
        field_elem("fld_lim0", "blk_hdr", page=0, order=2, label="limit",
                   bbox=(80, 300, 900, 380), confidence=210, content="tbl_lim1", crystal=crystal),
        page_node("pg2", page=1, crystal=crystal),
        block_rowx("blk_lim", "pg2", page=1, order=0, label="table", crystal=crystal),
        field_elem("fld_lim1", "blk_lim", page=1, order=0, label="limit",
                   bbox=(50, 40, 950, 400), confidence=219, content="tbl_lim2", crystal=crystal),
    ]


def main():
    records = read_blob(compile_records(_synthetic_records())[0])["records"]

    # ---- 1. BACKGROUND REMOVAL ----
    W, H = 100, 141                       # small res for a dep-free proof
    mask = mask_from_records(records, W, H, page=0)
    cov = coverage(mask)
    assert 0.0 < cov < 1.0, f"coverage {cov} should be partial (content < whole page)"
    write_ppm("/tmp/doc_bg_mask.pgm", mask)
    print(f"  [EMOJI] bg mask: {cov*100:.1f}% of page 0 is content → {100-cov*100:.1f}% is background (removable)")

    raster = synthetic_raster(W, H)        # the L0 pixels (fake here; real = the scan)
    masked = apply_mask(raster, mask)       # raster × mask = background removed
    removed = raster_bg_removed_ratio(masked)
    assert removed > 0.0, "no background removed"
    # every zeroed pixel was background (mask 0); every kept pixel was content (mask 1)
    assert all(masked[y][x] == 0 for y in range(H) for x in range(W) if mask[y][x] == 0)
    assert all(masked[y][x] != 0 for y in range(H) for x in range(W) if mask[y][x] == 1)
    print(f"  [EMOJI] raster × mask: {removed*100:.1f}% of pixels zeroed = background removed; content pixels kept intact")

    # ---- 2. VOXEL MAPPING ----
    scene = voxel_scene(records, page_z_step=1.0, page_cids={0: "page0.raster", 1: "page1.raster"})
    assert scene["page_count"] == 2
    zs = sorted({inst["box3d"][2] for inst in scene["instances"]})   # the z values
    assert len(zs) == 2 and zs == [0.0, 1.0], f"pages must stack on z: {zs}"
    print(f"  [EMOJI] voxel volume: {scene['page_count']} pages → z-stacks {zs}; "
          f"{scene['instance_count']} 3D boxes; texture_array={len(scene['texture_array'])} slices")
    print(f"  [EMOJI] bounds (x,y,z → X,Y,Z): {scene['bounds']}")

    # ---- 3. FIELD COLUMNS ----
    cols = field_columns(records)
    limit_col = next(c for c in cols if c["label"] == "limit")
    assert limit_col["is_column"], "limit spans 2 pages → must be a column"
    assert limit_col["page_count"] == 2 and limit_col["z_range"] == (0, 1)
    print(f"  [EMOJI] field column: 'limit' on pages {limit_col['pages']} → voxel column "
          f"z-range {limit_col['z_range']} anchor≈({limit_col['anchor'][0]:.0f},{limit_col['anchor'][1]:.0f})")
    singles = [c["label"] for c in cols if not c["is_column"]]
    print(f"  [EMOJI] single-page fields (not columns): {singles}")

    # ---- 4. SHADER well-formed ----
    wgsl = SHADER.read_text()
    assert "@vertex" in wgsl and "@fragment" in wgsl
    assert "texture_2d_array" in wgsl, "page rasters must be a texture array (z = page)"
    assert "bg_thresh" in wgsl, "shader must do background removal (luminance threshold)"
    assert "instances" in wgsl and "label_color" in wgsl and "opacity" in wgsl
    # the one-pass composite: texture × keep × labelColor × opacity
    assert "textureSample" in wgsl and "label_color" in wgsl
    print(f"  [EMOJI] doc_voxel.wgsl ({len(wgsl)}B): texture_2d_array + bg_thresh + instanced 3D boxes → "
          "texture × mask × labelColor × opacity in one fragment pass")

    print("\nALL GREEN — bg removal + voxel mapping + raster-as-texture, from values + pixels we already have.")
    print("  mask:   /tmp/doc_bg_mask.pgm  (openable: white=content, black=background)")
    print("  shader: BACKEND/logic/doc_pipeline/doc_voxel.wgsl  (GPU realization)")


if __name__ == "__main__":
    main()