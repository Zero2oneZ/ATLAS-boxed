#!/data/Projects/ATLAS/.venv/bin/python3
"""znix server — zNix chain + card API.

Routes:
  GET  /api/znix/chains              — list saved chains
  POST /api/znix/chains              — save a new chain
  GET  /api/znix/chain/<id>          — get chain with cards
  POST /api/znix/chain/<id>/cards    — add a card to a chain
  DELETE /api/znix/chain/<id>        — delete a chain
  DELETE /api/znix/chain/<id>/cards/<cid> — delete a card

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json, sys, os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ATLAS = Path("/data/Projects/ATLAS")
sys.path.insert(0, str(ATLAS / "BACKEND/logic"))
from znix import store  # noqa: E402

PORT = int(os.environ.get("ZNIX_PORT", "7845"))


def _json(handler, status, payload):
    body = json.dumps(payload, default=str).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type")
    handler.end_headers()
    handler.wfile.write(body)


def _read_body(handler):
    length = int(handler.headers.get("Content-Length") or 0)
    raw = handler.rfile.read(length) if length else b"{}"
    try: return json.loads(raw.decode("utf-8") or "{}")
    except json.JSONDecodeError: return {}


class Handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        p = urlparse(self.path).path
        qs = parse_qs(urlparse(self.path).query)
        if p == "/api/znix/chains":
            chains = store.list_chains(limit=int(qs.get("limit", ["50"])[0]))
            _json(self, 200, {"ok": True, "chains": chains})
        elif p.startswith("/api/znix/chain/") and p.count("/") == 4:
            cid = p.split("/")[4]
            chain = store.get_chain(cid)
            if not chain:
                _json(self, 404, {"ok": False, "error": "chain not found"})
                return
            cards = store.list_cards(cid)
            _json(self, 200, {"ok": True, "chain": chain, "cards": cards})
        else:
            _json(self, 404, {"ok": False, "error": "not found"})

    def do_POST(self):
        p = urlparse(self.path).path
        body = _read_body(self)
        if p == "/api/znix/chains":
            cid = store.save_chain(
                label=body.get("label", "Untitled Chain"),
                card_ids=body.get("card_ids", []),
                created_by=body.get("created_by", "anonymous"),
                chain_id=body.get("chain_id"))
            _json(self, 200, {"ok": True, "chain_id": cid})
        elif p.startswith("/api/znix/chain/") and p.endswith("/cards") and p.count("/") == 5:
            cid = p.split("/")[4]
            card_id = store.save_card(
                chain_id=cid,
                card_type=body.get("card_type", "generic"),
                title=body.get("title", ""),
                body=body.get("body", ""),
                image_url=body.get("image_url", ""),
                src_url=body.get("src_url", ""),
                meta=body.get("meta"),
                sort_order=body.get("sort_order", 0),
                card_id=body.get("card_id"))
            _json(self, 200, {"ok": True, "card_id": card_id})
        else:
            _json(self, 404, {"ok": False, "error": "not found"})

    def do_DELETE(self):
        p = urlparse(self.path).path
        if p.startswith("/api/znix/chain/") and p.count("/") == 4:
            cid = p.split("/")[4]
            store.delete_chain(cid)
            _json(self, 200, {"ok": True})
        elif p.startswith("/api/znix/chain/") and "/cards/" in p and p.count("/") == 6:
            parts = p.split("/")
            cid, card_id = parts[4], parts[6]
            store.delete_card(card_id)
            _json(self, 200, {"ok": True})
        else:
            _json(self, 404, {"ok": False, "error": "not found"})

    def log_message(self, format, *args):
        pass  # silent


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"znix server on :{PORT}")
    try: srv.serve_forever()
    except KeyboardInterrupt: pass
