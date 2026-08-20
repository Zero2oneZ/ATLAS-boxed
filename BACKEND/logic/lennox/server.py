#!/data/Projects/ATLAS/.venv/bin/python3
"""lennox/server.py — Lennox Insurance Group backend on :7813.

API surface:
  GET  /health
  GET  /api/lines?state=MA&category=major
  GET  /api/carriers?state=MA&line=pl
  GET  /api/facets
  POST /api/intakes              → create intake job
  GET  /api/intakes              → list
  GET  /api/intakes/{job_id}     → detail + steps + extracted fields
  POST /api/intakes/{job_id}/advance
  POST /api/intakes/{job_id}/approve
  POST /api/intakes/{job_id}/reject
  POST /api/intakes/{job_id}/extract → run form extraction on uploaded files
  GET  /api/intakes/{job_id}/dag → predicted DAG for client-side rendering
  GET  /api/hub/inbox?node=lennox
  POST /api/hub/notify
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
ATLAS = ROOT.parents[2]

sys.path.insert(0, str(ROOT))
import intake_store
import form_extract
import dag_predict
import onboard_store

DEFAULT_PORT = 7813
VERSION = "0.2.0"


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
        print(f"[lennox] {self.address_string()} - {fmt % args}")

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
            _json(self, {"ok": True, "version": VERSION, "port": DEFAULT_PORT, "service": "lennox_hub"})
            return

        if path == "/api/lines":
            state = qs.get("state", [None])[0]
            category = qs.get("category", [None])[0]
            rows = intake_store.list_lines(state=state, category=category)
            _json(self, {"ok": True, "count": len(rows), "lines": rows})
            return

        if path == "/api/carriers":
            state = qs.get("state", [None])[0]
            line = qs.get("line", [None])[0]
            rows = intake_store.list_carriers(state=state, line=line)
            _json(self, {"ok": True, "count": len(rows), "carriers": rows})
            return

        if path == "/api/facets":
            _json(self, {"ok": True, "facets": intake_store.list_facets()})
            return

        if path == "/api/intakes":
            status = qs.get("status", [None])[0]
            limit = int(qs.get("limit", ["50"])[0])
            rows = intake_store.list_intakes(status=status, limit=limit)
            _json(self, {"ok": True, "count": len(rows), "intakes": rows})
            return

        if path.startswith("/api/intakes/") and path.endswith("/dag"):
            job_id = path.split("/")[-2]
            result = dag_predict.predict_for_intake(job_id)
            _json(self, result)
            return

        if path.startswith("/api/intakes/"):
            job_id = path.split("/")[-1]
            intake = intake_store.get_intake(job_id)
            if intake is None:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            _json(self, {"ok": True, "intake": intake})
            return

        if path == "/api/hub/inbox":
            node = qs.get("node", ["lennox"])[0]
            inbox_path = ATLAS / ".cc" / "hub_inbox.json"
            try:
                inbox = json.load(open(inbox_path)) if inbox_path.is_file() else {"events": []}
            except Exception:
                inbox = {"events": []}
            # Filter to this node's chain
            filtered = [e for e in inbox.get("events", []) if node in e.get("chain", [])]
            _json(self, {"ok": True, "node": node, "events": filtered})
            return

        # ── Onboarding ────────────────────────────────────────────────────
        if path == "/api/onboard/status":
            sid = qs.get("id", [None])[0]
            if not sid:
                _json(self, {"ok": False, "error": "id required"}, 400)
                return
            sess = onboard_store.get_session(sid)
            if not sess:
                _json(self, {"ok": False, "error": "session not found"}, 404)
                return
            _json(self, {"ok": True, "session": sess})
            return

        _json(self, {"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        data = _parse_body(self)

        if path == "/api/intakes":
            result = intake_store.create_intake(data)
            _json(self, result)
            return

        if path.startswith("/api/intakes/") and path.endswith("/advance"):
            job_id = path.split("/")[-2]
            next_step = data.get("next_step")
            result = intake_store.advance_intake(job_id, next_step)
            _json(self, result)
            return

        if path.startswith("/api/intakes/") and path.endswith("/approve"):
            job_id = path.split("/")[-2]
            approved_by = data.get("approved_by", "system")
            result = intake_store.approve_intake(job_id, approved_by)
            _json(self, result)
            return

        if path.startswith("/api/intakes/") and path.endswith("/reject"):
            job_id = path.split("/")[-2]
            reason = data.get("reason", "declined")
            result = intake_store.reject_intake(job_id, reason)
            _json(self, result)
            return

        if path.startswith("/api/intakes/") and path.endswith("/extract"):
            job_id = path.split("/")[-2]
            file_paths = data.get("files", [])
            if not file_paths:
                _json(self, {"ok": False, "error": "no files provided"})
                return
            extracted_all = {}
            for fp in file_paths:
                fp_path = Path(fp)
                if not fp_path.is_absolute():
                    fp_path = ATLAS / "uploads" / fp
                res = form_extract.extract_document(str(fp_path))
                if res.get("ok"):
                    fields = form_extract.extract_insurance_fields(res.get("text", ""))
                    for k, v in fields.items():
                        if not k.startswith("_"):
                            intake_store.save_extracted_field(job_id, k, str(v), confidence=fields.get("_confidence", 0.5), source=res.get("method", "unknown"))
                    extracted_all[fp] = {"ok": True, "fields": fields, "method": res.get("method")}
                else:
                    extracted_all[fp] = {"ok": False, "error": res.get("error"), "method": res.get("method")}
            # Merge into intake
            intake_store.update_intake(job_id, {"step": "extract", "extracted": extracted_all})
            _json(self, {"ok": True, "job_id": job_id, "extracted": extracted_all})
            return

        if path == "/api/hub/notify":
            node = (data.get("node") or "").strip()
            kind = (data.get("kind") or "lead").strip()
            payload = data.get("payload") or {}
            inbox_path = ATLAS / ".cc" / "hub_inbox.json"
            try:
                inbox = json.load(open(inbox_path)) if inbox_path.is_file() else {"events": []}
            except Exception:
                inbox = {"events": []}
            event = {
                "origin": node,
                "kind": kind,
                "payload": payload,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "chain": ["lennox", node],
            }
            inbox["events"].insert(0, event)
            if len(inbox["events"]) > 50:
                inbox["events"] = inbox["events"][:50]
            os.makedirs(inbox_path.parent, exist_ok=True)
            json.dump(inbox, open(inbox_path, "w"), indent=1)
            _json(self, {"ok": True, "event": event})
            return

        # ── Onboarding ────────────────────────────────────────────────────
        if path == "/api/onboard/start":
            email = data.get("email", "").strip()
            if not email or "@" not in email:
                _json(self, {"ok": False, "error": "valid email required"}, 400)
                return
            r = onboard_store.create_session(email)
            _json(self, r)
            return

        if path == "/api/onboard/save":
            sid = data.get("session_id")
            if not sid:
                _json(self, {"ok": False, "error": "session_id required"}, 400)
                return
            step = data.get("step")
            form_data = data.get("data", {})
            updates = {"data": form_data}
            if step is not None:
                updates["step"] = step
            _json(self, onboard_store.update_session(sid, updates))
            return

        if path == "/api/onboard/upload":
            sid = data.get("session_id")
            file_name = data.get("file_name")
            file_path = data.get("file_path")
            file_type = data.get("file_type", "application/octet-stream")
            if not sid or not file_name or not file_path:
                _json(self, {"ok": False, "error": "session_id, file_name, file_path required"}, 400)
                return
            r = onboard_store.add_upload(sid, file_name, file_path, file_type)
            # Auto-extract if supported
            try:
                abs_path = Path(file_path)
                if not abs_path.is_absolute():
                    abs_path = ATLAS / "uploads" / file_path
                if abs_path.exists():
                    res = form_extract.extract_document(str(abs_path))
                    if res.get("ok"):
                        fields = form_extract.extract_insurance_fields(res.get("text", ""))
                        onboard_store.update_upload_extracted(r.get("upload_id", 0), fields)
                        # Also merge into session data
                        sess = onboard_store.get_session(sid)
                        if sess:
                            existing = sess.get("data", {})
                            existing.setdefault("extracted_fields", {})
                            existing["extracted_fields"].update(fields)
                            onboard_store.update_session(sid, {"data": existing})
                        r["extracted"] = fields
            except Exception as e:
                r["extract_warning"] = str(e)
            _json(self, r)
            return

        if path == "/api/onboard/submit":
            sid = data.get("session_id")
            if not sid:
                _json(self, {"ok": False, "error": "session_id required"}, 400)
                return
            result = onboard_store.submit_session(sid)
            _json(self, result)
            return

        _json(self, {"error": "not found"}, 404)

    def do_PATCH(self):
        parsed = urlparse(self.path)
        path = parsed.path
        data = _parse_body(self)

        if path.startswith("/api/intakes/"):
            job_id = path.split("/")[-1]
            result = intake_store.update_intake(job_id, data)
            _json(self, result)
            return

        _json(self, {"error": "not found"}, 404)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/intakes/"):
            job_id = path.split("/")[-1]
            intake = intake_store.get_intake(job_id)
            if intake is None:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            intake_store.update_intake(job_id, {"status": "deleted"})
            _json(self, {"ok": True, "deleted": job_id})
            return

        _json(self, {"error": "not found"}, 404)


def serve(port: int = DEFAULT_PORT):
    intake_store.init_schema()
    intake_store.seed_lines()
    intake_store.seed_carriers()
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"[lennox] serving on http://127.0.0.1:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[lennox] shutting down")
        server.shutdown()


def main():
    ap = argparse.ArgumentParser(description="Lennox Insurance Group backend")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    serve(args.port)


if __name__ == "__main__":
    main()
