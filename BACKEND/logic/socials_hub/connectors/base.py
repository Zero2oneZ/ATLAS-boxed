"""base.py — Shared OAuth / token primitives for social platform connectors.

Every connector implements the same surface:
  - auth_url(user_id, redirect_uri, state) -> str
  - exchange_code(code, redirect_uri) -> {access_token, refresh_token, expires_at, scopes, platform_user_id, handle}
  - refresh_token(refresh_token) -> {access_token, refresh_token, expires_at}
  - fetch_metrics(access_token) -> {follower_count, post_count, engagement_rate, last_post_subject, last_post_at}
  - post(access_token, **kwargs) -> {ok, platform_post_id}

Secrets are never stored by connectors; callers pass encrypted vault refs and decrypt
via settings_store only when needed.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import time
import urllib.parse
import urllib.request
from typing import Any


def http_json(method: str, url: str, headers: dict | None = None, data: dict | None = None, timeout: int = 30) -> dict:
    """Minimal JSON HTTP helper."""
    body = None
    if data:
        body = urllib.parse.urlencode(data).encode() if method == "POST" and not headers.get("Content-Type") == "application/json" else json.dumps(data).encode()
    req_headers = {**(headers or {}), "Accept": "application/json"}
    if body and "Content-Type" not in req_headers:
        req_headers["Content-Type"] = "application/x-www-form-urlencoded" if method == "POST" else "application/json"
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {"ok": True}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8") if hasattr(e, "read") else ""
        try:
            return {"ok": False, "status": e.code, "error": json.loads(raw)}
        except Exception:
            return {"ok": False, "status": e.code, "error": raw or str(e)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


class Connector:
    slug: str = ""
    name: str = ""
    scopes: list[str] = []

    def auth_url(self, client_id: str, redirect_uri: str, state: str) -> str:
        raise NotImplementedError

    def exchange_code(self, client_id: str, client_secret: str, code: str, redirect_uri: str) -> dict:
        raise NotImplementedError

    def refresh_token(self, client_id: str, client_secret: str, refresh_token: str) -> dict | None:
        return None

    def fetch_metrics(self, access_token: str, handle: str | None = None) -> dict:
        raise NotImplementedError

    def post(self, access_token: str, **kwargs: Any) -> dict:
        raise NotImplementedError


# Local import to avoid circular issues at module load.
import json  # noqa: E402
