"""compute_router/chain_auth.py — HMAC prove/verify for job dispatch + result signing.

Uses the genesis_chain ratchet: each link hash derives an HMAC key via HKDF.
The router and worker must agree on the current link hash to authenticate.
"""
from __future__ import annotations

import hashlib, hmac, json
from typing import Optional

from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes


def _derive_dispatch_key(link_hash: str, direction: str = "dispatch") -> bytes:
    """HKDF-SHA256(link_hash_bytes, info=direction) → 32-byte key."""
    return HKDF(
        algorithm=hashes.SHA256(), length=32,
        salt=None, info=direction.encode(),
    ).derive(link_hash.encode())


def sign_job_offer(link_hash: str, job: dict, nonce: str) -> str:
    """Router signs a job offer; worker verifies before accepting."""
    payload = json.dumps(job, sort_keys=True, separators=(",", ":"))
    payload_hash = hashlib.sha256(payload.encode()).hexdigest()
    key = _derive_dispatch_key(link_hash, "router->worker")
    hm = hmac.new(key, f"{payload_hash}:{nonce}".encode(), hashlib.sha256).hexdigest()
    return hm


def verify_job_offer(link_hash: str, job: dict, nonce: str, hmac_hex: str) -> bool:
    expected = sign_job_offer(link_hash, job, nonce)
    return hmac.compare_digest(expected, hmac_hex)


def sign_result(link_hash: str, result: dict, nonce: str) -> str:
    """Worker signs a completed result; router verifies on receipt."""
    payload = json.dumps(result, sort_keys=True, separators=(",", ":"))
    payload_hash = hashlib.sha256(payload.encode()).hexdigest()
    key = _derive_dispatch_key(link_hash, "worker->router")
    hm = hmac.new(key, f"{payload_hash}:{nonce}".encode(), hashlib.sha256).hexdigest()
    return hm


def verify_result(link_hash: str, result: dict, nonce: str, hmac_hex: str) -> bool:
    expected = sign_result(link_hash, result, nonce)
    return hmac.compare_digest(expected, hmac_hex)
