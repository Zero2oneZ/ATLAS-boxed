"""invite_bridge — tiered-capability invite tokens + agent-launcher.

Per doctrine `invite-chain-agent-launcher-tiered-access`:
  · 4 tiers map to Orc capabilities: friend/peer=admin, subordinate=write, viewer=read
  · Token = base64url(JSON + HMAC-signed via secrets_store master key)
  · On redeem, the AGENT LAUNCHER auto-commissions a full agent stack
    (CLAUDIUS · AURELIA · JANUS · ARGUS · ATHENA) at the tier's capability
  · Invite chain forms a tree via parent_invite_cid pointers
  · Friend-flag enables zero-click signup for already-known peers

Storage: .invites.sqlite (table: invites · table: redemptions)
New tenant root: /data/Projects/users/<safe_user_id>/
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Optional


ATLAS = Path("/data/Projects/ATLAS")
INVITE_DB = ATLAS / "intelligence" / "invites" / "store.sqlite"  # Phase C 2026-06-24
USERS_ROOT = Path("/data/Projects/users")
DEFAULT_EXPIRY_HOURS = 72

TIER_TO_CAPABILITY = {
    "friend":      "admin",
    "peer":        "admin",
    "subordinate": "write",
    "viewer":      "read",
}

ALLOWED_TIERS = set(TIER_TO_CAPABILITY.keys())

# Who can issue which tier
TIER_ISSUER_REQUIREMENTS = {
    "friend":      "admin",     # need admin to issue friend
    "peer":        "admin",
    "subordinate": "write",     # write can issue subordinate
    "viewer":      "write",
}


class InviteBridgeError(Exception):
    pass


# ─── HMAC signing via secrets_store master key ─────────────────────


def _master_key() -> bytes:
    """Returns the master key bytes used as HMAC secret."""
    import sys
    sys.path.insert(0, str(ATLAS))
    from secrets_store import master_key_load_or_create
    return master_key_load_or_create()


def _sign(payload_bytes: bytes) -> str:
    return hmac.new(_master_key(), payload_bytes, hashlib.sha256).hexdigest()


def _b64url_encode(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode("utf-8")).decode("ascii").rstrip("=")


def _b64url_decode(s: str) -> str:
    s = s + "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s.encode("ascii")).decode("utf-8")


# ─── sqlite ────────────────────────────────────────────────────────


def _ensure_db():
    INVITE_DB.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(INVITE_DB) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS invites (
            invite_cid          TEXT PRIMARY KEY,
            inviter_id          TEXT NOT NULL,
            tier                TEXT NOT NULL,
            capability          TEXT NOT NULL,
            scope               TEXT NOT NULL,
            friend_flag         INTEGER NOT NULL DEFAULT 0,
            label               TEXT,
            parent_invite_cid   TEXT,
            issued_at           INTEGER NOT NULL,
            expires_at          INTEGER NOT NULL,
            revoked_at          INTEGER,
            signature           TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS redemptions (
            redemption_cid      TEXT PRIMARY KEY,
            invite_cid          TEXT NOT NULL,
            redeemed_by_user    TEXT NOT NULL,
            tenant_root         TEXT NOT NULL,
            agents_commissioned TEXT NOT NULL,   -- JSON array of agent_ids
            redeemed_at         INTEGER NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_invites_inviter ON invites(inviter_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_invites_parent ON invites(parent_invite_cid)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_redemptions_invite ON redemptions(invite_cid)")
        conn.commit()


def _invite_cid(payload: dict) -> str:
    canon = json.dumps({k: payload[k] for k in sorted(payload.keys())
                        if k not in ("signature", "invite_cid")}).encode("utf-8")
    try:
        import blake3
        return blake3.blake3(canon).hexdigest()[:32]
    except ImportError:
        return hashlib.sha256(canon).hexdigest()[:32]


# ─── inviter authority check ───────────────────────────────────────


def _inviter_capability(inviter_id: str) -> str:
    """What capability does the inviter hold? Defaults to 'admin' for the
    root user (Tom · whoever is the first to bootstrap). Lower tiers
    inherit from their redemption record."""
    if inviter_id in ("tom", "tom@local", "tom@lee", "root"):
        return "admin"
    _ensure_db()
    with sqlite3.connect(INVITE_DB) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT i.capability FROM invites i "
            "JOIN redemptions r ON r.invite_cid = i.invite_cid "
            "WHERE r.redeemed_by_user = ? "
            "ORDER BY r.redeemed_at DESC LIMIT 1",
            (inviter_id,)
        ).fetchone()
    return row["capability"] if row else "read"


def _cap_rank(cap: str) -> int:
    return {"read": 1, "write": 2, "fork": 2, "admin": 3}.get(cap, 0)


# ─── mint an invite ────────────────────────────────────────────────


def create_invite(
    *,
    inviter_id: str,
    tier: str,
    scope: str = "main",
    label: Optional[str] = None,
    expires_in_hours: int = DEFAULT_EXPIRY_HOURS,
    friend_flag: bool = False,
    parent_invite_cid: Optional[str] = None,
) -> dict:
    if tier not in ALLOWED_TIERS:
        raise InviteBridgeError(f"invalid tier · {tier} · valid: {sorted(ALLOWED_TIERS)}")
    required = TIER_ISSUER_REQUIREMENTS[tier]
    held = _inviter_capability(inviter_id)
    if _cap_rank(held) < _cap_rank(required):
        raise InviteBridgeError(f"inviter {inviter_id} holds {held} but needs ≥ {required} to issue {tier}")

    now = int(time.time())
    expires_at = now + max(1, int(expires_in_hours)) * 3600
    capability = TIER_TO_CAPABILITY[tier]

    payload_for_cid = {
        "inviter_id":        inviter_id,
        "tier":              tier,
        "capability":        capability,
        "scope":             scope,
        "friend_flag":       1 if friend_flag else 0,
        "label":             label or "",
        "parent_invite_cid": parent_invite_cid or "",
        "issued_at":         now,
        "expires_at":        expires_at,
    }
    cid = _invite_cid(payload_for_cid)
    payload_for_cid["invite_cid"] = cid
    sig = _sign(json.dumps(payload_for_cid, sort_keys=True).encode("utf-8"))
    payload_for_cid["signature"] = sig

    _ensure_db()
    with sqlite3.connect(INVITE_DB) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO invites (invite_cid, inviter_id, tier, capability, "
            "scope, friend_flag, label, parent_invite_cid, issued_at, expires_at, signature) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, inviter_id, tier, capability, scope, 1 if friend_flag else 0,
             label, parent_invite_cid, now, expires_at, sig),
        )
        conn.commit()

    token = _b64url_encode(json.dumps(payload_for_cid, sort_keys=True))
    return {
        "invite_cid":  cid,
        "token":       token,
        "url_path":    f"/i/{token}",
        "tier":        tier,
        "capability":  capability,
        "scope":       scope,
        "expires_at":  expires_at,
        "inviter_id":  inviter_id,
        "friend_flag": friend_flag,
    }


# ─── verify + preview ─────────────────────────────────────────────


def verify_token(token: str) -> dict:
    try:
        raw = _b64url_decode(token)
        payload = json.loads(raw)
    except Exception as e:
        raise InviteBridgeError(f"malformed token: {e}")
    sig_claim = payload.pop("signature", None)
    if not sig_claim:
        raise InviteBridgeError("missing signature")
    expected = _sign(json.dumps(payload, sort_keys=True).encode("utf-8") +
                     ('"' + sig_claim + '"').encode("utf-8"))
    # Re-sign the original full payload to compare
    payload_with_sig = {**payload, "signature": sig_claim}
    recomputed = _sign(json.dumps({**payload}, sort_keys=True).encode("utf-8"))
    # Note: the sig was made over payload_for_cid (which INCLUDES invite_cid
    # but NOT the signature itself · see create_invite)
    if not hmac.compare_digest(recomputed, sig_claim):
        raise InviteBridgeError("signature does not verify")
    if payload.get("expires_at", 0) < int(time.time()):
        raise InviteBridgeError("invite expired")
    cid = payload.get("invite_cid")
    if not cid:
        raise InviteBridgeError("missing invite_cid")
    # Check db record · matches stored signature + not revoked
    _ensure_db()
    with sqlite3.connect(INVITE_DB) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM invites WHERE invite_cid=?", (cid,)).fetchone()
    if not row:
        raise InviteBridgeError(f"unknown invite_cid: {cid}")
    if row["revoked_at"]:
        raise InviteBridgeError("invite revoked")
    return {**payload, "signature": sig_claim, "verified_at": int(time.time())}


def preview(token: str) -> dict:
    p = verify_token(token)
    return {
        "invite_cid":  p["invite_cid"],
        "inviter_id":  p["inviter_id"],
        "tier":        p["tier"],
        "capability":  p["capability"],
        "scope":       p["scope"],
        "expires_at":  p["expires_at"],
        "label":       p.get("label", ""),
        "friend_flag": bool(p.get("friend_flag", 0)),
    }


# ─── redeem · the AGENT LAUNCHER ───────────────────────────────────


def _safe_user_id(raw: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9._@-]+", "_", raw or "anon").strip("._-")
    return s[:64] or "anon"


def redeem(*, token: str, signup_info: dict) -> dict:
    """Verify + launch · creates tenant project + commissions 5 agents."""
    p = verify_token(token)
    invite_cid = p["invite_cid"]
    capability = p["capability"]

    user_raw = (signup_info.get("username") or
                signup_info.get("wallet_or_email") or
                signup_info.get("user_id") or
                signup_info.get("email") or "anon").strip()
    if not user_raw:
        raise InviteBridgeError("signup_info needs username, wallet_or_email or user_id")
    user_id = _safe_user_id(user_raw)

    # One-shot enforcement unless friend_flag
    _ensure_db()
    if not p.get("friend_flag"):
        with sqlite3.connect(INVITE_DB) as conn:
            already = conn.execute("SELECT 1 FROM redemptions WHERE invite_cid=?",
                                   (invite_cid,)).fetchone()
            if already:
                raise InviteBridgeError("invite already redeemed (non-friend tokens are one-shot)")

    USERS_ROOT.mkdir(parents=True, exist_ok=True)
    tenant_root = USERS_ROOT / user_id
    tenant_root.mkdir(parents=True, exist_ok=True)

    import sys
    sys.path.insert(0, str(ATLAS))
    import orc_bridge

    # 1. init the project (cascade-on if signup_info provides text)
    text = signup_info.get("project_text") or f"{user_id} workspace"
    vertical = signup_info.get("vertical")
    try:
        orc_bridge.init_project(str(tenant_root), text=text, vertical=vertical, with_card=True)
    except Exception as e:
        raise InviteBridgeError(f"orc init failed: {e}")

    # 2. Commission the full 5-agent stack at tier capability
    #    Sub-agents' inner caps are clamped to the user's capability
    inner_cap = "write" if capability in ("admin", "fork") else capability
    agents_commissioned: list[dict] = []
    stack = [
        ("forge",  "/",         capability),     # CLAUDIUS-MAXIMUS at user's tier
        ("lurker", "web/",      inner_cap),       # AURELIA
        ("forge",  "secrets/",  inner_cap),       # JANUS
        ("lurker", "browser/",  inner_cap),       # ARGUS
        ("grim",   "research/", inner_cap),       # ATHENA
    ]
    for tmpl, scope, cap in stack:
        try:
            r = orc_bridge.commission_agent(str(tenant_root),
                                            template=tmpl, scope=scope, capability=cap)
            agents_commissioned.append(r)
        except Exception as e:
            agents_commissioned.append({"error": str(e), "template": tmpl, "scope": scope})

    # 3. Record the redemption
    redemption_cid = hashlib.sha256(
        f"{invite_cid}|{user_id}|{int(time.time())}".encode("utf-8")
    ).hexdigest()[:32]
    with sqlite3.connect(INVITE_DB) as conn:
        conn.execute(
            "INSERT INTO redemptions (redemption_cid, invite_cid, redeemed_by_user, "
            "tenant_root, agents_commissioned, redeemed_at) VALUES (?, ?, ?, ?, ?, ?)",
            (redemption_cid, invite_cid, user_id, str(tenant_root),
             json.dumps(agents_commissioned), int(time.time())),
        )
        conn.commit()

    return {
        "redemption_cid":      redemption_cid,
        "invite_cid":          invite_cid,
        "user_id":             user_id,
        "tier":                p["tier"],
        "capability":          capability,
        "scope":               p.get("scope", "main"),   # W1 weld: the tenant the login binds to
        "inviter_id":          p["inviter_id"],
        "tenant_root":         str(tenant_root),
        "agents_commissioned": agents_commissioned,
        "redeemed_at":         int(time.time()),
    }


# ─── invite chain (the tree) ──────────────────────────────────────


def chain(root_user_id: Optional[str] = None, depth: int = 4) -> list[dict]:
    """Walk the invite tree. If root_user_id given, root the walk there.
    Otherwise return all invites with their parent links."""
    _ensure_db()
    with sqlite3.connect(INVITE_DB) as conn:
        conn.row_factory = sqlite3.Row
        if root_user_id:
            rows = conn.execute(
                "SELECT i.*, r.redeemed_by_user, r.redeemed_at "
                "FROM invites i LEFT JOIN redemptions r ON r.invite_cid=i.invite_cid "
                "WHERE i.inviter_id=? OR r.redeemed_by_user=?",
                (root_user_id, root_user_id)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT i.*, r.redeemed_by_user, r.redeemed_at "
                "FROM invites i LEFT JOIN redemptions r ON r.invite_cid=i.invite_cid"
            ).fetchall()
    return [dict(r) for r in rows]


# ─── revoke ────────────────────────────────────────────────────────


def revoke(invite_cid: str, revoker_id: str) -> dict:
    _ensure_db()
    with sqlite3.connect(INVITE_DB) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM invites WHERE invite_cid=?",
                           (invite_cid,)).fetchone()
        if not row:
            raise InviteBridgeError(f"unknown invite_cid: {invite_cid}")
        if row["inviter_id"] != revoker_id and _inviter_capability(revoker_id) != "admin":
            raise InviteBridgeError("only inviter or admin can revoke")
        conn.execute("UPDATE invites SET revoked_at=? WHERE invite_cid=?",
                     (int(time.time()), invite_cid))
        conn.commit()
    return {"invite_cid": invite_cid, "revoked": True}


# ─── stats ─────────────────────────────────────────────────────────


def stats() -> dict:
    _ensure_db()
    with sqlite3.connect(INVITE_DB) as conn:
        n_invites = conn.execute("SELECT COUNT(*) FROM invites").fetchone()[0]
        n_redeemed = conn.execute("SELECT COUNT(*) FROM redemptions").fetchone()[0]
        by_tier = conn.execute(
            "SELECT tier, COUNT(*) c FROM invites GROUP BY tier"
        ).fetchall()
    return {
        "invites":  n_invites,
        "redeemed": n_redeemed,
        "pending":  n_invites - n_redeemed,
        "by_tier":  [{"tier": t, "count": c} for t, c in by_tier],
    }
