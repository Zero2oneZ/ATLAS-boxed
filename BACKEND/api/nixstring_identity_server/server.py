#!/data/Projects/ATLAS/.venv/bin/python3
"""nixstring_identity_server/server.py — Settings + Secrets + Payments Hub API.

Port :7827

Public surface:
  GET  /health
  GET  /api/settings/services              → list all connectable services
  GET  /api/settings/services/{slug}       → one service + fields needed
  POST /api/settings/services/{slug}/connect → connect a service (create user_service row)
  DELETE /api/settings/services/{us_id}    → disconnect + delete creds
  POST /api/settings/credentials             → store API key / token
  GET  /api/settings/credentials             → list user creds (no values)
  DELETE /api/settings/credentials/{id}    → delete one cred
  POST /api/settings/oauth/store           → store OAuth access+refresh tokens
  GET  /api/settings/oauth/{us_id}         → get OAuth token metadata (no tokens)
  POST /api/settings/payment-methods         → add Stripe payment method ref
  GET  /api/settings/payment-methods         → list payment methods
  DELETE /api/settings/payment-methods/{id}  → remove payment method
  POST /api/settings/prefs                   → set generic pref
  GET  /api/settings/prefs                   → get all prefs
  GET  /api/settings/dashboard               → user dashboard (services + payments + prefs)

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import urllib.request

SOCIALS_HUB = os.environ.get("SOCIALS_HUB_URL", "http://127.0.0.1:7828")


def _sync_directory(user_id, username=None, display_name=None, bio=None, avatar_url=None):
    """Best-effort projection into the socials_hub users directory (2026-08-18).
    Never blocks or fails the caller — the directory is a cache, not the truth."""
    try:
        data = json.dumps({"user_id": user_id, "username": username, "display_name": display_name,
                           "bio": bio, "avatar_url": avatar_url}).encode()
        req = urllib.request.Request(SOCIALS_HUB + "/api/socials/users/sync", data=data,
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent
ATLAS = ROOT.parents[2]

# Add logic module to path
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "nixstring_identity"))
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "gpu_pool"))
import settings_store
import pool_store
import kyc
import payouts

DEFAULT_PORT = 7827
VERSION = "0.1.0"


def _json(handler, data: Any, status: int = 200):
    body = json.dumps(data, indent=2, default=str).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    handler.wfile.write(body)


def _read_body(handler) -> bytes:
    length = int(handler.headers.get("Content-Length", "0"))
    return handler.rfile.read(length) if length > 0 else b""


def _read_json(handler) -> dict:
    body = _read_body(handler)
    if not body:
        return {}
    try:
        return json.loads(body.decode("utf-8"))
    except Exception:
        return {}


def _parse_multipart(handler) -> dict:
    """Lightweight multipart/form-data parser. Returns {field_name: bytes, ...}."""
    content_type = handler.headers.get("Content-Type", "")
    if not content_type.startswith("multipart/form-data"):
        return {}
    boundary = None
    for part in content_type.split(";"):
        part = part.strip()
        if part.startswith("boundary="):
            boundary = part.split("=", 1)[1].strip('"')
            break
    if not boundary:
        return {}
    body = _read_body(handler)
    if not body:
        return {}
    bnd = ("--" + boundary).encode()
    parts = body.split(bnd)
    out = {}
    for p in parts:
        p = p.lstrip(b"\r\n")
        if not p or p == b"--":
            continue
        head, _, data = p.partition(b"\r\n\r\n")
        for line in head.decode("utf-8", errors="ignore").split("\r\n"):
            if line.lower().startswith("content-disposition:"):
                # Extract name="field" and filename="file.jpg"
                name = None
                for seg in line.split(";"):
                    seg = seg.strip()
                    if seg.startswith('name="'):
                        name = seg[6:].split('"', 1)[0]
                if name:
                    out[name] = data.rstrip(b"\r\n")
    return out


def _user_from_qs(qs: dict) -> str:
    """Best-effort user identification. In production, validate JWT/session."""
    return qs.get("user_id", ["anonymous"])[0]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[identity] {self.address_string()} - {fmt % args}")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        user_id = _user_from_qs(qs)

        if path in ("/", "/health"):
            _json(self, {"ok": True, "version": VERSION, "port": DEFAULT_PORT, "service": "nixstring_identity"})
            return

        # ── Service Registry ──
        if path == "/api/settings/services":
            category = qs.get("category", [None])[0]
            rows = settings_store.list_services(category=category)
            # Don't return all field details in list; just summary
            summary = [{"service_id": r["service_id"], "slug": r["slug"], "name": r["name"],
                        "category": r["category"], "icon": r.get("icon"), "auth_type": r["auth_type"]}
                       for r in rows]
            _json(self, {"ok": True, "services": summary})
            return

        if path.startswith("/api/settings/services/") and len(path.split("/")) == 5:
            slug = path.split("/")[-1]
            svc = settings_store.get_service_by_slug(slug)
            if not svc:
                _json(self, {"ok": False, "error": "service not found"}, 404)
                return
            _json(self, {"ok": True, "service": svc})
            return

        # ── Credentials (metadata only) ──
        if path == "/api/settings/credentials":
            us_id = qs.get("us_id", [None])[0]
            cred_type = qs.get("type", [None])[0]
            creds = settings_store.get_credentials(user_id, us_id=us_id, cred_type=cred_type, decrypt=False)
            # Strip sensitive fields from response
            for c in creds:
                c.pop("value_enc", None)
                c.pop("value", None)
            _json(self, {"ok": True, "credentials": creds})
            return

        # ── OAuth tokens (metadata only) ──
        if path.startswith("/api/settings/oauth/") and len(path.split("/")) == 5:
            us_id = path.split("/")[-1]
            tok = settings_store.get_oauth_token(user_id, us_id, decrypt=False)
            if not tok:
                _json(self, {"ok": False, "error": "no active token"}, 404)
                return
            tok.pop("access_enc", None)
            tok.pop("refresh_enc", None)
            tok.pop("access_token", None)
            tok.pop("refresh_token", None)
            _json(self, {"ok": True, "token": tok})
            return

        # ── Payment methods ──
        if path == "/api/settings/payment-methods":
            pms = settings_store.list_payment_methods(user_id)
            _json(self, {"ok": True, "payment_methods": pms})
            return

        # ── User prefs ──
        if path == "/api/settings/prefs":
            scope = qs.get("scope", [None])[0]
            prefix = qs.get("prefix", [None])[0]
            prefs = settings_store.get_settings(user_id, scope=scope, prefix=prefix)
            _json(self, {"ok": True, "prefs": prefs})
            return

        # ── Dashboard ──
        if path == "/api/settings/dashboard":
            dash = settings_store.get_user_dashboard(user_id)
            _json(self, dash)
            return

        # ── Auth / Profile ──
        if path == "/api/auth/me":
            # In production: validate session/JWT. Here: user_id from query.
            user = settings_store.get_user(user_id)
            if not user:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            _json(self, {"ok": True, "user": user})
            return
        if path == "/api/auth/check-username":
            username = qs.get("username", [""])[0].strip()
            if not username:
                _json(self, {"ok": False, "error": "username required"}, 400)
                return
            taken = settings_store.get_user(username) is not None
            _json(self, {"ok": True, "username": username, "available": not taken})
            return

        # ── KYC ──
        if path == "/api/me/kyc":
            _json(self, kyc.get_status(user_id))
            return

        # ── Payouts / Connect ──
        if path == "/api/me/connect":
            _json(self, payouts.get_connect_account(user_id) or {"ok": False, "error": "no connect account"})
            return
        if path == "/api/me/payouts":
            _json(self, {"ok": True, "payouts": payouts.list_payouts(user_id)})
            return

        _json(self, {"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        body = _read_json(self)
        user_id = body.get("user_id", "anonymous")

        # ── Connect a service ──
        if path.startswith("/api/settings/services/") and path.endswith("/connect"):
            slug = path.split("/")[-2]
            svc = settings_store.get_service_by_slug(slug)
            if not svc:
                _json(self, {"ok": False, "error": "service not found"}, 404)
                return
            display_name = body.get("display_name", svc["name"])
            config = body.get("config", {})
            us_id = settings_store.connect_service(user_id, svc["service_id"], display_name=display_name, config=config)
            _json(self, {"ok": True, "us_id": us_id, "service": svc["name"], "connected": True})
            return

        # ── Store API credential ──
        if path == "/api/settings/credentials":
            us_id = body.get("us_id")
            cred_type = body.get("cred_type", "api_key")
            value = body.get("value")
            label = body.get("label", "")
            expires_at = body.get("expires_at")
            if not us_id or not value:
                _json(self, {"ok": False, "error": "us_id and value required"}, 400)
                return
            cred_id = settings_store.store_credential(user_id, us_id, cred_type, value, label=label, expires_at=expires_at)
            _json(self, {"ok": True, "cred_id": cred_id, "stored": True})
            return

        # ── Store OAuth token ──
        if path == "/api/settings/oauth/store":
            us_id = body.get("us_id")
            access_token = body.get("access_token")
            refresh_token = body.get("refresh_token")
            expires_at = body.get("expires_at")
            scopes = body.get("scopes", [])
            if not us_id or not access_token:
                _json(self, {"ok": False, "error": "us_id and access_token required"}, 400)
                return
            tok_id = settings_store.store_oauth_token(user_id, us_id, access_token,
                                                        refresh_token=refresh_token,
                                                        expires_at=expires_at, scopes=scopes)
            _json(self, {"ok": True, "tok_id": tok_id, "stored": True})
            return

        # ── Add payment method ──
        if path == "/api/settings/payment-methods":
            stripe_pm_id = body.get("stripe_pm_id")
            brand = body.get("brand")
            last4 = body.get("last4")
            exp_month = body.get("exp_month")
            exp_year = body.get("exp_year")
            billing = body.get("billing", {})
            if not stripe_pm_id:
                _json(self, {"ok": False, "error": "stripe_pm_id required"}, 400)
                return
            pm_id = settings_store.add_payment_method(user_id, stripe_pm_id, brand, last4,
                                                       exp_month, exp_year, billing)
            _json(self, {"ok": True, "pm_id": pm_id})
            return

        # ── Set pref ──
        if path == "/api/settings/prefs":
            key = body.get("key")
            value = body.get("value")
            scope = body.get("scope", "account")
            value_type = body.get("value_type", "string")
            if key is None or value is None:
                _json(self, {"ok": False, "error": "key and value required"}, 400)
                return
            r = settings_store.set_setting(user_id, key, value, scope=scope, value_type=value_type)
            _json(self, r)
            return

        # ── Auth ──
        if path == "/api/auth/register":
            username = body.get("username")
            email = body.get("email")
            password = body.get("password")
            display_name = body.get("display_name", "")
            if not username or not email or not password:
                _json(self, {"ok": False, "error": "username, email, and password required"}, 400)
                return
            try:
                uid = settings_store.register_user(username, email, password, display_name=display_name)
                _sync_directory(uid, username=username, display_name=display_name)
                _json(self, {"ok": True, "user_id": uid, "registered": True})
            except Exception as e:
                _json(self, {"ok": False, "error": str(e)}, 400)
            return

        if path == "/api/auth/login":
            ident = body.get("username") or body.get("email")
            password = body.get("password")
            if not ident or not password:
                _json(self, {"ok": False, "error": "username/email and password required"}, 400)
                return
            user = settings_store.login_user(ident, password)
            if not user:
                _json(self, {"ok": False, "error": "invalid credentials"}, 401)
                return
            _json(self, {"ok": True, "user": user})
            return

        # ── Avatar Upload ──
        if path == "/api/auth/avatar":
            user_id = body.get("user_id", "anonymous")
            files = _parse_multipart(self)
            avatar = files.get("avatar")
            if not avatar:
                _json(self, {"ok": False, "error": "avatar file required (multipart field 'avatar')"}, 400)
                return
            ext = mimetypes.guess_extension(self.headers.get("Content-Type", "").split(";")[0]) or ".png"
            if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
                ext = ".png"
            out_dir = ATLAS / "MEDIA" / "import" / "avatars"
            out_dir.mkdir(parents=True, exist_ok=True)
            fname = f"{user_id}_{int(time.time())}{ext}"
            fpath = out_dir / fname
            with open(fpath, "wb") as f:
                f.write(avatar)
            avatar_url = f"/media/import/avatars/{fname}"
            settings_store.update_user(user_id, avatar_url=avatar_url)
            _sync_directory(user_id, avatar_url=avatar_url)
            _json(self, {"ok": True, "avatar_url": avatar_url})
            return

        # ── AI Avatar Generation ── submits to ComfyUI worker pool
        if path == "/api/auth/avatar/ai":
            user_id = body.get("user_id", "anonymous")
            prompt = body.get("prompt", "portrait avatar futuristic cyberpunk neon cyan")

            # Minimal ComfyUI workflow: checkpoint → ksampler → save image
            workflow = {
                "1": {"inputs": {"ckpt_name": "sd_xl_base_1.0.safetensors"},
                      "class_type": "CheckpointLoaderSimple"},
                "2": {"inputs": {"width": 512, "height": 512, "batch_size": 1},
                      "class_type": "EmptyLatentImage"},
                "3": {"inputs": {"seed": int(time.time()) % 2**32, "steps": 20, "cfg": 7,
                                 "sampler_name": "euler", "scheduler": "normal",
                                 "denoise": 1.0, "model": ["1", 0], "positive": ["4", 0],
                                 "negative": ["5", 0], "latent_image": ["2", 0]},
                      "class_type": "KSampler"},
                "4": {"inputs": {"text": prompt, "clip": ["1", 1]},
                      "class_type": "CLIPTextEncode"},
                "5": {"inputs": {"text": "blurry, low quality, distorted", "clip": ["1", 1]},
                      "class_type": "CLIPTextEncode"},
                "6": {"inputs": {"samples": ["3", 0], "vae": ["1", 2]},
                      "class_type": "VAEDecode"},
                "7": {"inputs": {"filename_prefix": f"avatar_{user_id}", "images": ["6", 0]},
                      "class_type": "SaveImage"},
            }

            jid = pool_store.submit_render_job("comfyui", workflow, model_id="avatar")
            _json(self, {"ok": True, "queued": True, "job_id": jid, "avatar_url": None})
            return

        # ── KYC ──
        if path == "/api/me/kyc/start":
            redirect_url = body.get("redirect_url")
            _json(self, kyc.start_verification(user_id, redirect_url=redirect_url))
            return
        if path == "/api/me/kyc/webhook":
            _json(self, kyc.handle_webhook(body))
            return

        # ── Stripe Connect / Payouts ──
        if path == "/api/me/connect/onboard":
            redirect_origin = body.get("redirect_origin")
            _json(self, payouts.create_connect_account(
                user_id,
                account_type=body.get("account_type", "express"),
                business_type=body.get("business_type", "individual"),
                redirect_origin=redirect_origin,
            ))
            return
        if path == "/api/me/connect/refresh":
            _json(self, payouts.refresh_connect_status(user_id))
            return
        if path == "/api/me/payouts/queue":
            r = payouts.queue_payout(
                user_id,
                amount_cents=int(body.get("amount_cents", 0)),
                kind=body.get("kind", "reseller"),
                order_id=body.get("order_id"),
                metadata=body.get("metadata"),
            )
            _json(self, r)
            return

        _json(self, {"error": "not found"}, 404)

    def do_PATCH(self):
        parsed = urlparse(self.path)
        path = parsed.path
        body = _read_json(self)
        user_id = body.get("user_id", "anonymous")

        if path == "/api/auth/me":
            updates = {k: v for k, v in body.items() if k in ("display_name", "bio", "avatar_url")}
            if not updates:
                _json(self, {"ok": False, "error": "no valid fields to update"}, 400)
                return
            ok = settings_store.update_user(user_id, **updates)
            if ok:
                _sync_directory(user_id, display_name=updates.get("display_name"),
                                bio=updates.get("bio"), avatar_url=updates.get("avatar_url"))
            _json(self, {"ok": ok})
            return

        _json(self, {"error": "not found"}, 404)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        user_id = _user_from_qs(qs)

        # ── Disconnect service ──
        if path.startswith("/api/settings/services/") and len(path.split("/")) == 5:
            us_id = path.split("/")[-1]
            r = settings_store.disconnect_service(us_id, user_id)
            _json(self, r)
            return

        # ── Delete credential ──
        if path.startswith("/api/settings/credentials/") and len(path.split("/")) == 5:
            cred_id = path.split("/")[-1]
            r = settings_store.delete_credential(cred_id, user_id)
            _json(self, r)
            return

        # ── Delete payment method ──
        if path.startswith("/api/settings/payment-methods/") and len(path.split("/")) == 5:
            pm_id = path.split("/")[-1]
            r = settings_store.delete_payment_method(pm_id, user_id)
            _json(self, r)
            return

        _json(self, {"error": "not found"}, 404)


def serve(port: int = DEFAULT_PORT):
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"[identity] serving on http://127.0.0.1:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[identity] shutting down")
        server.shutdown()


def main():
    ap = argparse.ArgumentParser(description="nixstring identity/settings server")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    serve(args.port)


if __name__ == "__main__":
    main()
