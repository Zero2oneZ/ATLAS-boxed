"""instagram.py — Instagram connector via Meta OAuth.

OAuth: https://www.instagram.com/oauth/authorize (Basic Display) or
       https://www.facebook.com/v18.0/dialog/oauth (Graph API)
Token: https://api.instagram.com/oauth/access_token  (Basic Display)
API:   https://graph.instagram.com/me
"""
from __future__ import annotations

from .base import Connector, http_json


class InstagramConnector(Connector):
    slug = "instagram"
    name = "Instagram"
    scopes = ["user_profile", "user_media"]

    def auth_url(self, client_id: str, redirect_uri: str, state: str) -> str:
        from urllib.parse import urlencode
        return (
            "https://www.instagram.com/oauth/authorize?" + urlencode({
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": ",".join(self.scopes),
                "state": state,
            })
        )

    def exchange_code(self, client_id: str, client_secret: str, code: str, redirect_uri: str) -> dict:
        r = http_json("POST", "https://api.instagram.com/oauth/access_token", data={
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
        return {
            "ok": True,
            "access_token": access,
            "refresh_token": r.get("refresh_token"),
            "expires_at": None,
            "scopes": self.scopes,
            "platform_user_id": u.get("id"),
            "handle": u.get("username"),
            "profile_url": f"https://instagram.com/{u.get('username')}" if u.get("username") else "",
        }

    def _get_user(self, access_token: str) -> dict:
        return http_json("GET", "https://graph.instagram.com/me?fields=id,username,account_type,media_count", headers={
            "Authorization": f"Bearer {access_token}",
        })

    def fetch_metrics(self, access_token: str, handle: str | None = None, client_id: str = "") -> dict:
        u = self._get_user(access_token)
        if not u.get("ok"):
            return u
        return {
            "ok": True,
            "follower_count": 0,  # Instagram Basic Display does not expose followers
            "post_count": u.get("media_count", 0),
            "engagement_rate": 0,
            "last_post_subject": "",
            "last_post_at": None,
            "handle": handle or u.get("username"),
            "platform_user_id": u.get("id"),
        }

    def post(self, access_token: str, **kwargs) -> dict:
        # Instagram Graph API content publishing requires a business/creator account.
        return {"ok": False, "error": "Instagram posting not implemented in basic connector"}
