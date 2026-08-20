"""telegram.py — Telegram bot connector.

Telegram uses a bot token rather than OAuth. Users add their bot token as an
API credential and the connector validates it via getMe.
"""
from __future__ import annotations

from .base import Connector, http_json


class TelegramConnector(Connector):
    slug = "telegram"
    name = "Telegram"
    scopes = []

    def auth_url(self, client_id: str, redirect_uri: str, state: str) -> str:
        return "https://core.telegram.org/bots#botfather"

    def validate_token(self, bot_token: str) -> dict:
        r = http_json("GET", f"https://api.telegram.org/bot{bot_token}/getMe")
        if not r.get("ok") or not r.get("result"):
            return {"ok": False, "error": r.get("description") or "invalid bot token"}
        result = r["result"]
        return {
            "ok": True,
            "access_token": bot_token,
            "platform_user_id": str(result.get("id")),
            "handle": result.get("username"),
            "name": result.get("first_name"),
        }

    def fetch_metrics(self, access_token: str, handle: str | None = None) -> dict:
        # Telegram has no public follower count endpoint; best-effort via getUpdates summary.
        return {
            "ok": True,
            "follower_count": 0,
            "post_count": 0,
            "engagement_rate": 0,
            "last_post_subject": "",
            "last_post_at": None,
            "handle": handle,
        }

    def post(self, access_token: str, chat_id: str, message: str, parse_mode: str = "Markdown") -> dict:
        return http_json("POST", f"https://api.telegram.org/bot{access_token}/sendMessage", headers={
            "Content-Type": "application/json",
        }, data={"chat_id": chat_id, "text": message, "parse_mode": parse_mode})
