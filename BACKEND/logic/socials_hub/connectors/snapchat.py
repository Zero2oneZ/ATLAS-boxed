"""snapchat.py — SnapChat connector.

OAuth: https://accounts.snapchat.com/accounts/oauth2/auth
Token: https://accounts.snapchat.com/accounts/oauth2/token
API: https://kit.snapchat.com
"""
from __future__ import annotations

from .base import Connector, http_json


class SnapchatConnector(Connector):
    slug = "snapchat"
    name = "SnapChat"
    scopes = [
        "https://auth.snapchat.com/oauth2/api/user.display_name",
        "https://auth.snapchat.com/oauth2/api/bitmoji.avatar",
    ]

    def auth_url(self, client_id: str, redirect_uri: str, state: str) -> str:
        from urllib.parse import urlencode
        return (
            "https://accounts.snapchat.com/accounts/oauth2/auth?" + urlencode({
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": " ".join(self.scopes),
                "state": state,
            })
        )

    def exchange_code(self, client_id: str, client_secret: str, code: str, redirect_uri: str) -> dict:
        r = http_json("POST", "https://accounts.snapchat.com/accounts/oauth2/token", data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        })
        if not r.get("ok"):
            return r
        access = r.get("access_token")
        u = self._get_user(access)
        if not u.get("ok"):
            return u
        data = u.get("data", {})
        return {
            "ok": True,
            "access_token": access,
            "refresh_token": r.get("refresh_token"),
            "expires_at": None,
            "scopes": self.scopes,
            "platform_user_id": data.get("id"),
            "handle": data.get("display_name") or data.get("externalId"),
            "profile_url": "",
        }

    def _get_user(self, access_token: str) -> dict:
        return http_json("GET", "https://kit.snapchat.com/v1/me?query={me{display_name bitmoji{avatar_id}}}", headers={
            "Authorization": f"Bearer {access_token}",
        })

    def fetch_metrics(self, access_token: str, handle: str | None = None) -> dict:
        return {
            "ok": True,
            "follower_count": 0,
            "post_count": 0,
            "engagement_rate": 0,
            "last_post_subject": "",
            "last_post_at": None,
            "handle": handle,
        }

    def post(self, access_token: str, **kwargs) -> dict:
        # SnapChat Story Kit / Creative Kit posting requires deeper partner integration.
        return {"ok": False, "error": "SnapChat posting not implemented via basic token"}
