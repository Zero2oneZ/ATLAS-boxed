#!/data/Projects/ATLAS/.venv/bin/python3
"""nixportal_server/server.py — NixPortal API (reddit × craigslist × ecommerce + topics).

Port :7833

Public surface:
  GET  /health
  GET  /api/portal/dashboard             → aggregate counts
  GET  /api/portal/threads?kind=...&scope=...&guild_id=...&tag=...&sort=...&limit=...
  GET  /api/portal/threads/{id}          → thread + replies + listing
  POST /api/portal/threads               → create thread
  PATCH /api/portal/threads/{id}         → update thread
  DELETE /api/portal/threads/{id}        → soft-remove thread
  POST /api/portal/threads/{id}/vote     → up/down vote
  GET  /api/portal/threads/{id}/replies   → list replies
  POST /api/portal/threads/{id}/replies   → create reply
  POST /api/portal/threads/{id}/watch     → add to watchlist
  DELETE /api/portal/threads/{id}/watch  → remove from watchlist

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
ATLAS = ROOT.parents[2]

sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "nixstring_portal"))
import store as portal_store

DEFAULT_PORT = 7833
VERSION = "0.1.0"


def _json(handler, data, status=200):
    body = json.dumps(data, indent=2, default=str).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    handler.wfile.write(body)


def _read_json(handler) -> dict:
    length = int(handler.headers.get("Content-Length", "0"))
    if not length:
        return {}
    try:
        return json.loads(handler.rfile.read(length).decode("utf-8"))
    except Exception:
        return {}


def _user_from_qs(qs: dict) -> str:
    return qs.get("user_id", ["anonymous"])[0]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[nixportal] {self.address_string()} - {fmt % args}")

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
            _json(self, {"ok": True, "version": VERSION, "port": DEFAULT_PORT, "service": "nixportal"})
            return

        if path == "/api/portal/dashboard":
            _json(self, portal_store.get_portal_dashboard(user_id))
            return

        if path == "/api/portal/threads":
            rows = portal_store.list_threads(
                kind=qs.get("kind", [None])[0],
                scope=qs.get("scope", [None])[0],
                guild_id=qs.get("guild_id", [None])[0],
                user_id=qs.get("user_id", [None])[0],
                tag=qs.get("tag", [None])[0],
                sort=qs.get("sort", ["hot"])[0],
                limit=int(qs.get("limit", ["50"])[0]),
                offset=int(qs.get("offset", ["0"])[0]),
            )
            _json(self, {"ok": True, "threads": rows, "count": len(rows)})
            return

        if path.startswith("/api/portal/threads/") and path.endswith("/replies"):
            thread_id = path.split("/")[-2]
            portal_store.increment_views(thread_id)
            replies = portal_store.list_replies(thread_id)
            _json(self, {"ok": True, "thread_id": thread_id, "replies": replies})
            return

        if path.startswith("/api/portal/threads/"):
            thread_id = path.split("/")[-1]
            portal_store.increment_views(thread_id)
            thread = portal_store.get_thread(thread_id)
            if not thread:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            out = {"ok": True, "thread": thread}
            if thread.get("kind") in ("classified", "product"):
                out["listing"] = portal_store.get_listing(thread_id)
            _json(self, out)
            return

        _json(self, {"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        body = _read_json(self)
        user_id = body.get("user_id", "anonymous")

        if path == "/api/portal/threads":
            kind = body.get("kind")
            title = body.get("title")
            if not kind or not title:
                _json(self, {"ok": False, "error": "kind and title required"}, 400)
                return
            try:
                tid = portal_store.create_thread(
                    user_id=user_id,
                    kind=kind,
                    title=title,
                    body=body.get("body", ""),
                    tags=body.get("tags", []),
                    scope=body.get("scope", "public"),
                    guild_id=body.get("guild_id"),
                    product_id=body.get("product_id"),
                    nix_percent=body.get("nix_percent"),
                )
                # Create listing for classified / product kinds
                if kind in ("classified", "product"):
                    portal_store.create_listing(
                        thread_id=tid,
                        price_cents=body.get("price_cents"),
                        currency=body.get("currency", "USD"),
                        location=body.get("location", ""),
                        condition=body.get("condition", "new"),
                        product_id=body.get("product_id"),
                    )
                _json(self, {"ok": True, "thread_id": tid})
            except Exception as e:
                _json(self, {"ok": False, "error": str(e)}, 400)
            return

        if path.startswith("/api/portal/threads/") and path.endswith("/vote"):
            thread_id = path.split("/")[-2]
            direction = body.get("direction")
            if direction not in (1, -1):
                _json(self, {"ok": False, "error": "direction must be 1 or -1"}, 400)
                return
            _json(self, portal_store.vote_thread(thread_id, user_id, direction))
            return

        if path.startswith("/api/portal/threads/") and path.endswith("/replies"):
            thread_id = path.split("/")[-2]
            rid = portal_store.create_reply(thread_id, user_id, body.get("body", ""), body.get("parent_reply_id"))
            _json(self, {"ok": True, "reply_id": rid})
            return

        if path.startswith("/api/portal/threads/") and path.endswith("/watch"):
            thread_id = path.split("/")[-2]
            wid = portal_store.watch_thread(user_id, thread_id, body.get("notify_replies", True))
            _json(self, {"ok": True, "watch_id": wid})
            return

        _json(self, {"error": "not found"}, 404)

    def do_PATCH(self):
        parsed = urlparse(self.path)
        path = parsed.path
        body = _read_json(self)
        user_id = body.get("user_id", "anonymous")

        if path.startswith("/api/portal/threads/"):
            thread_id = path.split("/")[-1]
            _json(self, portal_store.update_thread(thread_id, user_id, **body))
            return

        _json(self, {"error": "not found"}, 404)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        user_id = _user_from_qs(qs)

        if path.startswith("/api/portal/threads/") and path.endswith("/watch"):
            thread_id = path.split("/")[-2]
            _json(self, portal_store.unwatch_thread(user_id, thread_id))
            return

        if path.startswith("/api/portal/threads/"):
            thread_id = path.split("/")[-1]
            _json(self, portal_store.delete_thread(thread_id, user_id))
            return

        _json(self, {"error": "not found"}, 404)


def serve(port: int = DEFAULT_PORT):
    portal_store.seed_demo()
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"[nixportal] serving on http://127.0.0.1:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[nixportal] shutting down")
        server.shutdown()


def main():
    ap = argparse.ArgumentParser(description="NixPortal server")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    serve(args.port)


if __name__ == "__main__":
    main()
