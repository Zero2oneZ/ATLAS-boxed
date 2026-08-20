"""test_store.py — unit tests for genesis_chain/store.py.

Run: python3 -m pytest BACKEND/logic/genesis_chain/test_store.py -v
Or: python3 BACKEND/logic/genesis_chain/test_store.py
"""
import json, os, tempfile

# Point the store at a temp DB for isolation
os.environ["GENESIS_CHAIN_DB"] = os.path.join(tempfile.gettempdir(), "genesis_chain_test.sqlite")

from store import ChainStore, _canonical, _derive_key

GENESIS_HASH = "abcd1234" * 8  # 64 hex chars
HW = {"cpu": "AMD Ryzen 9", "cores": 16, "ram_gb": 64}
IDENTITY_PUB = "ed25519_pubkey_hex"


def _fresh_store():
    # remove temp DB so each test is clean
    try:
        os.remove(os.environ["GENESIS_CHAIN_DB"])
    except FileNotFoundError:
        pass
    return ChainStore()


# ── genesis ──

def test_genesis_creates_first_link():
    s = _fresh_store()
    link = s.genesis(GENESIS_HASH, HW, IDENTITY_PUB)
    assert link["hash"] == s._compute_hash({
        "hw": HW, "identity_pubkey": IDENTITY_PUB,
        "created_at": link["created_at"], "prev": "0" * 64,
    })
    assert link["prev_hash"] == "0" * 64


def test_latest_returns_tip():
    s = _fresh_store()
    s.genesis(GENESIS_HASH, HW, IDENTITY_PUB)
    tip = s.latest(GENESIS_HASH)
    assert tip is not None
    assert tip["prev_hash"] == "0" * 64


# ── append / chain ──

def test_append_ratchet():
    s = _fresh_store()
    s.genesis(GENESIS_HASH, HW, IDENTITY_PUB)
    l1 = s.append(GENESIS_HASH, {"work_id": "job-1", "vram_seconds": 100})
    l2 = s.append(GENESIS_HASH, {"work_id": "job-2", "vram_seconds": 200})
    # l1 links to genesis, l2 links to l1, and the tip is l2
    assert l1["prev_hash"] != l1["hash"]
    assert l2["prev_hash"] == l1["hash"]
    assert s.latest(GENESIS_HASH)["hash"] == l2["hash"]


def test_get_by_hash():
    s = _fresh_store()
    g = s.genesis(GENESIS_HASH, HW, IDENTITY_PUB)
    fetched = s.get(g["hash"])
    assert fetched is not None
    assert fetched["hash"] == g["hash"]


# ── verify ──

def test_verify_clean_chain():
    s = _fresh_store()
    s.genesis(GENESIS_HASH, HW, IDENTITY_PUB)
    s.append(GENESIS_HASH, {"work_id": "job-1"})
    s.append(GENESIS_HASH, {"work_id": "job-2"})
    result = s.verify(GENESIS_HASH)
    assert result["ok"] is True
    assert result["links_verified"] == 3


def test_verify_detects_tamper():
    s = _fresh_store()
    s.genesis(GENESIS_HASH, HW, IDENTITY_PUB)
    s.append(GENESIS_HASH, {"work_id": "job-1"})
    # manually corrupt the DB
    with s._db() as db:
        db.execute("UPDATE chain_links SET hash = 'deadbeef' * 8 WHERE id = 2")
        db.commit()
    result = s.verify(GENESIS_HASH)
    assert result["ok"] is False
    assert "hash mismatch" in result["error"]


# ── proofs ──

def test_prove_and_verify():
    s = _fresh_store()
    g = s.genesis(GENESIS_HASH, HW, IDENTITY_PUB)
    payload = b'{"config_update":true}'
    proof = s.prove(g["hash"], payload, direction="droplet->client")
    ok = s.verify_proof(g["hash"], payload, proof["nonce"],
                        proof["hmac"], direction="droplet->client", ts=proof["ts"])
    assert ok["ok"] is True


def test_verify_fails_on_bad_hmac():
    s = _fresh_store()
    g = s.genesis(GENESIS_HASH, HW, IDENTITY_PUB)
    ok = s.verify_proof(g["hash"], b"x", "nonce", "badhmac",
                        direction="droplet->client", ts=None)
    assert ok["ok"] is False


def test_timestamp_window_rejection():
    s = _fresh_store()
    g = s.genesis(GENESIS_HASH, HW, IDENTITY_PUB)
    payload = b"test"
    proof = s.prove(g["hash"], payload)
    ok = s.verify_proof(g["hash"], payload, proof["nonce"],
                        proof["hmac"], ts=proof["ts"] - 400, window_seconds=300)
    assert ok["ok"] is False
    assert "timestamp outside window" in ok["error"]


# ── checkpoint / prune ──

def test_checkpoint_idempotent():
    s = _fresh_store()
    s.genesis(GENESIS_HASH, HW, IDENTITY_PUB)
    for i in range(5):
        s.append(GENESIS_HASH, {"i": i})
    cps = s.checkpoint(GENESIS_HASH, every=2)
    # genesis + 5 links; every=2 → positions 2 and 4 checkpointed (genesis pos 0 never)
    assert len(cps) == 2
    cps2 = s.checkpoint(GENESIS_HASH, every=2)
    assert len(cps2) == 2  # idempotent


def test_prune_keeps_boundary():
    s = _fresh_store()
    s.genesis(GENESIS_HASH, HW, IDENTITY_PUB)
    for i in range(10):
        s.append(GENESIS_HASH, {"i": i})
    before = len(s.list_links(GENESIS_HASH))
    # prune before link id 6 (keep 6,7,8,9,10 + genesis = 6 rows)
    result = s.prune(GENESIS_HASH, before_link_id=6)
    after = len(s.list_links(GENESIS_HASH))
    assert before == 11
    assert after == 6  # genesis is kept implicitly (prune deletes id < 6; ids 1..11, genesis=1)
    assert result["boundary_link_id"] == 6


# ── helpers ──

def test_canonical_determinism():
    a = _canonical({"b": 2, "a": 1})
    b = _canonical({"a": 1, "b": 2})
    assert a == b
    assert a == '{"a":1,"b":2}'


def test_derive_key_length():
    key = _derive_key("a" * 64, "droplet->client")
    assert len(key) == 32


# ── run standalone ─────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    tests = [
        test_genesis_creates_first_link,
        test_latest_returns_tip,
        test_append_ratchet,
        test_get_by_hash,
        test_verify_clean_chain,
        test_verify_detects_tamper,
        test_prove_and_verify,
        test_verify_fails_on_bad_hmac,
        test_timestamp_window_rejection,
        test_checkpoint_idempotent,
        test_prune_keeps_boundary,
        test_canonical_determinism,
        test_derive_key_length,
    ]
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
