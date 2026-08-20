"""artifacts/test_store.py — tests for the pluggable-artifact store.

Run: python3 BACKEND/logic/artifacts/test_store.py
(no pytest needed — plain asserts + __main__ runner, same style as genesis_chain)

Covers:
  - mint → plug with the correct profile completes
  - plug with the wrong profile fails
  - transfer re-cuts the lock (old lane stops completing, new lane completes)
  - the nx metadata block round-trips through the SVG without disturbing the face
"""
import os, sys, tempfile

# Isolated temp DBs BEFORE loading the modules under test.
_TMP = tempfile.mkdtemp(prefix="artifacts_test_")
os.environ["ARTIFACTS_DB"] = os.path.join(_TMP, "artifacts.sqlite")
os.environ["GENESIS_CHAIN_DB"] = os.path.join(_TMP, "genesis_chain.sqlite")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import store as artifact_store
import svg as nx_svg

ChainStore = artifact_store.ChainStore  # loaded by file location inside store.py

FACE = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        '<rect width="64" height="64" fill="#0b0e14"/>'
        '<circle cx="32" cy="32" r="18" fill="#7ee0a3"/>'
        '<text x="32" y="58" font-size="8" text-anchor="middle" fill="#e6e6e6">TICKET</text>'
        '</svg>')
PAYLOAD = {"kind": "ticket", "event": "atlas-launch", "seat": "A7"}
SALT = "client-side-reveal-key-0123456789abcdef"


def _fresh():
    """A clean chain + artifact store with two profiles: lane A (owner) and lane B."""
    for p in (os.environ["ARTIFACTS_DB"], os.environ["GENESIS_CHAIN_DB"]):
        try:
            os.remove(p)
        except FileNotFoundError:
            pass
    chain = ChainStore(db_path=os.environ["GENESIS_CHAIN_DB"])
    ga = chain.genesis("a" * 64, {"dev": "A"}, "pubkey_A")
    gb = chain.genesis("b" * 64, {"dev": "B"}, "pubkey_B")
    arts = artifact_store.ArtifactStore(chain=chain, db_path=os.environ["ARTIFACTS_DB"])
    return chain, arts, ga, gb


# ── mint / plug ──

def test_mint_plug_correct_profile_completes():
    chain, arts, ga, gb = _fresh()
    rec = arts.mint(ga["hash"], FACE, PAYLOAD, SALT)
    # record shape: cid, commit, genesis prefix, issued
    assert rec["cid"] == artifact_store.compute_cid(FACE)
    assert rec["commit"] == artifact_store.compute_commit(PAYLOAD, SALT)
    assert rec["genesis_prefix"] == ("a" * 64)[:16]
    assert isinstance(rec["issued"], int) and rec["issued"] > 0
    # salt never stored raw
    assert SALT not in str(rec)
    assert rec["salt_commit"] == artifact_store._sha256_hex(SALT)
    # the lock completes against the owner's lane tip (the mint link itself)
    result = arts.plug(rec["cid"], rec["lock_link"])
    assert result["complete"] is True
    # genesis chain got the mint link appended and still verifies
    assert chain.verify("a" * 64)["ok"] is True
    assert chain.verify("a" * 64)["links_verified"] == 2


def test_plug_wrong_profile_fails():
    chain, arts, ga, gb = _fresh()
    rec = arts.mint(ga["hash"], FACE, PAYLOAD, SALT)
    # docked into profile B's tip → different hash → dead
    wrong = arts.plug(rec["cid"], gb["hash"])
    assert wrong["complete"] is False
    # even the owner's OLD tip (pre-mint genesis link) no longer completes
    stale = arts.plug(rec["cid"], ga["hash"])
    assert stale["complete"] is False


def test_salt_changes_commit():
    _, arts, ga, _ = _fresh()
    r1 = arts.mint(ga["hash"], FACE, PAYLOAD, SALT)
    assert r1["commit"] != artifact_store.compute_commit(PAYLOAD, "wrong-salt")
    # plugging is about the lane tip, and the ledger hash binds commit→lane
    assert arts.plug(r1["cid"], r1["lock_link"])["complete"] is True


# ── transfer ──

def test_transfer_recuts_lock():
    chain, arts, ga, gb = _fresh()
    rec = arts.mint(ga["hash"], FACE, PAYLOAD, SALT)
    old_lock = rec["lock_link"]

    moved = arts.transfer(rec["cid"], from_lane=old_lock, to_lane=gb["hash"])
    assert moved["owner_lane"] == "b" * 64
    assert moved["lock_link"] != old_lock
    assert moved["ledger_hash"] != rec["ledger_hash"]
    # commit is stable across transfer — same payload, same salt
    assert moved["commit"] == rec["commit"]

    # old owner's lane tip is dead; new owner's lock completes
    assert arts.plug(rec["cid"], old_lock)["complete"] is False
    assert arts.plug(rec["cid"], moved["lock_link"])["complete"] is True

    # the transfer link landed on the NEW owner's chain
    assert chain.verify("b" * 64)["links_verified"] == 2
    # ledger shows mint + transfer
    rows = arts.ledger(rec["cid"])
    assert [r["kind"] for r in rows] == ["mint", "transfer"]
    assert rows[1]["from_lane"] == "a" * 64
    assert rows[1]["to_lane"] == "b" * 64


def test_transfer_rejects_non_owner():
    _, arts, ga, gb = _fresh()
    rec = arts.mint(ga["hash"], FACE, PAYLOAD, SALT)
    # B cannot transfer A's artifact — B's tip doesn't complete the lock
    try:
        arts.transfer(rec["cid"], from_lane=gb["hash"], to_lane=gb["hash"])
    except ValueError as e:
        assert "not the lane" in str(e)
    else:
        raise AssertionError("transfer from a non-owner lane must refuse")


# ── verify ──

def test_verify_returns_ledger_proof():
    _, arts, ga, gb = _fresh()
    rec = arts.mint(ga["hash"], FACE, PAYLOAD, SALT)
    arts.transfer(rec["cid"], from_lane=rec["lock_link"], to_lane=gb["hash"])
    proof = arts.verify(rec["cid"])
    assert proof["ok"] is True
    assert [l["kind"] for l in proof["links"]] == ["mint", "transfer"]
    assert all(l["ok"] for l in proof["links"])
    assert proof["chain"]["ok"] is True
    assert proof["owner_lane"] == "b" * 64


def test_verify_unknown_cid():
    _, arts, _, _ = _fresh()
    proof = arts.verify("f" * 64)
    assert proof["ok"] is False
    assert proof["error"] == "unknown artifact"


# ── svg metadata round-trip ──

def test_svg_metadata_roundtrip():
    _, arts, ga, _ = _fresh()
    rec = arts.mint(ga["hash"], FACE, PAYLOAD, SALT)
    nx = {"cid": rec["cid"], "commit": rec["commit"],
          "genesis": rec["genesis_prefix"], "issued": rec["issued"]}

    plugged = nx_svg.embed(FACE, nx)
    out = nx_svg.extract(plugged)
    assert out == nx

    # the picture is untouched: stripping the nx block restores the face byte-for-byte
    assert nx_svg.strip_metadata(plugged) == FACE
    # so the face's cid survives embedding
    assert artifact_store.compute_cid(nx_svg.strip_metadata(plugged)) == rec["cid"]


def test_svg_embed_replaces_existing_nx_block():
    nx1 = {"cid": "1" * 64, "commit": "c1", "genesis": "g1", "issued": 1}
    nx2 = {"cid": "2" * 64, "commit": "c2", "genesis": "g2", "issued": 2}
    once = nx_svg.embed(FACE, nx1)
    twice = nx_svg.embed(once, nx2)
    assert nx_svg.extract(twice) == nx2
    assert twice.count("<metadata>") == 1  # replaced, not duplicated


def test_svg_embed_values_with_xml_chars():
    nx = {"cid": "x" * 64, "commit": "a&b<c>", "genesis": "g", "issued": 3}
    plugged = nx_svg.embed(FACE, nx)
    assert nx_svg.extract(plugged) == nx
    assert "<c>" not in plugged.split("<metadata>", 1)[1].split("</metadata>", 1)[0]


def test_svg_extract_empty_when_absent():
    assert nx_svg.extract(FACE) is None
    assert nx_svg.strip_metadata(FACE) == FACE


# ── run standalone ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = failed = 0
    for t in tests:
        try:
            t()
            print(f"  ✓ {t.__name__}")
            passed += 1
        except AssertionError as e:
            print(f"  ✗ {t.__name__}: {e}")
            failed += 1
        except Exception as e:
            print(f"  ✗ {t.__name__}: {type(e).__name__}: {e}")
            failed += 1
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(0 if failed == 0 else 1)
