"""oauth_callback.py — OAuth code exchange + social account linking.

This module is called by the socials hub server after a platform redirects back.
It:
  1. Reads the stored client_id/client_secret for the platform from the vault.
  2. Exchanges the code for an access token.
  3. Stores the encrypted token in settings_store.oauth_tokens.
  4. Creates/updates a social_store.social_accounts row.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "nixstring_identity"))
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "socials_hub"))
import settings_store
import social_store
from connectors.registry import get_connector


def _now() -> int:
    return int(time.time())


# ── OAuth state nonces (2026-08-19) ─────────────────────────────────────────
# build_auth_url mints a nonce into state; handle_callback must REQUIRE it.
# Before this, state passed through unchecked — a crafted callback could bind
# an attacker's social account into a victim's hub (CSRF on account linking).
_OAUTH_STATES: dict[str, dict] = {}
_STATE_TTL = 600  # 10 minutes to complete the flow


def _state_put(state: str, user_id: str, platform: str):
    _OAUTH_STATES[state] = {"user_id": user_id, "platform": platform, "ts": _now()}
    # opportunistic GC
    for k, v in list(_OAUTH_STATES.items()):
        if _now() - v["ts"] > _STATE_TTL:
            _OAUTH_STATES.pop(k, None)


def _state_check(state: str, user_id: str, platform: str) -> bool:
    rec = _OAUTH_STATES.pop(state, None)  # single-use
    if not rec:
        return False
    return (rec["user_id"] == user_id and rec["platform"] == platform
            and _now() - rec["ts"] <= _STATE_TTL)


def _get_platform_creds(user_id: str, platform: str) -> tuple[str, str] | None:
    """Return (client_id, client_secret) by finding a matching user_service + credential."""
    svc = settings_store.get_service_by_slug(platform)
    if not svc:
        return None
    # Find an active user_service row for this platform
    for us in settings_store.list_user_services(user_id, category="social"):
        if us.get("service_id") == svc["service_id"]:
            creds = settings_store.get_credentials(user_id, us_id=us["us_id"], cred_type="client_secret", decrypt=True)
            if creds:
                secret = creds[0].get("value", "")
                # client_id may be stored as its own credential or in us.config_json
                client_id = ""
                cfg = us.get("config_json") or {}
                if isinstance(cfg, str):
                    try:
                        cfg = json.loads(cfg)
                    except Exception:
                        cfg = {}
                client_id = cfg.get("client_id") or cfg.get("app_id") or ""
                if not client_id:
                    id_creds = settings_store.get_credentials(user_id, us_id=us["us_id"], cred_type="api_key", decrypt=True)
                    if id_creds:
                        client_id = id_creds[0].get("value", "")
                return client_id, secret
    return None


def handle_callback(user_id: str, platform: str, code: str, redirect_uri: str, state: str) -> dict:
    """OAuth callback handler."""
    svc = settings_store.get_service_by_slug(platform)
    if not svc:
        return {"ok": False, "error": "unknown platform"}

    creds = _get_platform_creds(user_id, platform)
    if not creds:
        return {"ok": False, "error": f"no credentials configured for {platform}; add client_id + secret first"}
    client_id, client_secret = creds

    connector = get_connector(platform)
    # Twitter PKCE: verifier is appended to state after a colon
    code_verifier = None
    raw_state = state
    if platform == "twitter" and ":" in (state or ""):
        raw_state, code_verifier = state.split(":", 1)

    # State nonce is mandatory (2026-08-19) — rejects crafted/forged callbacks.
    if not _state_check(raw_state, user_id, platform):
        return {"ok": False, "error": "invalid or expired oauth state"}

    result = connector.exchange_code(client_id, client_secret, code, redirect_uri, code_verifier)
    if not result.get("ok"):
        return result

    # Create or reuse user_service
    us_id = settings_store.connect_service(user_id, svc["service_id"], display_name=f"{svc['name']} account")
    # Store encrypted tokens
    expires_at = result.get("expires_at")
    tok_id = settings_store.store_oauth_token(
        user_id=user_id,
        us_id=us_id,
        access_token=result["access_token"],
        refresh_token=result.get("refresh_token"),
        expires_at=expires_at,
        scopes=result.get("scopes", []),
    )

    # Create social account row
    handle = result.get("handle", "")
    account_id = social_store.add_account(
        user_id=user_id,
        platform=platform,
        handle=handle,
        profile_url=result.get("profile_url", ""),
        avatar_url=result.get("avatar_url", ""),
        platform_user_id=result.get("platform_user_id"),
        live_access_token_ref=tok_id,
        web_url=result.get("profile_url", ""),
        us_id=us_id,
    )

    # Try to refresh metrics immediately
    try:
        metrics = connector.fetch_metrics(result["access_token"], handle=handle, client_id=client_id)
        if metrics.get("ok"):
            social_store.update_metrics(account_id, **{
                k: v for k, v in metrics.items()
                if k in ("follower_count", "post_count", "engagement_rate", "last_post_subject", "last_post_at", "avatar_url")
            })
    except Exception:
        pass

    return {
        "ok": True,
        "account_id": account_id,
        "platform": platform,
        "handle": handle,
        "connected": True,
    }


def build_auth_url(user_id: str, platform: str, redirect_uri: str) -> dict:
    """Return the OAuth URL a user should open to authorize the platform."""
    svc = settings_store.get_service_by_slug(platform)
    if not svc:
        return {"ok": False, "error": "unknown platform"}
    creds = _get_platform_creds(user_id, platform)
    if not creds:
        return {"ok": False, "error": f"no client credentials for {platform}"}
    client_id, _ = creds
    state = f"{user_id}:{uuid.uuid4().hex[:10]}"
    _state_put(state, user_id, platform)   # nonce is consumed by handle_callback
    connector = get_connector(platform)
    url = connector.auth_url(client_id, redirect_uri, state)
    return {"ok": True, "auth_url": url, "platform": platform}


def execute_post(user_id: str, platform: str, **kwargs) -> dict:
    """Post/DM/comment via connector using stored token."""
    svc = settings_store.get_service_by_slug(platform)
    if not svc:
        return {"ok": False, "error": "unknown platform"}
    accounts = social_store.list_accounts(user_id, platform=platform)
    if not accounts:
        return {"ok": False, "error": f"no connected {platform} account"}
    account = accounts[0]
    us_id = account.get("us_id")
    tok_ref = account.get("live_access_token_ref")
    if not tok_ref and not us_id:
        return {"ok": False, "error": "no token/us_id ref"}
    tok = settings_store.get_oauth_token(user_id, us_id or "", decrypt=True)
    if not tok:
        return {"ok": False, "error": "token not found"}
    access_token = tok.get("access_token", "")
    connector = get_connector(platform)
    # Refresh if expired
    if tok.get("expires_at") and tok["expires_at"] < _now() and tok.get("refresh_token") and us_id:
        creds = _get_platform_creds(user_id, platform)
        if creds:
            refreshed = connector.refresh_token(creds[0], creds[1], tok["refresh_token"])
            if refreshed and refreshed.get("ok"):
                access_token = refreshed["access_token"]
                expires_at = refreshed.get("expires_at")
                if not expires_at and refreshed.get("expires_in"):
                    expires_at = _now() + refreshed["expires_in"]
                settings_store.store_oauth_token(
                    user_id=user_id,
                    us_id=us_id,
                    access_token=access_token,
                    refresh_token=refreshed.get("refresh_token"),
                    expires_at=expires_at,
                    scopes=refreshed.get("scopes", []),
                )
    return connector.post(access_token, **kwargs)
