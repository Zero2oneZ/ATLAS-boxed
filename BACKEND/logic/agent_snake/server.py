"""HTTP backend for agent_snake ASCII identity map.

Serves on a dedicated port or can be mounted into the navigator server.
"""
from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

# Allow running standalone or imported
HERE = Path(__file__).resolve().parent
ATLAS = HERE.parent.parent.parent
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "agent_snake"))

from store import AgentNode, Artifact, get_tree  # noqa: E402
from grid import build_grid, expand_all, toggle  # noqa: E402

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
}

DEFAULT_WIDTH = int(os.environ.get("AGENT_SNAKE_WIDTH", "80"))


def _json(data: dict) -> tuple[bytes, int]:
    body = json.dumps(data, default=str).encode()
    return body, 200


def _read_state() -> set[str]:
    """Read persisted expansion state from env or file."""
    state_file = ATLAS / "stores" / "agent_snake_state.json"
    if state_file.exists():
        try:
            return set(json.loads(state_file.read_text()).get("expanded", []))
        except Exception:
            pass
    return {"claude-main"}


def _write_state(expanded: set[str]):
    state_file = ATLAS / "stores" / "agent_snake_state.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"expanded": sorted(expanded)}))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, body: bytes, status: int = 200, content_type: str = "application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for k, v in CORS_HEADERS.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data: dict, status: int = 200):
        body, _ = _json(data)
        self._send(body, status, "application/json")

    def _file(self, path: Path, content_type: str = "text/plain"):
        if not path.exists():
            self._json({"error": "not found"}, 404)
            return
        data = path.read_bytes()
        self._send(data, 200, content_type)

    def do_OPTIONS(self):
        self.send_response(204)
        for k, v in CORS_HEADERS.items():
            self.send_header(k, v)
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/" or path == "/index.html":
            self._file(HERE / "agent_snake.html" if (HERE / "agent_snake.html").exists()
                       else ATLAS / "FRONTEND" / "navigator" / "agent_snake.html", "text/html")
            return

        if path == "/api/agent_snake/grid":
            width = int(qs.get("width", [DEFAULT_WIDTH])[0])
            use_demo = qs.get("demo", [""])[0].lower() in ("1", "true", "yes")
            nodes, root = get_tree(use_demo)
            expanded = _read_state()
            grid = build_grid(nodes, root, expanded, width)
            self._json({
                "lines": grid.lines(),
                "click_map": grid.click_map,
                "root": root.label,
                "expanded": sorted(expanded),
            })
            return

        if path == "/api/agent_snake/tree":
            use_demo = qs.get("demo", [""])[0].lower() in ("1", "true", "yes")
            nodes, root = get_tree(use_demo)
            out = {k: n.__dict__ for k, n in nodes.items()}
            self._json({"nodes": out, "root": root.label})
            return

        self._json({"error": "unknown endpoint"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8") if length > 0 else ""
        try:
            payload = json.loads(body) if body else {}
        except Exception:
            payload = {}
        qs = parse_qs(parsed.query)

        if path == "/api/agent_snake/expand":
            label = payload.get("label") or qs.get("label", [""])[0]
            if not label:
                self._json({"error": "missing label"}, 400)
                return
            nodes, root = get_tree()
            expanded = _read_state()
            expanded = toggle(expanded, label)
            _write_state(expanded)
            width = int(payload.get("width", qs.get("width", [DEFAULT_WIDTH])[0]))
            grid = build_grid(nodes, root, expanded, width)
            self._json({
                "lines": grid.lines(),
                "click_map": grid.click_map,
                "root": root.label,
                "expanded": sorted(expanded),
            })
            return

        if path == "/api/agent_snake/bang":
            label = payload.get("label") or qs.get("label", [""])[0]
            kind = payload.get("kind") or qs.get("kind", ["expand"])[0]
            if not label:
                self._json({"error": "missing label"}, 400)
                return
            nodes, root = get_tree()
            expanded = _read_state()
            if kind == "expand":
                expanded.add(label)
            elif kind == "collapse":
                expanded.discard(label)
            elif kind == "all":
                expanded = expand_all(nodes, root)
            _write_state(expanded)
            _write_state(expanded)
            width = int(payload.get("width", qs.get("width", [DEFAULT_WIDTH])[0]))
            grid = build_grid(nodes, root, expanded, width)
            self._json({
                "lines": grid.lines(),
                "click_map": grid.click_map,
                "root": root.label,
                "expanded": sorted(expanded),
                "banged": label,
                "kind": kind,
            })
            return

        self._json({"error": "unknown endpoint"}, 404)


def main():
    import argparse
    parser = argparse.ArgumentParser(prog="agent_snake_server")
    parser.add_argument("--port", type=int, default=7812)
    parser.add_argument("--bind", default="127.0.0.1")
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    print(f"Agent Snake ASCII Map → http://{args.bind}:{args.port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.shutdown()


if __name__ == "__main__":
    main()
