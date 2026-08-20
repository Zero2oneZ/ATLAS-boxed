#!/data/Projects/ATLAS/.venv/bin/python3
"""install_server/server.py — Novel hash generation + device claim endpoint.

Port :7835

API surface:
  GET  /health
  POST /api/install/novel_hash     → request a novel install hash
  POST /api/install/claim          → device claims the hash + posts fingerprint
  GET  /api/install/{hash}         → lookup install record

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
ATLAS = ROOT.parents[2]

sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "install_hub"))
import store

DEFAULT_PORT = 7835
VERSION = "0.1.0"


def _json(handler, data, status=200):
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


def _parse_body(handler) -> dict:
    body = _read_body(handler)
    if not body:
        return {}
    try:
        return json.loads(body.decode("utf-8"))
    except Exception:
        return {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[install] {self.address_string()} - {fmt % args}")

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/health":
            _json(self, {"ok": True, "version": VERSION, "btc_height": store.current_btc_height()})
            return

        # Lookup install record by hash
        if path.startswith("/api/install/") and len(path) > len("/api/install/"):
            novel_hash = path[len("/api/install/"):]
            rec = store.get_install(novel_hash)
            if rec:
                _json(self, {"ok": True, "install": rec})
            else:
                _json(self, {"ok": False, "error": "Not found"}, 404)
            return

        self.send_error(404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/install/novel_hash":
            body = _parse_body(self)
            # Gather request metadata
            client_ip = self.headers.get("X-Forwarded-For", self.client_address[0])
            user_agent = self.headers.get("User-Agent", "")
            order_nonce = store.next_order_nonce()
            btc_height = store.current_btc_height()

            # Generate novel hash: SHA256(btc_height + ip + ua + order_nonce + timestamp + random)
            ts = int(time.time())
            entropy = os.urandom(32).hex()
            payload = f"{btc_height}:{client_ip}:{user_agent}:{order_nonce}:{ts}:{entropy}"
            novel_hash = hashlib.sha256(payload.encode()).hexdigest()

            install_id = store.create_install(
                novel_hash=novel_hash,
                btc_height=btc_height,
                client_ip=client_ip,
                user_agent=user_agent,
                order_nonce=order_nonce,
            )

            # Genesis challenge: device must respond with proof of possession
            challenge = os.urandom(16).hex()
            store.set_challenge(novel_hash, challenge)

            _json(self, {
                "ok": True,
                "install_id": install_id,
                "novel_hash": novel_hash,
                "btc_height": btc_height,
                "genesis_challenge": challenge,
                "expires_at": ts + 3600,  # 1 hour to claim
            })
            return

        if path == "/api/install/claim":
            body = _parse_body(self)
            novel_hash = body.get("novel_hash")
            device_hash = body.get("device_hash")
            hardware_json = body.get("hardware_json", {})
            challenge_response = body.get("challenge_response")
            user_id = body.get("user_id", "anonymous")

            if not novel_hash or not device_hash:
                _json(self, {"ok": False, "error": "novel_hash and device_hash required"}, 400)
                return

            rec = store.get_install(novel_hash)
            if not rec:
                _json(self, {"ok": False, "error": "Invalid novel_hash"}, 400)
                return
            if rec.get("claimed_at"):
                _json(self, {"ok": False, "error": "Already claimed"}, 409)
                return

            # Verify challenge response
            expected = hashlib.sha256((rec.get("challenge") + device_hash).encode()).hexdigest()
            if challenge_response != expected:
                _json(self, {"ok": False, "error": "Invalid challenge_response"}, 403)
                return

            store.claim_install(novel_hash, device_hash, hardware_json, user_id)

            # Register as DCC agent (kind=device)
            try:
                import subprocess
                agent_id = f"device-{device_hash[:16]}"
                subprocess.run([
                    str(ATLAS / "bin" / "dcc"), "register", agent_id, "device",
                    f"Creator Hub app on {hardware_json.get('hostname','unknown')} — {hardware_json.get('gpu_type','CPU')}"
                ], capture_output=True, timeout=5)
                subprocess.run([
                    str(ATLAS / "bin" / "dcc"), "claim", "identity", f"install/{novel_hash[:8]}",
                    json.dumps({"device_hash": device_hash, "user_id": user_id, "claimed_at": int(time.time())})
                ], capture_output=True, timeout=5)
            except Exception as e:
                print(f"[install] DCC registration skipped: {e}")

            _json(self, {
                "ok": True,
                "status": "claimed",
                "device_hash": device_hash,
                "parent_hash": novel_hash,
            })
            return

        self.send_error(404)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Install hash server")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    store.init_schema()
    srv = ThreadingHTTPServer(("", args.port), Handler)
    print(f"[install] serving on :{args.port}")
    srv.serve_forever()
