"""gui_behavior_server · :7826

Serves the behavior-board dashboard and the template API.

  GET  /                          → dashboard HTML
  GET  /health
  GET  /api/templates             → list
  GET  /api/templates/<id>        → template + blocks + containment tree
  POST /api/templates             → create/update (blocks replaced whole)
  DELETE /api/templates/<id>      → archive
  GET  /api/templates/<id>/spec   → markdown handoff spec
  GET  /api/templates/<id>/contract → nested JSON contract (codegen input)
  GET  /api/templates/<id>/card.svg → standalone GUI card
  GET  /api/series | /api/series/<id> | POST /api/series
  GET  /api/series/<id>/spec
"""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import unquote, urlparse

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
sys.path.insert(0, ATLAS)

from BACKEND.logic.gui_behavior import spec, store, suggest  # noqa: E402

PORT = int(os.environ.get("GUI_BEHAVIOR_PORT", "7826"))
HTML_PATH = os.path.join(ATLAS, "FRONTEND", "web", "gui_behavior.html")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    # ── helpers ──────────────────────────────────────────────
    def _send(self, body, status=200, ctype="application/json"):
        if not isinstance(body, (bytes, bytearray)):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,DELETE,OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status=200):
        self._send(json.dumps(data, indent=2), status)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def do_OPTIONS(self):
        self._send(b"", 204, "text/plain")

    # ── routes ───────────────────────────────────────────────
    def do_GET(self):
        p = unquote(urlparse(self.path).path).rstrip("/") or "/"

        if p == "/":
            try:
                with open(HTML_PATH, "rb") as fh:
                    return self._send(fh.read(), 200, "text/html; charset=utf-8")
            except FileNotFoundError:
                return self._send(b"gui_behavior.html not found", 404, "text/plain")

        if p == "/health":
            return self._json({"ok": True, "service": "gui_behavior", "port": PORT})

        if p == "/api/templates":
            return self._json({"templates": store.list_templates()})

        if p == "/api/series":
            return self._json({"series": store.list_series()})

        parts = p.strip("/").split("/")
        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "templates":
            # accept an id, an exact name, or a partial name
            tid = store.find_template(parts[2]) or parts[2]
            tail = parts[3] if len(parts) > 3 else ""
            if tail == "spec":
                md = spec.markdown_spec(tid)
                return self._send(md, 200, "text/markdown; charset=utf-8") if md \
                    else self._json({"error": "not found"}, 404)
            if tail == "contract":
                c = spec.contract(tid)
                return self._json(c) if c else self._json({"error": "not found"}, 404)
            if tail in ("card.svg", "card"):
                svg = spec.card_svg(tid)
                return self._send(svg, 200, "image/svg+xml") if svg \
                    else self._json({"error": "not found"}, 404)
            t = store.get_template(tid)
            return self._json(t) if t else self._json({"error": "not found"}, 404)

        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "series":
            sid = parts[2]
            if len(parts) > 3 and parts[3] == "spec":
                md = spec.series_spec(sid)
                return self._send(md, 200, "text/markdown; charset=utf-8") if md \
                    else self._json({"error": "not found"}, 404)
            s = store.get_series(sid)
            return self._json(s) if s else self._json({"error": "not found"}, 404)

        return self._json({"error": "no route", "path": p}, 404)

    def do_POST(self):
        p = unquote(urlparse(self.path).path).rstrip("/") or "/"
        body = self._body()
        if p == "/api/templates":
            return self._json(store.save_template(body))

        parts = p.strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["api", "templates"] and parts[3] == "suggest":
            tid = store.find_template(parts[2]) or parts[2]
            out = suggest.propose(tid, body.get("ask", ""))
            if out is None:
                return self._json({"error": "not found"}, 404)
            return self._json(out, 502 if out.get("error") else 200)
        if p == "/api/series":
            return self._json(store.save_series(body))
        return self._json({"error": "no route", "path": p}, 404)

    def do_DELETE(self):
        parts = urlparse(self.path).path.strip("/").split("/")
        if len(parts) == 3 and parts[:2] == ["api", "templates"]:
            return self._json(store.delete_template(parts[2]))
        return self._json({"error": "no route"}, 404)


def main():
    print(f"[gui_behavior] http://127.0.0.1:{PORT}  db={store.DB_PATH}")
    HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()  # 2026-08-19: was 0.0.0.0


if __name__ == "__main__":
    main()
