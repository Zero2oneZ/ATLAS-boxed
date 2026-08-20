#!/data/Projects/ATLAS/.venv/bin/python3
"""nixstring_mail_server/server.py — Canonical nixstring.com mail API.

Port :7829

Public surface:
  GET  /health
  GET  /api/mail/mailboxes?user_id=...
  POST /api/mail/mailbox                 → create mailbox
  GET  /api/mail/folders?mailbox_id=...
  GET  /api/mail/messages?folder_id=...&limit=...&offset=...
  GET  /api/mail/message/{message_id}
  POST /api/mail/send
  POST /api/mail/receive
  POST /api/mail/message/{message_id}/flag
  POST /api/mail/message/{message_id}/move
  DELETE /api/mail/message/{message_id}
  GET  /api/mail/search?mailbox_id=...&q=...

MCP surface (JSON-RPC 2.0 proxy):
  POST /mcp
    tools: mail_list, mail_read, mail_send

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
ATLAS = ROOT.parents[2]

sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "nixstring_mail"))
import mail_store

DEFAULT_PORT = 7829
VERSION = "0.1.0"


def _json(handler, data: dict, status: int = 200):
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


def _user_from_qs(qs: dict) -> str:
    return qs.get("user_id", ["anonymous"])[0]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[mail] {self.address_string()} - {fmt % args}")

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
            _json(self, {"ok": True, "version": VERSION, "port": DEFAULT_PORT, "service": "nixstring_mail"})
            return

        if path == "/api/mail/mailboxes":
            mbs = mail_store.list_mailboxes_for_user(user_id)
            _json(self, {"ok": True, "user_id": user_id, "mailboxes": mbs})
            return

        if path == "/api/mail/folders":
            mailbox_id = int(qs.get("mailbox_id", ["0"])[0])
            if not mailbox_id:
                _json(self, {"ok": False, "error": "mailbox_id required"}, 400)
                return
            folders = mail_store.list_folders(mailbox_id)
            _json(self, {"ok": True, "folders": folders})
            return

        if path == "/api/mail/messages":
            folder_id = int(qs.get("folder_id", ["0"])[0])
            if not folder_id:
                _json(self, {"ok": False, "error": "folder_id required"}, 400)
                return
            limit = int(qs.get("limit", ["50"])[0])
            offset = int(qs.get("offset", ["0"])[0])
            msgs = mail_store.list_messages(folder_id, limit=limit, offset=offset)
            _json(self, {"ok": True, "messages": msgs})
            return

        if path.startswith("/api/mail/message/"):
            msg_id = int(path.split("/")[-1])
            msg = mail_store.get_message(msg_id)
            if not msg:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            _json(self, {"ok": True, "message": msg})
            return

        if path == "/api/mail/search":
            mailbox_id = int(qs.get("mailbox_id", ["0"])[0])
            q = qs.get("q", [""])[0]
            if not mailbox_id or not q:
                _json(self, {"ok": False, "error": "mailbox_id and q required"}, 400)
                return
            results = mail_store.search_messages(mailbox_id, q)
            _json(self, {"ok": True, "query": q, "count": len(results), "messages": results})
            return

        _json(self, {"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        body = _read_json(self)
        user_id = body.get("user_id", "anonymous")

        if path == "/api/mail/mailbox":
            email = body.get("email")
            name = body.get("name")
            if not email or not name:
                _json(self, {"ok": False, "error": "email and name required"}, 400)
                return
            result = mail_store.create_mailbox(email, name, display_name=body.get("display_name"))
            _json(self, {"ok": True, "mailbox_id": result["mailbox_id"], "email": email})
            return

        if path == "/api/mail/send":
            to = body.get("to", [])
            if isinstance(to, str):
                to = [to]
            if not to:
                _json(self, {"ok": False, "error": "to required"}, 400)
                return
            result = mail_store.mcp_send(
                user_id=user_id,
                to=to,
                subject=body.get("subject", ""),
                body_text=body.get("body_text", body.get("body", "")),
                body_html=body.get("body_html"),
                from_email=body.get("from_email"),
            )
            _json(self, result)
            return

        if path == "/api/mail/receive":
            mailbox_id = int(body.get("mailbox_id", 0))
            if not mailbox_id:
                # resolve from user
                mbs = mail_store.list_mailboxes_for_user(user_id)
                if not mbs:
                    _json(self, {"ok": False, "error": "no mailbox for user"}, 404)
                    return
                mailbox_id = mbs[0]["mailbox_id"]
            result = mail_store.receive_inbound(
                mailbox_id=mailbox_id,
                subject=body.get("subject", "(no subject)"),
                from_name=body.get("from_name", "Unknown"),
                from_email=body.get("from_email", "unknown@example.com"),
                to_list=body.get("to", []),
                cc_list=body.get("cc"),
                bcc_list=body.get("bcc"),
                body_text=body.get("body_text", ""),
                body_html=body.get("body_html"),
            )
            _json(self, result)
            return

        if path.startswith("/api/mail/message/") and path.endswith("/flag"):
            msg_id = int(path.split("/")[-2])
            flags = {k: v for k, v in body.items() if k in ("is_read", "is_starred", "is_spam")}
            _json(self, mail_store.flag_message(msg_id, **flags))
            return

        if path.startswith("/api/mail/message/") and path.endswith("/move"):
            msg_id = int(path.split("/")[-2])
            folder_id = body.get("folder_id")
            if folder_id is None:
                _json(self, {"ok": False, "error": "folder_id required"}, 400)
                return
            _json(self, mail_store.move_message(msg_id, folder_id))
            return

        # ── MCP proxy ──────────────────────────────────────────────────────
        if path == "/mcp":
            self._handle_mcp(body)
            return

        _json(self, {"error": "not found"}, 404)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/mail/message/"):
            msg_id = int(path.split("/")[-1])
            _json(self, mail_store.delete_message(msg_id))
            return
        _json(self, {"error": "not found"}, 404)

    def _handle_mcp(self, body: dict):
        """Minimal JSON-RPC 2.0 tool dispatcher for mail."""
        method = body.get("method")
        params = body.get("params", {})
        req_id = body.get("id")

        def resp(result, error=None):
            out = {"jsonrpc": "2.0", "id": req_id}
            if error:
                out["error"] = error
            else:
                out["result"] = result
            _json(self, out)

        if method == "tools/list":
            resp({
                "tools": [
                    {
                        "name": "mail_list",
                        "description": "List a user's mailboxes/folders/messages",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "user_id": {"type": "string"},
                                "mailbox_id": {"type": "integer"},
                                "folder_path": {"type": "string"},
                                "limit": {"type": "integer"},
                            },
                            "required": ["user_id"],
                        },
                    },
                    {
                        "name": "mail_read",
                        "description": "Read one mail message by id",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "user_id": {"type": "string"},
                                "message_id": {"type": "integer"},
                            },
                            "required": ["user_id", "message_id"],
                        },
                    },
                    {
                        "name": "mail_send",
                        "description": "Send an email from the user's @nixstring.com address",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "user_id": {"type": "string"},
                                "to": {"type": "array", "items": {"type": "string"}},
                                "subject": {"type": "string"},
                                "body_text": {"type": "string"},
                                "body_html": {"type": "string"},
                            },
                            "required": ["user_id", "to", "subject", "body_text"],
                        },
                    },
                ]
            })
            return

        if method == "tools/call":
            tool = params.get("name")
            args = params.get("arguments", {})
            user_id = args.get("user_id", "anonymous")
            if tool == "mail_list":
                r = mail_store.mcp_list(
                    user_id=user_id,
                    mailbox_id=args.get("mailbox_id"),
                    folder_path=args.get("folder_path"),
                    limit=args.get("limit", 20),
                )
                resp(r)
                return
            if tool == "mail_read":
                r = mail_store.mcp_read(user_id, int(args.get("message_id", 0)))
                resp(r)
                return
            if tool == "mail_send":
                to = args.get("to", [])
                if isinstance(to, str):
                    to = [to]
                r = mail_store.mcp_send(
                    user_id=user_id,
                    to=to,
                    subject=args.get("subject", ""),
                    body_text=args.get("body_text", args.get("body", "")),
                    body_html=args.get("body_html"),
                )
                resp(r)
                return
            resp(None, {"code": -32601, "message": f"unknown tool: {tool}"})
            return

        resp(None, {"code": -32601, "message": f"unknown method: {method}"})


def serve(port: int = DEFAULT_PORT):
    mail_store.init_schema()
    mail_store.seed_demo()
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"[nixstring_mail] serving on http://127.0.0.1:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[nixstring_mail] shutting down")
        server.shutdown()


def main():
    ap = argparse.ArgumentParser(description="nixstring.com mail server")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    serve(args.port)


if __name__ == "__main__":
    main()
