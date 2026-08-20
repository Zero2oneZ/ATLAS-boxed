#!/usr/bin/env python3
# dcc_gui/server.py — Backend-rendered builder dashboard
# Serves HTML computed from live DCC queries. No static content.
# Port :7818. Every request triggers fresh DCC --json calls.

import sys, os, json, http.server, socketserver
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import render, store

PORT = 7818

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # quiet

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        path = self.path

        if path == "/" or path == "/builder":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self._cors()
            self.end_headers()
            html = render.render_builder_dashboard()
            self.wfile.write(html.encode("utf-8"))
            return

        if path == "/api/dcc_snapshot":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._cors()
            self.end_headers()
            # raw snapshot for HTMX/AJAX consumers
            data = store.build_needs_snapshot()
            self.wfile.write(json.dumps(data, default=str).encode("utf-8"))
            return

        if path == "/api/design_pattern":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._cors()
            self.end_headers()
            data = store.build_needs_snapshot()
            self.wfile.write(json.dumps(data.get("design_pattern", {}), default=str).encode("utf-8"))
            return

        if path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._cors()
            self.end_headers()
            self.wfile.write(json.dumps({"ok": True, "port": PORT, "source": "dcc_gui"}).encode("utf-8"))
            return

        self.send_response(404)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Not found")

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    import shutil
    pycache = Path(__file__).parent / "__pycache__"
    if pycache.exists():
        shutil.rmtree(pycache)

    with socketserver.TCPServer(("", PORT), Handler) as httpd:
        print(f"[dcc_gui] Backend-rendered builder dashboard on :{PORT}")
        print(f"[dcc_gui] DCC queries drive every pixel. No static content.")
        print(f"[dcc_gui] http://127.0.0.1:{PORT}/builder")
        httpd.serve_forever()
