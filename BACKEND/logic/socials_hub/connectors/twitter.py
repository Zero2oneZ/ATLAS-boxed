"""twitter.py — Twitter/X connector.

OAuth: https://twitter.com/i/oauth2/authorize
Token: https://api.twitter.com/2/oauth2/token
API: https://api.twitter.com/2
"""
from __future__ import annotations

from .base import Connector, http_json
import base64


class TwitterConnector(Connector):
    slug = "twitter"
    name = "Twitter / X"
    scopes = ["tweet.read", "tweet.write", "users.read", "offline.access"]

    def auth_url(self, client_id: str, redirect_uri: str, state: str) -> str:
        from urllib.parse import urlencode
        # PKCE: generate code challenge
        import secrets, hashlib
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()
        ).decode().rstrip("=")
        # Store verifier in state so callback can retrieve it
        payload = f"{state}:{verifier}"
        return (
            "https://twitter.com/i/oauth2/authorize?" + urlencode({
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": " ".join(self.scopes),
                "state": payload,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            })
        )

    def exchange_code(self, client_id: str, client_secret: str, code: str, redirect_uri: str, code_verifier: str) -> dict:
        credentials = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        r = http_json("POST", "https://api.twitter.com/2/oauth2/token", headers={
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/x-www-form-urlencoded",
        }, data={
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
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
            "expires_at": int(__import__('time').time()) + r.get("expires_in", 7200),
            "scopes": r.get("scope", "").split(),
            "platform_user_id": u.get("id"),
            "handle": u.get("username"),
            "profile_url": f"https://twitter.com/{u.get('username')}",
        }

    def refresh_token(self, client_id: str, client_secret: str, refresh_token: str) -> dict | None:
        credentials = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        return http_json("POST", "https://api.twitter.com/2/oauth2/token", headers={
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/x-www-form-urlencoded",
        }, data={
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        })

    def _get_user(self, access_token: str) -> dict:
        return http_json("GET", "https://api.twitter.com/2/users/me?user.fields=public_metrics", headers={
            "Authorization": f"Bearer {access_token}",
        })

    def fetch_metrics(self, access_token: str, handle: str | None = None) -> dict:
        u = self._get_user(access_token)
        if not u.get("ok"):
            return u
        data = u.get("data", {})
        metrics = data.get("public_metrics", {})
        return {
            "ok": True,
            "follower_count": metrics.get("followers_count", 0),
            "post_count": metrics.get("tweet_count", 0),
            "engagement_rate": 0,
            "last_post_subject": "",
            "last_post_at": None,
            "handle": data.get("username"),
            "platform_user_id": data.get("id"),
        }

    def post(self, access_token: str, text: str) -> dict:
        return http_json("POST", "https://api.twitter.com/2/tweets", headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        }, data={"text": text})
