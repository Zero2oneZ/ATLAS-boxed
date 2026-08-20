"""youtube.py — YouTube connector via Google OAuth.

OAuth:  https://accounts.google.com/o/oauth2/v2/auth
Token: https://oauth2.googleapis.com/token
API:   https://www.googleapis.com/youtube/v3
"""
from __future__ import annotations

from .base import Connector, http_json


class YouTubeConnector(Connector):
    slug = "youtube"
    name = "YouTube"
    scopes = [
        "https://www.googleapis.com/auth/youtube.readonly",
        "https://www.googleapis.com/auth/youtube.upload",
    ]

    def auth_url(self, client_id: str, redirect_uri: str, state: str) -> str:
        from urllib.parse import urlencode
        return (
            "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": " ".join(self.scopes),
                "state": state,
                "access_type": "offline",
                "prompt": "consent",
            })
        )

    def exchange_code(self, client_id: str, client_secret: str, code: str, redirect_uri: str) -> dict:
        r = http_json("POST", "https://oauth2.googleapis.com/token", headers={
            "Content-Type": "application/x-www-form-urlencoded",
        }, data={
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
            "expires_at": int(__import__('time').time()) + r.get("expires_in", 3600),
            "scopes": r.get("scope", "").split(),
            "platform_user_id": u.get("id"),
            "handle": u.get("email") or u.get("name"),
            "profile_url": u.get("picture", ""),
        }

    def refresh_token(self, client_id: str, client_secret: str, refresh_token: str) -> dict | None:
        return http_json("POST", "https://oauth2.googleapis.com/token", headers={
            "Content-Type": "application/x-www-form-urlencoded",
        }, data={
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        })

    def _get_user(self, access_token: str) -> dict:
        return http_json("GET", "https://www.googleapis.com/oauth2/v2/userinfo", headers={
            "Authorization": f"Bearer {access_token}",
        })

    def _get_channel(self, access_token: str) -> dict:
        # Uses the authenticated user's channel via mine=true
        return http_json("GET", "https://www.googleapis.com/youtube/v3/channels?part=snippet,statistics&mine=true", headers={
            "Authorization": f"Bearer {access_token}",
        })

    def fetch_metrics(self, access_token: str, handle: str | None = None, client_id: str = "") -> dict:
        c = self._get_channel(access_token)
        if not c.get("ok"):
            return c
        items = c.get("items", [])
        if not items:
            return {"ok": True, "follower_count": 0, "post_count": 0, "engagement_rate": 0}
        channel = items[0]
        stats = channel.get("statistics", {})
        snippet = channel.get("snippet", {})
        return {
            "ok": True,
            "follower_count": stats.get("subscriberCount", 0),
            "post_count": stats.get("videoCount", 0),
            "engagement_rate": 0,
            "last_post_subject": snippet.get("title", ""),
            "last_post_at": None,
            "avatar_url": snippet.get("thumbnails", {}).get("default", {}).get("url", ""),
            "handle": handle or snippet.get("customUrl", "") or snippet.get("title", ""),
            "platform_user_id": channel.get("id"),
        }

    def post(self, access_token: str, **kwargs) -> dict:
        # YouTube upload requires a multipart video upload; not available via this simple helper.
        return {"ok": False, "error": "YouTube video upload not implemented in basic connector"}
