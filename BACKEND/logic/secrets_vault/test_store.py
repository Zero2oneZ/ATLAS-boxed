#!/usr/bin/env python3
"""tests for secrets_vault/store.py — run: .venv/bin/python3 BACKEND/logic/secrets_vault/test_store.py"""
import os, sys, json, tempfile, importlib.util
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="sv_test_"))
os.environ["SECRETS_VAULT_DIR"] = str(TMP)
os.environ["SECRETS_VAULT_PATH"] = str(TMP / "secrets.jsonl")
os.environ["SECRETS_VAULT_MASTER"] = str(TMP / "master.key")

spec = importlib.util.spec_from_file_location(
    "secrets_vault_store", str(Path(__file__).parent / "store.py"))
store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(store)

PASS = [0]; FAIL = [0]
def check(name, cond):
    if cond: PASS[0] += 1; print(f"  ✓ {name}")
    else: FAIL[0] += 1; print(f"  ✗ {name}")

def fresh():
    for f in TMP.glob("*"):
        f.unlink()
    # env is read at module import (already set above); no reload needed

# ── set/get round-trip ──
def test_set_get():
    fresh()
    r = store.set_secret("twitter", "@main", "sk-test-123", kind="api_key")
    check("set ok", r["ok"])
    check("get round-trips", store.get_secret("twitter", "@main") == "sk-test-123")

def test_multi_account():
    fresh()
    store.set_secret("twitter", "@main", "key-a")
    store.set_secret("twitter", "@work", "key-b")
    check("two accounts coexist", store.get_secret("twitter", "@main") == "key-a"
          and store.get_secret("twitter", "@work") == "key-b")
    check("list shows both", len(store.list_slots()) == 2)

def test_rotation_keeps_history():
    fresh()
    store.set_secret("openai", "main", "old-key")
    store.set_secret("openai", "main", "new-key")
    check("rotation returns new", store.get_secret("openai", "main") == "new-key")
    entries, _ = store._read_entries()
    sets = [e for e in entries if e["type"] == "set"]
    check("both sets in history", len(sets) == 2)

def test_revoke():
    fresh()
    store.set_secret("github", "tom", "tok")
    store.revoke("github", "tom", reason="rotated out")
    check("revoked slot reads absent", store.get_secret("github", "tom") is None)
    check("revoked slot not listed", store.list_slots() == [])

def test_chain_integrity():
    fresh()
    store.set_secret("a", "1", "v1")
    store.set_secret("b", "2", "v2")
    v = store.verify()
    check("clean chain verifies", v["ok"] and v["entries"] >= 3)  # info + 2 sets

def test_tamper_quarantine():
    fresh()
    store.set_secret("a", "1", "v1")
    store.set_secret("b", "2", "v2")
    # corrupt the middle line
    p = TMP / "secrets.jsonl"
    lines = p.read_text().split("\n")
    e = json.loads(lines[1]); e["kind"] = "TAMPERED"; lines[1] = json.dumps(e)
    p.write_text("\n".join(lines))
    v = store.verify()
    check("tamper quarantined not fatal", not v["ok"] and len(v["quarantined"]) >= 1)

def test_aad_slot_binding():
    fresh()
    store.set_secret("svcA", "acct1", "secret-value")
    entries, _ = store._read_entries()
    blob = [e for e in entries if e["type"] == "set"][0]["blob"]
    # decrypt under a DIFFERENT slot must fail (AAD binds ciphertext to slot)
    try:
        store._decrypt("svcB", "acct1", blob)
        check("AAD blocks cross-slot decrypt", False)
    except Exception:
        check("AAD blocks cross-slot decrypt", True)

def test_checkpoint():
    fresh()
    store.set_secret("a", "1", "v")
    cp = store.checkpoint()
    check("checkpoint ok", cp["ok"] and len(cp["stream_hash"]) == 64)
    store.set_secret("b", "2", "v")
    check("chain still verifies after checkpoint", store.verify()["ok"])

def test_no_plaintext_on_disk():
    fresh()
    store.set_secret("twitter", "@main", "sk-SUPER-SECRET-VALUE")
    raw = (TMP / "secrets.jsonl").read_text()
    check("plaintext never on disk", "sk-SUPER-SECRET-VALUE" not in raw)

def test_label():
    fresh()
    store.set_secret("gmail", "a@x.com", "pw")
    store.set_label("gmail", "a@x.com", "main gmail")
    slots = store.list_slots()
    check("label lands", slots[0].get("label") == "main gmail")

def test_file_permissions():
    fresh()
    store.set_secret("a", "1", "v")
    mode = oct((TMP / "secrets.jsonl").stat().st_mode & 0o777)
    check("journal is 0600", mode == "0o600")
    check("master key is 0400", oct((TMP / "master.key").stat().st_mode & 0o777) == "0o400")

if __name__ == "__main__":
    for name, fn in sorted({k: v for k, v in globals().items() if k.startswith("test_")}.items()):
        try:
            fn()
        except Exception as e:
            FAIL[0] += 1; print(f"  ✗ {name}: {type(e).__name__}: {e}")
    print(f"\n{PASS[0]} passed, {FAIL[0]} failed")
    sys.exit(1 if FAIL[0] else 0)
