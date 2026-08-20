"""tiktok.py — TikTok connector via TikTok for Developers OAuth.

OAuth: https://www.tiktok.com/v2/auth/authorize
Token: https://open.tiktokapis.com/v2/oauth/token/
API:   https://open.tiktokapis.com/v2/user/info/
"""
from __future__ import annotations

from .base import Connector, http_json


class TikTokConnector(Connector):
    slug = "tiktok"
    name = "TikTok"
    scopes = ["user.info.basic", "user.info.profile", "video.list"]

    def auth_url(self, client_id: str, redirect_uri: str, state: str) -> str:
        from urllib.parse import urlencode
        return (
            "https://www.tiktok.com/v2/auth/authorize?" + urlencode({
                "client_key": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": ",".join(self.scopes),
                "state": state,
            })
        )

    def exchange_code(self, client_id: str, client_secret: str, code: str, redirect_uri: str) -> dict:
        r = http_json("POST", "https://open.tiktokapis.com/v2/oauth/token/", headers={
            "Content-Type": "application/x-www-form-urlencoded",
        }, data={
            "client_key": client_id,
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
            "expires_at": int(__import__('time').time()) + r.get("expires_in", 86400),
            "scopes": r.get("scope", "").split(),
            "platform_user_id": u.get("open_id") or u.get("union_id"),
            "handle": u.get("display_name") or u.get("username"),
            "avatar_url": u.get("avatar_url", ""),
        }

    def _get_user(self, access_token: str) -> dict:
        r = http_json("GET", "https://open.tiktokapis.com/v2/user/info/?fields=open_id,union_id,display_name,avatar_url", headers={
            "Authorization": f"Bearer {access_token}",
        })
        if not r.get("ok"):
            return r
        data = r.get("data", {})
        if isinstance(data, dict):
            return {"ok": True, **data.get("user", {})}
        return {"ok": False, "error": "unexpected tiktok user shape"}

    def fetch_metrics(self, access_token: str, handle: str | None = None, client_id: str = "") -> dict:
        u = self._get_user(access_token)
        if not u.get("ok"):
            return u
        return {
            "ok": True,
            "follower_count": 0,  # Requires research/elevated access
            "post_count": 0,
            "engagement_rate": 0,
            "last_post_subject": "",
            "last_post_at": None,
            "avatar_url": u.get("avatar_url", ""),
            "handle": handle or u.get("display_name") or u.get("username"),
            "platform_user_id": u.get("open_id") or u.get("union_id"),
        }

    def post(self, access_token: str, **kwargs) -> dict:
        # TikTok content publish API requires specific video upload flow.
        return {"ok": False, "error": "TikTok posting not implemented in basic connector"}
