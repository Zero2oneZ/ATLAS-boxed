#!/data/Projects/ATLAS/.venv/bin/python3
"""proxy_matrix/server.py — ATLAS recursive proxy entrypoint on :7800.

Reads BACKEND/registry/proxy_matrix_registry.json and routes requests by
longest matching path prefix to backend targets. Also exposes a health/routes
reflection API.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
REGISTRY = ROOT.parents[1] / "registry" / "proxy_matrix_registry.json"
DEFAULT_PORT = 7800
VERSION = "0.1.0"

# SECURITY (2026-08-19): never emit ACAO:*. Only reflect loopback origins —
# a 3rd-party page in the user's browser must not be able to read or drive
# the proxy (and through it, every backend). No Origin header (curl, server-
# side fetches) is same-machine traffic and needs no CORS header at all.
def _allowed_origin(handler) -> str | None:
    origin = handler.headers.get("Origin")
    if not origin:
        return None
    try:
        host = urlparse(origin).hostname
    except Exception:
        return None
    if host in ("127.0.0.1", "localhost", "::1"):
        return origin
    return None


def _load_registry() -> dict:
    try:
        return json.loads(REGISTRY.read_text())
    except Exception as e:
        return {
            "error": f"failed to load registry: {e}",
            "backends": [],
            "domains": [],
        }


def _match_path(path: str, backends: list[dict]) -> dict | None:
    best = None
    best_len = -1
    for be in backends:
        for prefix in be.get("paths", []):
            matched = False
            if prefix == "/" and path.startswith("/"):
                matched = True
            elif path == prefix or path.startswith(prefix + "/"):
                matched = True
            elif prefix.endswith("/") and path.startswith(prefix):
                matched = True
            if matched and len(prefix) > best_len:
                best = be
                best_len = len(prefix)
    return best


def _proxy_request(method: str, target: str, path: str, headers: dict, body: bytes | None) -> tuple[int, bytes, dict]:
    url = target.rstrip("/") + path
    req = urllib.request.Request(url, method=method, data=body)
    for k, v in headers.items():
        if k.lower() not in ("host", "content-length", "connection", "transfer-encoding"):
            req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            resp_body = resp.read()
            resp_headers = dict(resp.headers)
            return resp.status, resp_body, resp_headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)
    except Exception as e:
        return 502, json.dumps({"error": f"proxy failed: {e}"}).encode(), {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[proxy_matrix] {self.address_string()} - {fmt % args}")

    def _send_json(self, data: dict, status: int = 200):
        body = json.dumps(data, indent=2, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        o = _allowed_origin(self)
        if o:
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0"))
        return self.rfile.read(length) if length > 0 else b""

    def do_OPTIONS(self):
        o = _allowed_origin(self)
        if not o:
            self.send_response(403)
            self.end_headers()
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", o)
        self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def _route(self, method: str):
        path = urlparse(self.path).path
        registry = _load_registry()
        backends = registry.get("backends", [])

        # reflection routes
        if path == "/api/proxy/health":
            self._send_json({"ok": True, "version": VERSION, "port": DEFAULT_PORT, "registry": str(REGISTRY)})
            return
        if path == "/api/proxy/routes":
            self._send_json(registry)
            return

        be = _match_path(path, backends)
        if be is None:
            self._send_json({"error": "no backend for path", "path": path}, 404)
            return

        body = self._read_body()
        headers = {k: v for k, v in self.headers.items()}
        status, resp_body, resp_headers = _proxy_request(method, be["target"], self.path, headers, body)

        self.send_response(status)
        for k, v in resp_headers.items():
            if k.lower() not in ("transfer-encoding", "connection", "content-length"):
                self.send_header(k, v)
        o = _allowed_origin(self)
        if o:
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Vary", "Origin")
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        self.wfile.write(resp_body)

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PATCH(self):
        self._route("PATCH")

    def do_PUT(self):
        self._route("PUT")

    def do_DELETE(self):
        self._route("DELETE")


def serve(port: int = DEFAULT_PORT):
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"[proxy_matrix] serving on http://127.0.0.1:{port}/")
    print(f"[proxy_matrix] registry: {REGISTRY}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[proxy_matrix] shutting down")
        server.shutdown()


def main():
    ap = argparse.ArgumentParser(description="ATLAS proxy_matrix")
    ap.add_argument("cmd", nargs="?", default=None, help="ignored compatibility stub (e.g. 'serve')")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    serve(args.port)


if __name__ == "__main__":
    main()
