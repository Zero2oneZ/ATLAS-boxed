#!/data/Projects/ATLAS/.venv/bin/python3
"""camera_primitive/server.py — HTTP API for the reusable camera primitive.

Port :7823

Routes:
  POST /api/camera/start          start a capture session
  POST /api/camera/{id}/frame     ingest a base64 frame
  POST /api/camera/{id}/stop      stop session
  GET  /api/camera/{id}           session status
  GET  /api/camera/{id}/manifest  semantic layer manifest
  GET  /api/camera/{id}/frame/{seq}  fetch raw frame blob (if stored)
  GET  /api/camera/list           list sessions
  GET  /health

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
ATLAS = ROOT.parents[2]

sys.path.insert(0, str(ROOT))
import primitive

DEFAULT_PORT = 7823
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


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[camera_primitive] {self.address_string()} - {fmt % args}")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path in ("/", "/health"):
            _json(self, {"ok": True, "version": VERSION, "port": DEFAULT_PORT, "service": "camera_primitive"})
            return

        if path == "/api/camera/client.js":
            client_path = ROOT / "client.js"
            if client_path.exists():
                body = client_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)
                return
            _json(self, {"ok": False, "error": "client.js not found"}, 404)
            return

        if path == "/api/camera/list":
            kind = qs.get("kind", [None])[0]
            consumer = qs.get("consumer", [None])[0]
            active_only = qs.get("active", ["false"])[0].lower() == "true"
            rows = primitive.list_sessions(kind=kind, consumer=consumer, active_only=active_only)
            _json(self, {"ok": True, "sessions": rows})
            return

        if path.startswith("/api/camera/") and path.endswith("/manifest"):
            sid = path.split("/")[-2]
            manifest = primitive.build_manifest(sid)
            _json(self, manifest)
            return

        if path.startswith("/api/camera/") and "/frame/" in path:
            parts = path.split("/")
            if len(parts) == 6 and parts[-2] == "frame":
                sid = parts[-3]
                seq = parts[-1]
                sess = primitive.get_session(sid)
                if not sess:
                    _json(self, {"ok": False, "error": "session not found"}, 404)
                    return
                try:
                    seq_i = int(seq)
                    frame = sess.frames[seq_i]
                except Exception:
                    _json(self, {"ok": False, "error": "frame not found"}, 404)
                    return
                cid = frame.get("cid")
                blob = primitive.get_blob(cid) if cid else None
                if not blob:
                    _json(self, {"ok": False, "error": "blob not found"}, 404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(blob)))
                self.end_headers()
                self.wfile.write(blob)
                return

        if path.startswith("/api/camera/") and len(path.split("/")) == 4:
            sid = path.split("/")[-1]
            sess = primitive.get_session(sid)
            if not sess:
                _json(self, {"ok": False, "error": "session not found"}, 404)
                return
            _json(
                self,
                {
                    "ok": True,
                    "session_id": sess.session_id,
                    "kind": sess.kind,
                    "owner": sess.owner,
                    "consumer": sess.consumer,
                    "active": sess.active,
                    "frame_count": len(sess.frames),
                    "created_at": sess.created_at,
                    "meta": sess.meta,
                },
            )
            return

        _json(self, {"ok": False, "error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        body = _read_json(self)

        if path == "/api/camera/start":
            kind = body.get("kind", "photo")
            owner = body.get("owner", "anonymous")
            consumer = body.get("consumer", "atlas/primitive/camera")
            meta = body.get("meta", {})
            sess = primitive.start_capture(kind=kind, owner=owner, consumer=consumer, meta=meta)
            _json(
                self,
                {
                    "ok": True,
                    "session_id": sess.session_id,
                    "kind": sess.kind,
                    "consumer": sess.consumer,
                },
                201,
            )
            return

        if path.startswith("/api/camera/") and path.endswith("/frame"):
            sid = path.split("/")[-2]
            result = primitive.ingest_frame(sid, body)
            _json(self, result)
            return

        if path.startswith("/api/camera/") and path.endswith("/stop"):
            sid = path.split("/")[-2]
            sess = primitive.stop_capture(sid)
            if not sess:
                _json(self, {"ok": False, "error": "session not found"}, 404)
                return
            _json(self, {"ok": True, "session_id": sid, "frame_count": len(sess.frames)})
            return

        _json(self, {"ok": False, "error": "not found"}, 404)


def run(port: int = DEFAULT_PORT) -> None:
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"[camera_primitive] listening on :{port}")
    srv.serve_forever()


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    run(args.port)
