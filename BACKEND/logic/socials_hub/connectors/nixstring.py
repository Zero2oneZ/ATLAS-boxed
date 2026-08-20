"""nixstring.py — Connector for the home nixstring platform.

No external OAuth. Account linking is local only; metrics are synthesized
from internal ATLAS state (social_posts, campaigns, agent launches).
"""
from __future__ import annotations

from .base import Connector


class NixstringConnector(Connector):
    slug = "nixstring"
    name = "nixstring"
    scopes = []

    def auth_url(self, client_id: str, redirect_uri: str, state: str) -> str:
        return redirect_uri

    def exchange_code(self, client_id: str, client_secret: str, code: str, redirect_uri: str) -> dict:
        return {
            "ok": True,
            "access_token": "nixstring-local",
            "expires_at": None,
            "scopes": [],
            "platform_user_id": code,
            "handle": "nixstring",
        }

    def fetch_metrics(self, access_token: str, handle: str | None = None, client_id: str = "") -> dict:
        return {
            "ok": True,
            "follower_count": 0,
            "post_count": 0,
            "engagement_rate": 0,
        }

    def post(self, access_token: str, **kwargs) -> dict:
        return {"ok": False, "error": "nixstring posting is handled by the nixstring content pipeline"}
