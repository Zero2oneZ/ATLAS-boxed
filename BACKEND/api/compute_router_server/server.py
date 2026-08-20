"""compute_router_server — HTTP API on :7836.

Endpoints:
  POST /api/workers/heartbeat       — register / heartbeat
  GET  /api/workers                 — list active workers
  POST /api/jobs/dispatch           — route a job to best worker
  POST /api/jobs/{id}/complete    — report completion
  POST /api/jobs/{id}/fail        — report failure
  POST /api/sweep                   — mark stale workers offline
  POST /api/bundles/push            — CID bundle push (multipart or json)
  POST /api/bundles/pull            — CID bundle pull + verify
"""
from __future__ import annotations

import json, os, sys, urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Optional

# ensure imports resolve
sys.path.insert(0, "/data/Projects/ATLAS/BACKEND/logic")
from compute_router.router import Router
from compute_router.bundle_store import BundleStore

PORT = int(os.environ.get("COMPUTE_ROUTER_PORT", "7836"))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args): pass

    def _send_json(self, data: dict, status: int = 200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> Optional[dict]:
        length = int(self.headers.get("Content-Length", "0"))
        if not length:
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8", "replace"))
        except Exception:
            return None

    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        body = self._read_json() or {}

        router = Router()

        if path == "/api/workers/heartbeat":
            node_id = body.get("node_id")
            if not node_id:
                self._send_json({"error": "missing node_id"}, 400)
                return
            router.reg.heartbeat(
                node_id=node_id,
                caps=body.get("caps", {}),
                genesis_hash=body.get("genesis_hash"),
                device_hash=body.get("device_hash"),
            )
            self._send_json({"ok": True, "node_id": node_id})
            return

        if path == "/api/jobs/dispatch":
            job = body.get("job", {})
            winner = router.route(job)
            if winner is None:
                self._send_json({"error": "no workers available"}, 503)
                return
            self._send_json({"ok": True, "node_id": winner, "job_id": job.get("job_id")})
            return

        if path.startswith("/api/jobs/") and path.endswith("/complete"):
            job_id = path.split("/")[3]
            node_id = body.get("node_id")
            router.complete(node_id, job_id, ok=True)
            self._send_json({"ok": True})
            return

        if path.startswith("/api/jobs/") and path.endswith("/fail"):
            job_id = path.split("/")[3]
            node_id = body.get("node_id")
            router.complete(node_id, job_id, ok=False)
            self._send_json({"ok": True})
            return

        if path == "/api/sweep":
            affected = router.sweep()
            self._send_json({"ok": True, "offline_nodes": affected})
            return

        if path == "/api/bundles/push":
            store = BundleStore()
            source = body.get("source_dir")
            if not source:
                self._send_json({"error": "missing source_dir"}, 400)
                return
            try:
                result = store.push(source, label=body.get("label", ""))
                self._send_json(result)
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
            return

        if path == "/api/bundles/pull":
            store = BundleStore()
            cid = body.get("cid")
            out = body.get("out_dir")
            if not cid or not out:
                self._send_json({"error": "missing cid or out_dir"}, 400)
                return
            try:
                result = store.pull(cid, out)
                self._send_json(result)
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
            return

        self._send_json({"error": "not found"}, 404)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path

        if path == "/api/workers":
            router = Router()
            workers = router.reg.list_active()
            self._send_json({"ok": True, "workers": workers})
            return

        if path == "/health":
            self._send_json({"ok": True, "port": PORT})
            return

        self._send_json({"error": "not found"}, 404)


if __name__ == "__main__":
    srv = HTTPServer(("127.0.0.1", PORT), Handler)
    print(f"[compute_router] serving http://127.0.0.1:{PORT}/")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[compute_router] shutdown")
