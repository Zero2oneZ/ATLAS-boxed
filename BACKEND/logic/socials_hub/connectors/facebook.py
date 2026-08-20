"""facebook.py — Facebook connector via Meta OAuth.

OAuth: https://www.facebook.com/v18.0/dialog/oauth
Token: https://graph.facebook.com/v18.0/oauth/access_token
API:   https://graph.facebook.com/v18.0/me
"""
from __future__ import annotations

from .base import Connector, http_json


class FacebookConnector(Connector):
    slug = "facebook"
    name = "Facebook"
    scopes = ["pages_read_engagement", "pages_manage_posts", "public_profile", "email"]

    def auth_url(self, client_id: str, redirect_uri: str, state: str) -> str:
        from urllib.parse import urlencode
        return (
            "https://www.facebook.com/v18.0/dialog/oauth?" + urlencode({
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": ",".join(self.scopes),
                "state": state,
            })
        )

    def exchange_code(self, client_id: str, client_secret: str, code: str, redirect_uri: str) -> dict:
        r = http_json("GET", "https://graph.facebook.com/v18.0/oauth/access_token", headers={
            "Authorization": "Bearer",  # not used for this endpoint
        }, data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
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
            "handle": u.get("name") or u.get("email"),
            "profile_url": u.get("link", ""),
        }

    def _get_user(self, access_token: str) -> dict:
        return http_json("GET", "https://graph.facebook.com/v18.0/me?fields=id,name,email,link,friends", headers={
            "Authorization": f"Bearer {access_token}",
        })

    def fetch_metrics(self, access_token: str, handle: str | None = None, client_id: str = "") -> dict:
        u = self._get_user(access_token)
        if not u.get("ok"):
            return u
        friends = u.get("friends", {})
        return {
            "ok": True,
            "follower_count": friends.get("summary", {}).get("total_count", 0) if isinstance(friends, dict) else 0,
            "post_count": 0,
            "engagement_rate": 0,
            "last_post_subject": "",
            "last_post_at": None,
            "handle": handle or u.get("name"),
            "platform_user_id": u.get("id"),
        }

    def post(self, access_token: str, page_id: str, message: str) -> dict:
        return http_json("POST", f"https://graph.facebook.com/v18.0/{page_id}/feed", headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        }, data={"message": message})
