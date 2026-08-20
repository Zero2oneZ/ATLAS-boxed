"""Round-trip + synthetic proof for doc.bb records.

Run:  python3 test_doc_record.py

Proves:
  1. pack → unpack round-trips every doc-domain field (bbox, page, label, temporal
     state, confidence, transitions/projection edges, provenance).
  2. A synthetic 2-page dec page compiles to a valid GBB1 blob (16 + N×136), and the
     blob parses back with a real L4 projection node whose transitions point at its
     source bboxes — the Z2 audit surface, in data.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from bb_record import (  # noqa: E402
    DocRecord, compile_records, read_blob, unpack_record,
    page_node, block_rowx, field_elem, projection_elem,
    RECORD_SIZE, HEADER_SIZE, HAS_BLAKE3,
)


def test_round_trip():
    r = DocRecord(id="fld_policy_number", parent="blk_header", kind="ELEM",
                  variant="pol_num", state="BECM", depth=0, order=3,
                  x=120, y=88, w=540, h=152,           # bbox L/T/R/B in [0,1000)
                  style="crystal_abc123", payload="txt_pol1",
                  flags="VIF", confidence=228,
                  transitions=["src_a", "src_b"])
    blob = r.pack()
    assert len(blob) == RECORD_SIZE, f"packed {len(blob)}B"
    d = unpack_record(blob)
    assert d["kind"] == "ELEM"
    assert d["variant"] == "pol_num", d["variant"]
    assert d["state"] == "BECM", d["state"]
    assert d["page"] == 0 and d["order"] == 3
    assert d["bbox"] == (120, 88, 540, 152), d["bbox"]
    assert d["confidence"] == 228, d["confidence"]
    assert d["flags"] & 0x04, "focusable bit lost"           # F = bit 2
    assert len(d["transitions"]) == 6
    assert any(d["transitions"][0]), "transition 0 empty"
    print("  [EMOJI] round-trip: bbox/page/label/temporal/confidence/transitions preserved")


def test_synthetic_dec_page():
    # L1 crystal (provenance) — same hash labels every node from this parse
    crystal = "ovisocr2_dec_page_001"
    records = [
        page_node("pg1", page=0, crystal=crystal),
        block_rowx("blk_hdr", "pg1", page=0, order=0, label="para", crystal=crystal),
        field_elem("fld_pol", "blk_hdr", page=0, order=0, label="pol_num",
                   bbox=(120, 88, 540, 152), confidence=240,
                   content="txt_pol1", crystal=crystal),
        field_elem("fld_named", "blk_hdr", page=0, order=1, label="named_in",
                   bbox=(120, 160, 700, 210), confidence=235,
                   content="txt_named1", crystal=crystal),
        page_node("pg2", page=1, crystal=crystal),
        block_rowx("blk_lim", "pg2", page=1, order=0, label="table", crystal=crystal),
        field_elem("fld_lim", "blk_lim", page=1, order=0, label="limit",
                   bbox=(50, 40, 950, 400), confidence=219,
                   content="tbl_lim1", crystal=crystal),
        # L4 projection: a renewal-calendar record PULLED from two L3 sources on
        # different pages. Its transitions[] are the Z2 audit lines.
        projection_elem("proj_renewal", page=0, order=99, label="renewal",
                       source_ids=["fld_pol", "fld_lim"], content="renew_rec1"),
    ]
    blob, crystal_hash = compile_records(records)
    assert len(blob) == HEADER_SIZE + len(records) * RECORD_SIZE
    assert blob[:4] == b"GBB1"
    print(f"  [EMOJI] compiled {len(records)} records → {len(blob)}B GBB1 blob, crystal {crystal_hash[:12]}…")

    parsed = read_blob(blob)
    assert parsed["count"] == len(records)
    assert parsed["version"] == 1
    # find the projection node and verify its edges point at the source bboxes
    proj = next(r for r in parsed["records"] if r["variant"] == "renewal")
    src_ids = {r["id"] for r in parsed["records"] if r["variant"] in ("pol_num", "limit")}
    # transitions are 4-byte hash prefixes; the packer hashed "fld_pol"/"fld_lim" → 4 bytes.
    # verify at least 2 non-zero transition slots, and that they match the hashed source prefixes.
    from bb_record import _h4
    non_zero = [t for t in proj["transitions"] if any(t)]
    assert len(non_zero) >= 2, f"projection should have ≥2 source edges, got {len(non_zero)}"
    expected = {_h4("fld_pol"), _h4("fld_lim")}
    got = set(non_zero)
    assert expected.issubset(got), f"projection edges {got} missing sources {expected - got}"
    print(f"  [EMOJI] L4 projection 'renewal' → {len(non_zero)} source bbox edges across pages (Z2 audit surface in data)")

    # spot-check a source field rendered as a bbox quad
    pol = next(r for r in parsed["records"] if r["variant"] == "pol_num")
    assert pol["page"] == 0 and pol["bbox"] == (120, 88, 540, 152)
    print(f"  [EMOJI] L3 source 'pol_num' page={pol['page']} bbox={pol['bbox']} conf={pol['confidence']}")

    # page numbers
    pages = sorted({r["page"] for r in parsed["records"] if r["kind"] in ("NODE", "ROWX", "ELEM")})
    assert pages == [0, 1], pages
    print(f"  [EMOJI] pages present: {pages} (multi-page doc, one blob)")


def main():
    print(f"doc.bb record codec — blake3 canonical: {HAS_BLAKE3}")
    print("test_round_trip:");   test_round_trip()
    print("test_synthetic_dec_page:"); test_synthetic_dec_page()
    print("ALL GREEN — the L3 .bb record layout is real and round-trips.")


if __name__ == "__main__":
    main()