"""secrets_vault/store.py — the client-side append-only secrets journal.

DOCTRINE: DOCS/atlas/CLIENT_SECRETS_JSONL_2026-08-19.md (tau-informed redesign)
         + GENESIS_CHAIN_PROTOCOL_2026-08-19.md (the chain IS the auth)

One file: secrets.jsonl. Every mutation is an entry; the file is NEVER
rewritten. Current state is a fold over the stream.

Entry shape (all entries):
  { id, parent_id, ts, type, prev_hash, ... }

  prev_hash chains every entry to the one before it — the tau tree discipline
  plus the BootChain ratchet. Tamper with history and the fold breaks loudly.

Entry types:
  info       — first line of a fresh file: { version }
  set        — { service, account, kind, blob:{ciphertext, nonce} }
               creates OR rotates the slot (service, account)
  revoke     — { service, account, reason? }  tombstone; slot reads as absent
  label      — { service, account, label }    human name for pickers
  checkpoint — { stream_hash }                SHA-256 of all prior canonical lines

Crypto: AES-256-GCM, key = HKDF(master_key, salt=client_salt,
info=b"nixstring-secrets-v1"), AAD = "<service>:<account>" — ciphertext is
bound to its slot; swapping blobs between slots fails decryption.

Only blob is encrypted. service/account/kind stay cleartext so the fold and
pickers work without the key.

Multi-account is free: the slot key is (service, account) — two twitters,
two gmails, no overwrite.

Discipline rules honored:
  - append under flock(2); fsync before release
  - read with split("\\n"), never splitlines() (U+2028 lives in JSON strings)
  - a torn/garbage line is QUARANTINED (reported), never fatal
  - rotation = a new set entry; history is permanent
  - passwords/values are encrypted before they touch the journal
"""
from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import secrets as _secrets
import time
import uuid
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes

VAULT_DIR = Path(os.environ.get("SECRETS_VAULT_DIR", str(Path.home() / ".nixstring")))
VAULT_PATH = Path(os.environ.get("SECRETS_VAULT_PATH", str(VAULT_DIR / "secrets.jsonl")))
LOCK_PATH = VAULT_PATH.with_suffix(".jsonl.lock")
MASTER_KEY_PATH = Path(os.environ.get("SECRETS_VAULT_MASTER", str(VAULT_DIR / "master.key")))
CLIENT_SALT_PATH = VAULT_DIR / "client.salt"

SCHEMA_VERSION = 1


# ── crypto ───────────────────────────────────────────────────────────────────

def _b64e(b: bytes) -> str: return base64.b64encode(b).decode("ascii")
def _b64d(s: str) -> bytes: return base64.b64decode(s.encode("ascii"))


def _load_or_create(path: Path, n: int = 32, mode: int = 0o400) -> bytes:
    if path.is_file():
        return path.read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    b = _secrets.token_bytes(n)
    path.write_bytes(b)
    os.chmod(path, mode)
    return b


def _master_key() -> bytes:
    return _load_or_create(MASTER_KEY_PATH)


def _client_salt() -> bytes:
    return _load_or_create(CLIENT_SALT_PATH)


def _derive_key() -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32,
                salt=_client_salt(), info=b"nixstring-secrets-v1").derive(_master_key())


def _encrypt(service: str, account: str, plaintext: str) -> dict:
    nonce = _secrets.token_bytes(12)
    ct = AESGCM(_derive_key()).encrypt(nonce, plaintext.encode(),
                                       f"{service}:{account}".encode())
    return {"ciphertext": _b64e(ct), "nonce": _b64e(nonce)}


def _decrypt(service: str, account: str, blob: dict) -> str:
    return AESGCM(_derive_key()).decrypt(
        _b64d(blob["nonce"]), _b64d(blob["ciphertext"]),
        f"{service}:{account}".encode()).decode()


# ── entry plumbing ───────────────────────────────────────────────────────────

def _canonical(e: dict) -> str:
    return json.dumps(e, sort_keys=True, separators=(",", ":"))


def _hash_entry(e: dict) -> str:
    return hashlib.sha256(_canonical(e).encode()).hexdigest()


def _read_entries() -> tuple[list[dict], list[dict]]:
    """Read + validate the journal. Returns (entries, quarantined).

    Every entry's prev_hash must equal the previous entry's hash. A line that
    fails JSON parse or breaks the chain is quarantined — reported, skipped,
    NEVER fatal (tau kills the whole load on one bad line; we don't).
    """
    if not VAULT_PATH.is_file():
        return [], []
    text = VAULT_PATH.read_text(encoding="utf-8")
    entries, bad = [], []
    prev_hash = "0" * 64
    for i, line in enumerate(text.split("\n")):   # split("\n") — NEVER splitlines()
        if not line.strip():
            continue
        try:
            e = json.loads(line)
            if e.get("prev_hash") != prev_hash:
                raise ValueError("prev_hash mismatch")
            entries.append(e)
            prev_hash = _hash_entry(e)
        except Exception as exc:
            bad.append({"line": i + 1, "error": str(exc), "raw": line[:120]})
    return entries, bad


def _append(entries_out: list[dict]) -> None:
    """Append entries under an exclusive flock, fsync before release."""
    VAULT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(VAULT_DIR, 0o700)
    except OSError:
        pass
    with open(LOCK_PATH, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(VAULT_PATH, "a", encoding="utf-8") as f:
                for e in entries_out:
                    f.write(_canonical(e) + "\n")
                f.flush()
                os.fsync(f.fileno())
            try:
                os.chmod(VAULT_PATH, 0o600)
            except OSError:
                pass
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _tip() -> tuple[str, str]:
    """(tip entry id, tip entry hash) — genesis values if the file is empty/new."""
    entries, _ = _read_entries()
    if not entries:
        return "", "0" * 64
    tip = entries[-1]
    return tip["id"], _hash_entry(tip)


def _mint(type_: str, **fields) -> dict:
    tip_id, tip_hash = _tip()
    e = {"id": "se-" + uuid.uuid4().hex[:12], "parent_id": tip_id or None,
         "ts": time.time(), "type": type_, "prev_hash": tip_hash, **fields}
    return e


def _ensure_info() -> None:
    if not VAULT_PATH.is_file():
        _append([_mint("info", version=SCHEMA_VERSION)])


# ── the fold ─────────────────────────────────────────────────────────────────

def fold() -> dict:
    """Replay the journal → current state. Latest non-revoked set per slot wins."""
    entries, quarantined = _read_entries()
    slots: dict[tuple[str, str], dict] = {}
    labels: dict[tuple[str, str], str] = {}
    for e in entries:
        t = e.get("type")
        if t == "set":
            slots[(e["service"], e["account"])] = e
        elif t == "revoke":
            slots.pop((e["service"], e["account"]), None)
        elif t == "label":
            labels[(e["service"], e["account"])] = e.get("label", "")
    for k, lbl in labels.items():
        if k in slots:
            slots[k]["label"] = lbl
    return {"ok": True, "slots": slots, "quarantined": quarantined,
            "entries": len(entries)}


# ── public API ───────────────────────────────────────────────────────────────

def set_secret(service: str, account: str, value: str, kind: str = "api_key") -> dict:
    """Create or rotate a secret. The value is encrypted BEFORE it touches the journal."""
    if not service or not account:
        return {"ok": False, "error": "service and account required"}
    _ensure_info()
    e = _mint("set", service=service, account=account, kind=kind,
              blob=_encrypt(service, account, value))
    _append([e])
    return {"ok": True, "id": e["id"], "slot": f"{service}:{account}"}


def get_secret(service: str, account: str) -> str | None:
    """Decrypt the current value of a slot. None if absent/revoked."""
    state = fold()
    e = state["slots"].get((service, account))
    if not e:
        return None
    return _decrypt(service, account, e["blob"])


def revoke(service: str, account: str, reason: str = "") -> dict:
    """Tombstone a slot. The old ciphertext stays in history (already encrypted)."""
    _ensure_info()
    e = _mint("revoke", service=service, account=account, reason=reason)
    _append([e])
    return {"ok": True, "id": e["id"]}


def set_label(service: str, account: str, label: str) -> dict:
    _ensure_info()
    e = _mint("label", service=service, account=account, label=label)
    _append([e])
    return {"ok": True, "id": e["id"]}


def list_slots() -> list[dict]:
    """The picker view — metadata only, NEVER values."""
    state = fold()
    return [{"service": s, "account": a, "kind": e.get("kind"),
             "label": e.get("label", ""), "set_at": e.get("ts")}
            for (s, a), e in sorted(state["slots"].items())]


def checkpoint() -> dict:
    """Anchor the stream: a checkpoint entry carrying the hash of everything before it."""
    _ensure_info()
    entries, _ = _read_entries()
    stream_hash = hashlib.sha256(
        "".join(_canonical(e) for e in entries).encode()).hexdigest()
    e = _mint("checkpoint", stream_hash=stream_hash, covers_entries=len(entries))
    _append([e])
    return {"ok": True, "stream_hash": stream_hash, "covers_entries": len(entries)}


def verify() -> dict:
    """Chain integrity: every prev_hash must chain; report quarantines."""
    entries, bad = _read_entries()
    return {"ok": not bad, "entries": len(entries), "quarantined": bad}
