#!/data/Projects/ATLAS/.venv/bin/python3
"""nixstring_runtime/server.py — profile-driven chain composition API.

Port :7824

Routes:
  POST /api/runtime/compose       compose profiles → manifest
  GET  /api/runtime/composition/{id}
  GET  /api/runtime/list          list compositions
  POST /api/runtime/profile       save a profile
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
import runtime
import profiles

DEFAULT_PORT = 7824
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
        print(f"[nixstring_runtime] {self.address_string()} - {fmt % args}")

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
            _json(self, {"ok": True, "version": VERSION, "port": DEFAULT_PORT, "service": "nixstring_runtime"})
            return

        if path == "/api/runtime/profiles":
            tenant = qs.get("tenant", [None])[0]
            rows = profiles.list_prefabs(tenant=tenant)
            _json(self, {"ok": True, "prefabs": rows})
            return

        if path == "/api/runtime/client_profile.js":
            client_path = ROOT / "client_profile.js"
            if client_path.exists():
                body = client_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)
                return
            _json(self, {"ok": False, "error": "client_profile.js not found"}, 404)
            return

        if path == "/api/runtime/pick":
            hostname = qs.get("hostname", ["nixstring.com"])[0]
            path_hint = qs.get("path", ["/"])[0]
            stored = qs.get("stored_prefab", [None])[0]
            prefab = profiles.pick_prefab(hostname, path=path_hint, stored_prefab=stored)
            _json(self, {"ok": bool(prefab), "prefab": prefab, "hostname": hostname, "path": path_hint})
            return

        if path == "/api/runtime/list":
            domain = qs.get("domain", [None])[0]
            limit = int(qs.get("limit", ["50"])[0])
            rows = runtime.list_compositions(domain=domain, limit=limit)
            _json(self, {"ok": True, "compositions": rows})
            return

        if path.startswith("/api/runtime/composition/") and len(path.split("/")) == 5:
            cid = path.split("/")[-1]
            comp = runtime.get_composition(cid)
            if not comp:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            _json(self, {"ok": True, "composition_id": comp.composition_id, "manifest": comp.manifest})
            return

        _json(self, {"ok": False, "error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        body = _read_json(self)

        if path == "/api/runtime/compose":
            profile_list = body.get("profiles", [])
            owner = body.get("owner", "anonymous")
            prefab_id = body.get("prefab_id")
            chosen_prefab = None
            if prefab_id:
                chosen_prefab = profiles.get_prefab(prefab_id)
                if chosen_prefab:
                    profile_list = chosen_prefab["profiles"][:]
                    if chosen_prefab.get("chain"):
                        profile_list.append({"profile_id": f"chain-{prefab_id}", "kind": "chain", "data": chosen_prefab["chain"]})
            comp = runtime.compose(profile_list, owner=owner)
            if prefab_id and comp.manifest.get("app_shell"):
                comp.manifest["prefab_id"] = prefab_id
                comp.manifest["role"] = chosen_prefab.get("role") if chosen_prefab else None
            _json(self, {"ok": True, "composition_id": comp.composition_id, "manifest": comp.manifest}, 201)
            return

        if path == "/api/runtime/profile":
            pid = body.get("profile_id") or body.get("id")
            kind = body.get("kind", "capability")
            scope = body.get("scope", "nixstring.com/runtime")
            data = body.get("data", body)
            prof = runtime.Profile(
                profile_id=pid or f"prof-{runtime._sha256(json.dumps(data, sort_keys=True).encode())[:16]}",
                kind=kind,
                scope=scope,
                data=data,
                source="api",
            )
            runtime.save_profile(prof)
            _json(self, {"ok": True, "profile_id": prof.profile_id, "kind": prof.kind}, 201)
            return

        _json(self, {"ok": False, "error": "not found"}, 404)


def run(port: int = DEFAULT_PORT) -> None:
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"[nixstring_runtime] listening on :{port}")
    srv.serve_forever()


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    run(args.port)
