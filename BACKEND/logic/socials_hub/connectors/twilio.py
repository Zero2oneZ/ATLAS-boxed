"""twilio.py — Twilio connector (API key + secret, no OAuth).

API: https://api.twilio.com/2010-04-01/
"""
from __future__ import annotations

from .base import Connector, http_json


class TwilioConnector(Connector):
    slug = "twilio"
    name = "Twilio"
    scopes = []

    def auth_url(self, client_id: str, redirect_uri: str, state: str) -> str:
        # Twilio uses API keys, not OAuth flows for basic usage.
        return "https://console.twilio.com/"

    def _account(self, account_sid: str, auth_token: str) -> dict:
        import base64
        creds = base64.b64encode(f"{account_sid}:{auth_token}".encode()).decode()
        return http_json("GET", f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}.json", headers={
            "Authorization": f"Basic {creds}",
        })

    def fetch_metrics(self, access_token: str, handle: str | None = None, client_id: str = "") -> dict:
        # access_token is used as the auth_token; account_sid should be in handle or kwargs
        account_sid = handle or ""
        if not account_sid:
            return {"ok": True, "follower_count": 0, "post_count": 0, "engagement_rate": 0}
        r = self._account(account_sid, access_token)
        if not r.get("ok"):
            return r
        return {
            "ok": True,
            "follower_count": 0,
            "post_count": 0,
            "engagement_rate": 0,
            "handle": r.get("friendly_name") or account_sid,
            "platform_user_id": r.get("sid"),
        }

    def post(self, access_token: str, account_sid: str, to: str, from_: str, body: str) -> dict:
        import base64
        creds = base64.b64encode(f"{account_sid}:{access_token}".encode()).decode()
        return http_json("POST", f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json", headers={
            "Authorization": f"Basic {creds}",
            "Content-Type": "application/x-www-form-urlencoded",
        }, data={
            "To": to,
            "From": from_,
            "Body": body,
        })
