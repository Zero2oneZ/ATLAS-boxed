#!/data/Projects/ATLAS/.venv/bin/python3
"""nixstring_webmail/server.py — Webmail backend on :7820.

API surface:
  GET  /health
  POST /api/mailbox                 → create mailbox
  GET  /api/mailbox/{email}           → get mailbox + folders
  GET  /api/mailbox/{email}/folders   → list folders
  GET  /api/folder/{folder_id}/messages → list messages
  GET  /api/message/{message_id}      → read message + attachments
  POST /api/message/{message_id}/flag → mark read/starred/spam
  POST /api/message/{message_id}/move → move to folder
  DELETE /api/message/{message_id}  → delete
  GET  /api/search?q=...              → search messages
  POST /api/send                      → send message (via Postmark if configured)
  POST /api/receive                   → simulate SMTP inbound (for testing)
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

sys.path.insert(0, str(ROOT))
import mail_store

DEFAULT_PORT = 7820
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
        print(f"[webmail] {self.address_string()} - {fmt % args}")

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

        if path == "/health":
            _json(self, {"ok": True, "version": VERSION, "port": DEFAULT_PORT, "service": "nixstring_webmail"})
            return

        if path.startswith("/api/mailbox/"):
            parts = path.split("/")
            email = parts[-1]
            if "@" not in email:
                _json(self, {"ok": False, "error": "invalid email"}, 400)
                return
            mb = mail_store.get_mailbox(email)
            if not mb:
                _json(self, {"ok": False, "error": "mailbox not found"}, 404)
                return
            folders = mail_store.list_folders(mb["mailbox_id"])
            _json(self, {"ok": True, "mailbox": mb, "folders": folders})
            return

        if path.startswith("/api/folder/") and path.endswith("/messages"):
            folder_id = int(path.split("/")[-2])
            limit = int(qs.get("limit", ["50"])[0])
            offset = int(qs.get("offset", ["0"])[0])
            msgs = mail_store.list_messages(folder_id, limit=limit, offset=offset)
            _json(self, {"ok": True, "messages": msgs})
            return

        if path.startswith("/api/message/"):
            msg_id = int(path.split("/")[-1])
            msg = mail_store.get_message(msg_id)
            if not msg:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            _json(self, {"ok": True, "message": msg})
            return

        if path == "/api/search":
            q = qs.get("q", [""])[0]
            mailbox_id = int(qs.get("mailbox_id", ["1"])[0])
            results = mail_store.search_messages(mailbox_id, q)
            _json(self, {"ok": True, "query": q, "count": len(results), "messages": results})
            return

        _json(self, {"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        data = _parse_body(self)

        if path == "/api/mailbox":
            email = data.get("email")
            name = data.get("name")
            if not email or not name:
                _json(self, {"ok": False, "error": "email and name required"}, 400)
                return
            r = mail_store.create_mailbox(email, name, data.get("display_name"))
            _json(self, r)
            return

        if path.startswith("/api/message/") and path.endswith("/flag"):
            msg_id = int(path.split("/")[-2])
            flags = {k: v for k, v in data.items() if k in ("is_read", "is_starred", "is_spam")}
            _json(self, mail_store.flag_message(msg_id, **flags))
            return

        if path.startswith("/api/message/") and path.endswith("/move"):
            msg_id = int(path.split("/")[-2])
            folder_id = data.get("folder_id")
            if folder_id is None:
                _json(self, {"ok": False, "error": "folder_id required"}, 400)
                return
            _json(self, mail_store.move_message(msg_id, folder_id))
            return

        if path == "/api/send":
            self._handle_send(data)
            return

        if path == "/api/receive":
            # Simulate inbound email (for testing / SMTP bridge)
            folder = mail_store.get_folder(data.get("mailbox_id", 1), "INBOX")
            if not folder:
                _json(self, {"ok": False, "error": "INBOX not found"}, 404)
                return
            msg = mail_store.create_message(
                folder_id=folder["folder_id"],
                mailbox_id=data.get("mailbox_id", 1),
                subject=data.get("subject", "(no subject)"),
                from_name=data.get("from_name", "Unknown"),
                from_email=data.get("from_email", "unknown@example.com"),
                to_list=data.get("to", []),
                cc_list=data.get("cc"),
                bcc_list=data.get("bcc"),
                body_text=data.get("body_text", ""),
                body_html=data.get("body_html"),
            )
            _json(self, {"ok": True, "received": msg})
            return

        _json(self, {"error": "not found"}, 404)

    def _handle_send(self, data):
        """Send outbound email. Try Postmark if configured, else stub."""
        # Resolve Sent folder
        mailbox_id = data.get("mailbox_id", 1)
        sent_folder = mail_store.get_folder(mailbox_id, "Sent")
        if not sent_folder:
            _json(self, {"ok": False, "error": "Sent folder not found"}, 500)
            return

        # Save to Sent
        msg = mail_store.create_message(
            folder_id=sent_folder["folder_id"],
            mailbox_id=mailbox_id,
            subject=data.get("subject", "(no subject)"),
            from_name=data.get("from_name", "nixstring"),
            from_email=data.get("from_email", "noreply@nixstring.com"),
            to_list=data.get("to", []),
            cc_list=data.get("cc"),
            bcc_list=data.get("bcc"),
            body_text=data.get("body_text", ""),
            body_html=data.get("body_html"),
        )

        # Try Postmark
        postmark_token = os.environ.get("POSTMARK_SERVER_TOKEN")
        if not postmark_token:
            # Try ATLAS .env
            try:
                env_file = ATLAS / ".env"
                if env_file.exists():
                    with open(env_file) as f:
                        for line in f:
                            if line.strip().startswith("POSTMARK_SERVER_TOKEN="):
                                postmark_token = line.split("=", 1)[1].strip().strip('"').strip("'")
                                break
            except Exception:
                pass

        if postmark_token:
            try:
                payload = {
                    "From": data.get("from_email", "noreply@nixstring.com"),
                    "To": ", ".join(t["email"] for t in data.get("to", [])),
                    "Subject": data.get("subject", ""),
                    "TextBody": data.get("body_text", ""),
                    "HtmlBody": data.get("body_html", ""),
                }
                req = urllib.request.Request(
                    "https://api.postmarkapp.com/email",
                    data=json.dumps(payload).encode(),
                    headers={
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                        "X-Postmark-Server-Token": postmark_token,
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=30) as resp:
                    postmark_resp = json.loads(resp.read().decode())
                _json(self, {"ok": True, "sent_via": "postmark", "postmark": postmark_resp, "local_message_id": msg.get("message_id")})
                return
            except Exception as e:
                _json(self, {"ok": True, "sent_via": "local_only", "warning": f"Postmark failed: {e}", "local_message_id": msg.get("message_id")})
                return
        else:
            _json(self, {"ok": True, "sent_via": "local_only", "note": "Postmark not configured. Email saved to Sent folder only.", "local_message_id": msg.get("message_id")})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/message/"):
            msg_id = int(path.split("/")[-1])
            _json(self, mail_store.delete_message(msg_id))
            return

        _json(self, {"error": "not found"}, 404)


def serve(port: int = DEFAULT_PORT):
    mail_store.init_schema()
    mail_store.seed_demo()
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"[webmail] serving on http://127.0.0.1:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[webmail] shutting down")
        server.shutdown()


def main():
    ap = argparse.ArgumentParser(description="nixstring.com webmail server")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    serve(args.port)


if __name__ == "__main__":
    main()
