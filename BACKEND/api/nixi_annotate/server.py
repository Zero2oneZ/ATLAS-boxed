#!/data/Projects/ATLAS/.venv/bin/python3
"""nixi_annotate server — port 7840.

Wires the four services in the nixi_annotate stack:
  - athmaas.signature / attach / rehydrate  (annotation lock-in)
  - pdf_forms.extract_lines / spawn_intake   (PDF form-line extraction)
  - nixi_annotate.annotate_store            (SQLite at stores/nixi_annotate.sqlite)
  - bin/dcc                                 (5W claims)

Routes:
  GET  /health
  GET  /api/annotate/list?doc_id=
  POST /api/annotate/sign     {url, selector?, element?, image_b64?, model?}
  POST /api/annotate/attach   {doc_id, block_id, target_url, signature_id, who, what, why, where_loc?}
  POST /api/annotate/rehydrate {target_url, old_signature_id, fresh_elements?}
  POST /api/annotate/domain_add {domain, added_by?}
  POST /api/pdf_forms/extract  {pdf_path}
  POST /api/pdf_forms/spawn    {pdf_path, field_id?, doc_id?}

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

ATLAS = Path("/data/Projects/ATLAS")
sys.path.insert(0, str(ATLAS / "BACKEND/logic"))
from nixi_annotate import annotate_store as a  # noqa: E402
from athmaas import signature, attach, rehydrate  # noqa: E402
from pdf_forms import extract_lines as pdf_extract  # noqa: E402
from pdf_forms import spawn_intake as pdf_spawn  # noqa: E402

PORT = 7840


def _json(handler: BaseHTTPRequestHandler, status: int, payload: dict | list) -> None:
    body = json.dumps(payload, default=str).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type")
    handler.end_headers()
    handler.wfile.write(body)


def _read_body(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length") or 0)
    raw = handler.rfile.read(length) if length else b"{}"
    try:
        return json.loads(raw.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        # quiet; surface only via stderr at info level
        sys.stderr.write("nixi_annotate " + (fmt % args) + "\n")

    def do_OPTIONS(self) -> None:
        _json(self, 204, {})

    # ---------- health / list ----------

    def do_GET(self) -> None:
        if self.path == "/health" or self.path.startswith("/health?"):
            a.init_schema()
            _json(self, 200, {"ok": True, "port": PORT, **a.stats()})
            return
        if self.path.startswith("/api/annotate/list"):
            qs = parse_qs(self.path.split("?", 1)[-1])
            doc_id = qs.get("doc_id", [None])[0]
            rows = a.list_annotations(doc_id=doc_id)
            _json(self, 200, {"annotations": [dict(r) for r in rows]})
            return
        _json(self, 404, {"error": "not_found", "path": self.path})

    # ---------- post handlers ----------

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        try:
            if path == "/api/annotate/sign":
                body = _read_body(self)
                sig = signature.sign(
                    url=body.get("url", ""),
                    selector=body.get("selector"),
                    element=body.get("element"),
                    image_bytes=__import__("base64").b64decode(body["image_b64"]) if body.get("image_b64") else None,
                    model=body.get("model", signature.DEFAULT_MODEL),
                )
                sid = a.upsert_signature({
                    "url": sig["url"],
                    "selector": sig.get("selector"),
                    "ocr_text": sig.get("ocr_text", ""),
                    "bbox": sig.get("bbox", {}),
                    "visual_hash": sig["visual_hash"],
                    "src_hash": sig.get("src_hash", ""),
                })
                _json(self, 200, {"signature_id": sid, **sig})
                return

            if path == "/api/annotate/attach":
                body = _read_body(self)
                result = attach.attach_note(
                    doc_id=body["doc_id"],
                    block_id=body["block_id"],
                    target_url=body["target_url"],
                    signature_id=int(body["signature_id"]),
                    who=body.get("who", "anonymous"),
                    what=body.get("what", ""),
                    why=body.get("why", ""),
                    where_loc=body.get("where_loc"),
                    state=body.get("state", "IS__"),
                    confidence=float(body.get("confidence", 1.0)),
                )
                _json(self, 200, result)
                return

            if path == "/api/annotate/rehydrate":
                body = _read_body(self)
                result = rehydrate.rehydrate(
                    target_url=body["target_url"],
                    old_signature_id=int(body["old_signature_id"]),
                    fresh_elements=body.get("fresh_elements"),
                )
                _json(self, 200, result)
                return

            if path == "/api/annotate/domain_add":
                body = _read_body(self)
                domain = body["domain"]
                added_by = body.get("added_by", "user")
                # Emit DCC kind=domain_add_request claim
                import subprocess, os
                dcc = ATLAS / "bin" / "dcc"
                claim_body = {
                    "domain": domain,
                    "added_by": added_by,
                    "who": "nixi_annotate/api",
                    "what": f"domain_add_request for {domain}",
                    "why": "MEGA-PLAN nixi_annotate §B.4 domain_add",
                    "where_loc": "/api/annotate/domain_add",
                    "when_iso": a._now(),
                }
                r = subprocess.run(
                    [str(dcc), "claim", "domain_add_request", f"domain/{domain}",
                     json.dumps(claim_body)],
                    capture_output=True, text=True,
                    env={**os.environ, "DCC_AGENT": "nixi_annotate"},
                    timeout=30,
                )
                # Extract DCC claim id from output if present
                claim_id = ""
                if r.returncode == 0:
                    for line in r.stdout.splitlines():
                        if "id" in line and "|" in line:
                            claim_id = line.split("|")[0].strip()
                            break
                # Persist as pending
                a.add_allowed_domain(domain, added_by, claim_id, status="pending")
                _json(self, 200, {"domain": domain, "status": "pending",
                                   "dcc_claim_id": claim_id})
                return

            if path == "/api/pdf_forms/extract":
                body = _read_body(self)
                pdf_path = body["pdf_path"]
                result = pdf_extract.extract(pdf_path)
                _json(self, 200, result)
                return

            if path == "/api/pdf_forms/spawn":
                body = _read_body(self)
                result = pdf_spawn.spawn_intake(
                    pdf_path=body["pdf_path"],
                    field_id=body.get("field_id"),
                    doc_id=body.get("doc_id"),
                )
                _json(self, 200, result)
                return

            _json(self, 404, {"error": "not_found", "path": path})
        except KeyError as e:
            _json(self, 400, {"error": "missing_field", "field": str(e).strip("'")})
        except Exception as e:  # noqa: BLE001
            _json(self, 500, {"error": "internal", "detail": str(e)})


def main() -> int:
    a.init_schema()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"nixi_annotate listening on 127.0.0.1:{PORT}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())