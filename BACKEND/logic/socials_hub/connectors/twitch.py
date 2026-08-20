"""twitch.py — Twitch connector.

OAuth: https://id.twitch.tv/oauth2/authorize
Token: https://id.twitch.tv/oauth2/token
API: https://api.twitch.tv/helix
"""
from __future__ import annotations

from .base import Connector, http_json


class TwitchConnector(Connector):
    slug = "twitch"
    name = "Twitch"
    scopes = ["user:read:email", "user:read:chat", "user:write:chat", "user:bot", "channel:bot", "moderator:read:followers"]

    def auth_url(self, client_id: str, redirect_uri: str, state: str) -> str:
        from urllib.parse import urlencode
        return (
            "https://id.twitch.tv/oauth2/authorize?" + urlencode({
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": " ".join(self.scopes),
                "state": state,
            })
        )

    def exchange_code(self, client_id: str, client_secret: str, code: str, redirect_uri: str) -> dict:
        r = http_json("POST", "https://id.twitch.tv/oauth2/token", data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        })
        if not r.get("ok"):
            return r
        access = r.get("access_token")
        # Validate + get user
        u = self._get_user(access, client_id)
        if not u.get("ok"):
            return u
        return {
            "ok": True,
            "access_token": access,
            "refresh_token": r.get("refresh_token"),
            "expires_at": None,  # Twitch tokens do not expire unless revoked
            "scopes": r.get("scope", "").split(),
            "platform_user_id": u["id"],
            "handle": u.get("login") or u.get("display_name"),
            "profile_url": f"https://twitch.tv/{u.get('login')}",
        }

    def _get_user(self, access_token: str, client_id: str) -> dict:
        r = http_json("GET", "https://api.twitch.tv/helix/users", headers={
            "Authorization": f"Bearer {access_token}",
            "Client-Id": client_id,
        })
        if not r.get("ok"):
            return r
        data = (r.get("data") or [None])[0]
        if not data:
            return {"ok": False, "error": "no user returned"}
        return {"ok": True, **data}

    def fetch_metrics(self, access_token: str, handle: str | None = None, client_id: str = "") -> dict:
        u = self._get_user(access_token, client_id)
        if not u.get("ok"):
            return u
        return {
            "ok": True,
            "follower_count": 0,  # requires channel:read:subscriptions or EventSub for accurate count
            "post_count": 0,
            "engagement_rate": 0,
            "last_post_subject": "",
            "last_post_at": None,
            "avatar_url": u.get("profile_image_url"),
            "handle": u.get("login") or u.get("display_name"),
            "platform_user_id": u.get("id"),
        }

    def post(self, access_token: str, message: str, broadcaster_id: str, sender_id: str, client_id: str = "") -> dict:
        r = http_json("POST", "https://api.twitch.tv/helix/chat/messages", headers={
            "Authorization": f"Bearer {access_token}",
            "Client-Id": client_id,
            "Content-Type": "application/json",
        }, data={
            "broadcaster_id": broadcaster_id,
            "sender_id": sender_id,
            "message": message,
        })
        return {"ok": r.get("ok", False), "result": r}
