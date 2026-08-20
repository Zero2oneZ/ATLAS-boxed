"""
BitwiseX API Server — :7832

Endpoints:
  GET  /api/wallet/{user_id}      wallet + pro status
  POST /api/wallet/{user_id}/mint  admin mint
  POST /api/wallet/{user_id}/burn burn for boost
  GET  /api/wallet/{user_id}/txns transaction history
  POST /api/wallet/{user_id}/pro  toggle pro tier
"""
import json
import os
import sys
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

ATLAS = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "bitwisex"))
import store

PORT = int(os.environ.get("BITWISEX_PORT", 7832))


def _json(obj):
    return json.dumps(obj).encode()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body=None, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        if body is not None:
            self.wfile.write(body if isinstance(body, bytes) else _json(body))

    def do_OPTIONS(self):
        self._send(204)

    def _body(self):
        length = int(self.headers.get("Content-Length", 0))
        if length:
            try:
                return json.loads(self.rfile.read(length))
            except Exception:
                return {}
        return {}

    def do_GET(self):
        p = self.path
        if p == "/health":
            self._send(200, {"ok": True})
            return

        if p.startswith("/api/wallet/") and p.endswith("/txns"):
            uid = p.split("/")[3]
            self._send(200, store.list_txns(uid))
            return

        if p.startswith("/api/wallet/") and "/" not in p[14:]:
            uid = p.split("/")[3]
            w = store.get_wallet(uid)
            if w:
                self._send(200, w)
            else:
                self._send(404, {"error": "not found"})
            return

        self._send(404, {"error": "unknown route"})

    def do_POST(self):
        p = self.path
        body = self._body()

        if p.startswith("/api/wallet/") and p.endswith("/mint"):
            uid = p.split("/")[3]
            amt = float(body.get("amount", 0))
            if amt <= 0:
                self._send(400, {"error": "amount must be > 0"})
                return
            tid = store.mint(uid, amt, metadata=body.get("metadata"))
            self._send(201, {"txn_id": tid, "balance": store.get_wallet(uid)["balance"]})
            return

        if p.startswith("/api/wallet/") and p.endswith("/burn"):
            uid = p.split("/")[3]
            amt = float(body.get("amount", 0))
            if amt <= 0:
                self._send(400, {"error": "amount must be > 0"})
                return
            tid = store.burn(uid, amt, metadata=body.get("metadata"))
            if not tid:
                self._send(400, {"error": "insufficient balance"})
                return
            self._send(201, {"txn_id": tid, "balance": store.get_wallet(uid)["balance"]})
            return

        if p.startswith("/api/wallet/") and p.endswith("/pro"):
            uid = p.split("/")[3]
            pro = body.get("pro", True)
            store.set_pro(uid, 1 if pro else 0)
            self._send(200, {"ok": True, "pro": bool(pro)})
            return

        self._send(404, {"error": "unknown route"})


if __name__ == "__main__":
    srv = HTTPServer(("127.0.0.1", PORT), Handler)  # 2026-08-19: was 0.0.0.0 — LAN-exposed with zero auth
    print(f"bitwisex_server listening on :{PORT}")
    srv.serve_forever()
