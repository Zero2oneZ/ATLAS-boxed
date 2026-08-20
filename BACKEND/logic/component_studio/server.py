"""component_studio/server.py · Component builder HTTP API
Port :7817
"""

import json, os, sys, time, base64
sys.dont_write_bytecode = True
import shutil; shutil.rmtree(os.path.join(os.path.dirname(__file__), '__pycache__'), ignore_errors=True)
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import store
import generator
import stacker
import importlib
importlib.reload(store)
importlib.reload(generator)
importlib.reload(stacker)

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization",
}
PORT = int(os.environ.get("COMPONENT_PORT", "7817"))
UPLOAD_DIR = "/data/Projects/ATLAS/stores/component_uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)


def _json(data, status=200):
    body = json.dumps(data, default=str).encode("utf-8")
    return body, status, {**CORS_HEADERS, "Content-Type": "application/json"}


def _read_body(handler):
    length = int(handler.headers.get("Content-Length", 0))
    if length:
        return handler.rfile.read(length)
    return b""


def _read_json(handler):
    raw = _read_body(handler)
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


class Handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.send_response(204)
        for k, v in CORS_HEADERS.items():
            self.send_header(k, v)
        self.end_headers()

    def do_GET(self):
        p = urlparse(self.path)
        q = parse_qs(p.query)
        def qv(key, default=None):
            return q.get(key, [default])[0]

        if p.path == "/" or p.path == "/health":
            self._reply({"ok": True, "hub": "component_studio", "port": PORT})
            return

        if p.path == "/api/components":
            rows = store.list_components(tag=qv("tag"), status=qv("status", "active"),
                                         limit=int(qv("limit", "50")), offset=int(qv("offset", "0")))
            self._reply({"ok": True, "components": rows})
            return

        if p.path.startswith("/api/components/") and len(p.path.split("/")) == 4:
            cid = p.path.split("/")[-1]
            row = store.get_component(cid)
            if row:
                self._reply({"ok": True, "component": row})
            else:
                self._reply({"ok": False, "error": "not found"}, 404)
            return

        if p.path == "/api/stacks":
            rows = store.list_stacks(status=qv("status", "active"),
                                     limit=int(qv("limit", "50")), offset=int(qv("offset", "0")))
            self._reply({"ok": True, "stacks": rows})
            return

        if p.path.startswith("/api/stacks/") and len(p.path.split("/")) == 4:
            sid = p.path.split("/")[-1]
            row = store.get_stack(sid)
            if row:
                self._reply({"ok": True, "stack": row})
            else:
                self._reply({"ok": False, "error": "not found"}, 404)
            return

        self._reply({"ok": False, "error": "not found"}, 404)

    def do_POST(self):
        p = urlparse(self.path)

        if p.path == "/api/components/generate":
            body = _read_json(self)
            prompt = body.get("prompt", "")
            if not prompt:
                self._reply({"ok": False, "error": "prompt required"}, 400)
                return
            model = body.get("model", generator.DEFAULT_TEXT_MODEL)
            result = generator.generate_svg_component(prompt, model=model)
            self._reply({"ok": True, "generated": result})
            return

        if p.path == "/api/components/generate-from-image":
            content_type = self.headers.get("Content-Type", "")
            if content_type.startswith("multipart/"):
                # Simple multipart parser
                raw = _read_body(self)
                boundary = content_type.split("boundary=")[-1].strip()
                parts = raw.split(b"--" + boundary.encode())
                image_data = None
                extra_prompt = ""
                for part in parts:
                    if b"Content-Disposition" not in part:
                        continue
                    if b'filename="' in part:
                        # File upload
                        idx = part.find(b"\r\n\r\n")
                        if idx != -1:
                            image_data = part[idx+4:].rsplit(b"\r\n", 1)[0]
                    elif b'name="extra_prompt"' in part:
                        idx = part.find(b"\r\n\r\n")
                        if idx != -1:
                            extra_prompt = part[idx+4:].rsplit(b"\r\n", 1)[0].decode("utf-8", "replace")
                if not image_data:
                    self._reply({"ok": False, "error": "no image uploaded"}, 400)
                    return
                # Save to disk
                fname = f"upload-{int(time.time())}.png"
                fpath = os.path.join(UPLOAD_DIR, fname)
                with open(fpath, "wb") as f:
                    f.write(image_data)
                result = generator.generate_from_image(fpath, extra_prompt=extra_prompt)
                self._reply({"ok": True, "generated": result, "image_path": fpath})
            else:
                # JSON mode: image_path provided
                body = _read_json(self)
                fpath = body.get("image_path", "")
                extra_prompt = body.get("extra_prompt", "")
                if not fpath or not os.path.exists(fpath):
                    self._reply({"ok": False, "error": "image_path required and must exist"}, 400)
                    return
                result = generator.generate_from_image(fpath, extra_prompt=extra_prompt)
                self._reply({"ok": True, "generated": result})
            return

        if p.path == "/api/components":
            body = _read_json(self)
            cid = store.create_component(
                name=body.get("name", "Untitled"),
                svg_body=body.get("svg_body", ""),
                tags=body.get("tags", []),
                width=body.get("width", 200),
                height=body.get("height", 200),
                generated_by=body.get("generated_by", "manual"),
                prompt=body.get("prompt", ""),
                stackable=body.get("stackable", True)
            )
            self._reply({"ok": True, "component_id": cid})
            return

        if p.path == "/api/stacks":
            body = _read_json(self)
            sid = store.create_stack(
                name=body.get("name", "Untitled Stack"),
                placements=body.get("placements", []),
                width=body.get("width", 800),
                height=body.get("height", 600)
            )
            self._reply({"ok": True, "stack_id": sid})
            return

        if p.path == "/api/stacks/preview":
            body = _read_json(self)
            svg = stacker.compose(
                body.get("placements", []),
                width=body.get("width", 800),
                height=body.get("height", 600)
            )
            self._reply({"ok": True, "svg": svg})
            return

        self._reply({"ok": False, "error": "not found"}, 404)

    def do_DELETE(self):
        p = urlparse(self.path)
        if p.path.startswith("/api/components/") and len(p.path.split("/")) == 4:
            cid = p.path.split("/")[-1]
            store.delete_component(cid)
            self._reply({"ok": True})
            return
        if p.path.startswith("/api/stacks/") and len(p.path.split("/")) == 4:
            sid = p.path.split("/")[-1]
            store.delete_stack(sid)
            self._reply({"ok": True})
            return
        self._reply({"ok": False, "error": "not found"}, 404)

    def _reply(self, data, status=200):
        body, _, hdrs = _json(data, status)
        self.send_response(status)
        for k, v in hdrs.items():
            self.send_header(k, v)
        self.send_header("Content-Length", len(body))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    print(f"[component_studio] Starting on :{PORT}")
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
