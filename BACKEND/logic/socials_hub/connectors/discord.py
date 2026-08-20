"""discord.py — Discord connector.

OAuth: https://discord.com/oauth2/authorize
Token: https://discord.com/api/v10/oauth2/token
API: https://discord.com/api/v10
"""
from __future__ import annotations

from .base import Connector, http_json


class DiscordConnector(Connector):
    slug = "discord"
    name = "Discord"
    scopes = ["identify", "email", "guilds", "bot"]

    def auth_url(self, client_id: str, redirect_uri: str, state: str) -> str:
        from urllib.parse import urlencode
        return (
            "https://discord.com/oauth2/authorize?" + urlencode({
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": " ".join(self.scopes),
                "state": state,
                "permissions": "274877910080",  # send messages, manage channels, etc.
            })
        )

    def exchange_code(self, client_id: str, client_secret: str, code: str, redirect_uri: str) -> dict:
        r = http_json("POST", "https://discord.com/api/v10/oauth2/token", headers={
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
            "expires_at": r.get("expires_at"),
            "scopes": r.get("scope", "").split(),
            "platform_user_id": u.get("id"),
            "handle": u.get("username"),
            "profile_url": f"https://discord.com/users/{u.get('id')}",
            "avatar_url": f"https://cdn.discordapp.com/avatars/{u.get('id')}/{u.get('avatar')}.png" if u.get("avatar") else "",
        }

    def _get_user(self, access_token: str) -> dict:
        return http_json("GET", "https://discord.com/api/v10/users/@me", headers={
            "Authorization": f"Bearer {access_token}",
        })

    def refresh_token(self, client_id: str, client_secret: str, refresh_token: str) -> dict | None:
        return http_json("POST", "https://discord.com/api/v10/oauth2/token", headers={
            "Content-Type": "application/x-www-form-urlencoded",
        }, data={
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        })

    def fetch_metrics(self, access_token: str, handle: str | None = None) -> dict:
        u = self._get_user(access_token)
        if not u.get("ok"):
            return u
        guilds = http_json("GET", "https://discord.com/api/v10/users/@me/guilds", headers={
            "Authorization": f"Bearer {access_token}",
        })
        return {
            "ok": True,
            "follower_count": len(guilds.get("ok", False) and guilds.get("data", []) or []),
            "post_count": 0,
            "engagement_rate": 0,
            "last_post_subject": "",
            "last_post_at": None,
            "avatar_url": f"https://cdn.discordapp.com/avatars/{u.get('id')}/{u.get('avatar')}.png" if u.get("avatar") else "",
            "handle": u.get("username"),
            "platform_user_id": u.get("id"),
        }

    def post(self, access_token: str, channel_id: str, message: str) -> dict:
        return http_json("POST", f"https://discord.com/api/v10/channels/{channel_id}/messages", headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        }, data={"content": message})
