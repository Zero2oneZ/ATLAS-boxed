"""secrets_store — salted-key secret storage for ATLAS.

Pattern:
  master key  — random 32-byte secret, lives at /data/Projects/ATLAS/.atlas_master.key
                 (mode 0400, root-owned). Never in git. systemd unit reads at boot.
  per-tenant salt — random 32-byte salt at /data/Projects/ATLAS/slugs/<tenant>.salt
  per-service AAD — service name binds ciphertext to its slot (prevents swap)
  derived key — HKDF-SHA256(master, salt=tenant_salt, info=b"atlas-acct-v1:<tenant>")
  ciphertext  — AES-256-GCM(derived_key, nonce_12, plaintext, AAD=service_name)

Storage shape — /data/Projects/ATLAS/accounts_v2.json:
  { "<tenant>": { "<service>": {
       "ciphertext": "<b64>", "nonce": "<b64>",
       "encrypted_at": <ts>, "kind": "string|dict",
       "field": "<optional, for dict-typed services with nested fields>"
  }}}

Decrypt happens ONLY at the point of use; never written back to disk in cleartext.
Lifted from gently-core::split_secret pattern + TrollzDotFun WALLET_ENCRYPTION_KEY usage.
"""
import base64, json, os, secrets, time
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes

ATLAS = Path("/data/Projects/ATLAS")
MASTER_KEY_PATH = ATLAS / ".atlas_master.key"
STORE_PATH = ATLAS / "accounts_v2.json"
SLUGS_DIR = ATLAS / "slugs"
DEFAULT_TENANT = "main"

def _b64e(b): return base64.b64encode(b).decode("ascii")
def _b64d(s): return base64.b64decode(s.encode("ascii"))

def master_key_load_or_create() -> bytes:
    """Read master key from disk; create if missing. Mode locked to 0400."""
    if MASTER_KEY_PATH.is_file():
        return MASTER_KEY_PATH.read_bytes()
    SLUGS_DIR.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    MASTER_KEY_PATH.write_bytes(key)
    try: os.chmod(MASTER_KEY_PATH, 0o400)
    except Exception: pass
    return key

def tenant_salt_load_or_create(tenant: str = DEFAULT_TENANT) -> bytes:
    """Per-tenant salt file at slugs/<tenant>.salt. Mode 0400."""
    safe = "".join(ch for ch in tenant if ch.isalnum() or ch in "-_") or DEFAULT_TENANT
    p = SLUGS_DIR / f"{safe}.salt"
    if p.is_file(): return p.read_bytes()
    SLUGS_DIR.mkdir(parents=True, exist_ok=True)
    salt = secrets.token_bytes(32)
    p.write_bytes(salt)
    try: os.chmod(p, 0o400)
    except Exception: pass
    return salt

def derive_key(tenant: str = DEFAULT_TENANT) -> bytes:
    """HKDF-SHA256(master, tenant_salt, info=atlas-acct-v1:<tenant>) → 32 bytes."""
    return HKDF(
        algorithm=hashes.SHA256(), length=32,
        salt=tenant_salt_load_or_create(tenant),
        info=f"atlas-acct-v1:{tenant}".encode(),
    ).derive(master_key_load_or_create())

def store_load() -> dict:
    try: return json.loads(STORE_PATH.read_text())
    except Exception: return {}

def store_save(d: dict):
    tmp = STORE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, indent=2))
    os.replace(tmp, STORE_PATH)
    try: os.chmod(STORE_PATH, 0o600)
    except Exception: pass

def encrypt_value(tenant: str, service: str, plaintext: str) -> dict:
    """Encrypt one credential. Returns the storage record."""
    if not isinstance(plaintext, str): plaintext = json.dumps(plaintext)
    key = derive_key(tenant)
    nonce = secrets.token_bytes(12)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode(), service.encode())
    return {
        "ciphertext": _b64e(ct),
        "nonce": _b64e(nonce),
        "encrypted_at": int(time.time()),
        "kind": "string",
    }

def decrypt_value(tenant: str, service: str, record: dict) -> str:
    """Decrypt one credential. Returns the plaintext string."""
    key = derive_key(tenant)
    pt = AESGCM(key).decrypt(_b64d(record["nonce"]), _b64d(record["ciphertext"]), service.encode())
    return pt.decode()

def secret_set(service: str, plaintext: str, tenant: str = DEFAULT_TENANT):
    d = store_load()
    d.setdefault(tenant, {})[service] = encrypt_value(tenant, service, plaintext)
    store_save(d)

def secret_get(service: str, tenant: str = DEFAULT_TENANT) -> str | None:
    d = store_load()
    rec = d.get(tenant, {}).get(service)
    if not rec: return None
    return decrypt_value(tenant, service, rec)

def secret_delete(service: str, tenant: str = DEFAULT_TENANT):
    d = store_load()
    if tenant in d and service in d[tenant]:
        del d[tenant][service]
        store_save(d)

def secret_list(tenant: str = DEFAULT_TENANT) -> list[str]:
    """Returns service names only — never values."""
    d = store_load()
    return sorted(d.get(tenant, {}).keys())

# ── token vault (hash-addressed secrets for secret_guard) ─────────────────

TOKEN_SERVICE = "secret_guard"
TOKEN_HASH_LEN = 24

def _token_hash(value: str) -> str:
    import hashlib
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:TOKEN_HASH_LEN]

def token_exists(token_hash: str, tenant: str = DEFAULT_TENANT) -> bool:
    """Check whether a token hash is already stored for this tenant."""
    d = store_load()
    return token_hash in d.get(tenant, {}).get(TOKEN_SERVICE, {})

def token_encrypt(value: str, tenant: str = DEFAULT_TENANT, context: str = "") -> dict:
    """Encrypt a secret, store it by its hash, return {token_hash, record, existed}."""
    th = _token_hash(value)
    d = store_load()
    tenant_dict = d.setdefault(tenant, {})
    token_bucket = tenant_dict.setdefault(TOKEN_SERVICE, {})
    existed = th in token_bucket
    if not existed:
        record = encrypt_value(tenant, TOKEN_SERVICE, value)
        if context:
            record["context"] = context
        token_bucket[th] = record
        store_save(d)
    return {"token_hash": th, "record": token_bucket[th], "existed": existed}

def token_decrypt(token_hash: str, tenant: str = DEFAULT_TENANT) -> str | None:
    """Decrypt a secret by its token hash. Returns None if not found."""
    d = store_load()
    rec = d.get(tenant, {}).get(TOKEN_SERVICE, {}).get(token_hash)
    if not rec:
        return None
    try:
        return decrypt_value(tenant, TOKEN_SERVICE, rec)
    except Exception:
        return None

def token_list(tenant: str = DEFAULT_TENANT) -> list[str]:
    """Return token hashes only — never plaintext."""
    d = store_load()
    return sorted(d.get(tenant, {}).get(TOKEN_SERVICE, {}).keys())

def smoke_self_test():
    """Round-trip: encrypt then decrypt; assert equal."""
    test_v = "sk_test_" + secrets.token_hex(8)
    secret_set("__smoke", test_v, tenant="__smoke_tenant")
    got = secret_get("__smoke", tenant="__smoke_tenant")
    secret_delete("__smoke", tenant="__smoke_tenant")
    assert got == test_v, f"round-trip mismatch: {got!r} != {test_v!r}"
    return True

if __name__ == "__main__":
    import sys
    if "--self-test" in sys.argv:
        smoke_self_test()
        print(f"✓ secrets_store self-test passed")
        print(f"  master key: {MASTER_KEY_PATH} (size={MASTER_KEY_PATH.stat().st_size if MASTER_KEY_PATH.exists() else 0} bytes)")
        print(f"  store:      {STORE_PATH}")
