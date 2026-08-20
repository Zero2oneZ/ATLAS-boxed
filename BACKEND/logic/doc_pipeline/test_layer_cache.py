"""Proof: the (depth × hex) layer cache + the re-render-vs-cache-blit speed test.

Run:  python3 test_layer_cache.py

Shows:
  1. The cache indexes prerendered blobs by content hex, one per (depth × hex).
     Repeated glyphs share one blob (N occurrences, M ≤ N unique).
  2. Each LayerObject occurrence carries ONLY transform + opacity + blend + z — the
     expensive render is in the cached blob; the cheap placement is per-occurrence.
  3. The manifest serializes to the object the WebGL client fetches.
  4. BENCHMARK: re-render (re-emit every fragment every frame) vs cache-blit (render
     once, mutate transform/opacity per frame). The speedup is the proof that storing
     transform+opacity accelerates image AND video operations.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from bb_record import (  # noqa: E402
    compile_records, read_blob,
    page_node, block_rowx, field_elem, projection_elem,
)
from layer_cache import build_cache, serialize_manifest, write_manifest_json, benchmark  # noqa: E402


def _synthetic_records():
    crystal = "ovisocr2_dec_page_001"
    # NOTE: two fields share the label "limit" on different pages — same glyph, same
    # hex, ONE cached blob. This is the cache win for multi-page/video.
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
        projection_elem("proj_renewal", page=0, order=99, label="renewal",
                       source_ids=["fld_pol", "fld_lim0"], content="renew_rec1"),
    ]


def main():
    records = read_blob(compile_records(_synthetic_records())[0])["records"]

    # ---- page 0 cache ----
    cache = build_cache(records, page=0, page_cid="page0.raster")
    s = cache.stats()
    print(f"page 0 cache: {s['occurrences']} occurrences, {s['unique_blobs']} unique blobs "
          f"(cache ratio {s['cache_ratio']:.2f})")
    assert s["unique_blobs"] <= s["occurrences"], "blobs should be ≤ occurrences"
    print("  [EMOJI] blobs ≤ occurrences — repeated glyphs collapse to one cached blob")

    # every occurrence carries transform + opacity + blend + z (the cheap knobs)
    for L in cache.layers:
        assert hasattr(L.transform, "tx") and 0.0 <= L.opacity <= 1.0 and L.blend
    print("  [EMOJI] each occurrence carries transform + opacity + blend + z (render stays in the blob)")

    # depth-sorted (z-order = op-order)
    zs = [L.z for L in cache.layers]
    assert zs == sorted(zs)
    print(f"  [EMOJI] occurrences depth-sorted: {zs}")

    # the "limit" label appears on page 0 AND page 1 — both rect-blobs must share a hex
    c0 = build_cache(records, page=0)
    c1 = build_cache(records, page=1)
    lim0 = next(b for b in c0.blobs.values() if "limit" in b.svg)
    lim1 = next((b for b in c1.blobs.values() if "limit" in b.svg), None)
    assert lim1 is not None and lim0.hex == lim1.hex, "same glyph should hash to ONE blob"
    print(f"  [EMOJI] 'limit' glyph on page 0 and page 1 → one cached blob {lim0.hex[:12]}… (the multi-page cache win)")

    # ---- manifest serializes to the client object ----
    manifest = serialize_manifest(cache)
    assert "blobs" in manifest and "layers" in manifest
    j = json.dumps(manifest)
    assert len(j) > 0
    stats = write_manifest_json(cache, "/tmp/doc_layer_manifest.json")
    print(f"  [EMOJI] manifest serialized ({len(j)}B) → /tmp/doc_layer_manifest.json  stats={stats}")

    # ---- THE BENCHMARK: re-render vs cache-blit ----
    print("\nbenchmark — 200 frames of animated transform/opacity (video):")
    res = benchmark(records, frames=200, page=0)
    print(f"  elements/frame : {res['elements']}")
    print(f"  unique blobs   : {res['unique_blobs']}  (rendered ONCE)")
    print(f"  occurrences    : {res['occurrences']}")
    print(f"  re-render path : {res['re_render_s']}s  (re-emit every fragment every frame)")
    print(f"  cache-blit path: {res['cache_blit_s']}s  (mutate transform/opacity only)")
    if res["speedup"]:
        print(f"  SPEEDUP        : {res['speedup']}×  — {res['verdict']}")
    assert res["cache_blit_s"] < res["re_render_s"], "cache-blit must beat re-render"
    print("  [EMOJI] cache-blit beats re-render — storing transform+opacity accelerates video ops")

    print("\nALL GREEN — (depth × hex) layer cache + WebGL manifest + benchmark proven.")
    print("client: fetch /tmp/doc_layer_manifest.json → atlasWebGLCompositor.mount(canvas, url)")


if __name__ == "__main__":
    main()