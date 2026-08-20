#!/data/Projects/ATLAS/.venv/bin/python3
"""3xonnel/server.py — Non-linear decision graph agent platform on :7814.

API surface:
  GET  /health
  GET  /api/graphs                   → list graphs
  POST /api/graphs                   → create graph
  GET  /api/graphs/{graph_id}        → full graph (nodes+edges)
  PATCH /api/graphs/{graph_id}       → update graph
  DELETE /api/graphs/{graph_id}     → delete graph
  POST /api/graphs/{graph_id}/nodes  → add node
  DELETE /api/graphs/{graph_id}/nodes/{node_id}
  POST /api/graphs/{graph_id}/edges  → add edge
  DELETE /api/graphs/{graph_id}/edges/{edge_id}
  POST /api/sessions                → start traversal
  GET  /api/sessions/{session_id}   → session state + path
  POST /api/sessions/{session_id}/advance → follow edge
  POST /api/sessions/{session_id}/context → update context
  POST /api/sessions/{session_id}/terminate → end + result
  GET  /api/agents                   → list agents
  POST /api/agents                   → create agent
  GET  /api/workspaces               → list workspaces
  POST /api/workspaces               → create workspace
  GET  /api/workspaces/{id}/graphs   → graphs in workspace
  POST /api/workspaces/{id}/share    → share graph into workspace
  GET  /api/graphs/{id}/comments    → comments on graph nodes
  POST /api/graphs/{id}/comments     → add comment
  PATCH /api/comments/{id}           → resolve comment
  POST /api/graphs/{id}/versions     → save version
  GET  /api/graphs/{id}/versions     → list versions
"""
from __future__ import annotations

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
ATLAS = ROOT.parents[2]

sys.path.insert(0, str(ROOT))
import graph_store

DEFAULT_PORT = 7814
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
        print(f"[3xonnel] {self.address_string()} - {fmt % args}")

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
            _json(self, {"ok": True, "version": VERSION, "port": DEFAULT_PORT, "service": "3xonnel_decision_graphs"})
            return

        if path == "/api/graphs":
            status = qs.get("status", [None])[0]
            tag = qs.get("tag", [None])[0]
            rows = graph_store.list_graphs(status=status, tag=tag)
            _json(self, {"ok": True, "count": len(rows), "graphs": rows})
            return

        if path.startswith("/api/graphs/") and len(path.split("/")) == 4:
            graph_id = path.split("/")[-1]
            g = graph_store.get_graph(graph_id)
            if not g:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            _json(self, {"ok": True, "graph": g})
            return

        if path == "/api/agents":
            rows = graph_store.list_agents(status=qs.get("status", [None])[0])
            _json(self, {"ok": True, "count": len(rows), "agents": rows})
            return

        if path.startswith("/api/sessions/"):
            session_id = path.split("/")[-1]
            sess = graph_store.get_session(session_id)
            if not sess:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            _json(self, {"ok": True, "session": sess})
            return

        # ── workspaces ──────────────────────────
        if path == "/api/workspaces":
            rows = graph_store.list_workspaces(
                owner_email=qs.get("owner", [None])[0],
                member_email=qs.get("member", [None])[0],
            )
            _json(self, {"ok": True, "count": len(rows), "workspaces": rows})
            return

        if path.startswith("/api/workspaces/") and path.endswith("/graphs"):
            workspace_id = path.split("/")[-2]
            rows = graph_store.list_graphs_for_workspace(workspace_id)
            _json(self, {"ok": True, "count": len(rows), "graphs": rows})
            return

        # ── comments ───────────────────────────
        if path.startswith("/api/graphs/") and path.endswith("/comments"):
            graph_id = path.split("/")[-2]
            rows = graph_store.list_comments(graph_id=graph_id, status=qs.get("status", [None])[0])
            _json(self, {"ok": True, "count": len(rows), "comments": rows})
            return

        # ── versions ───────────────────────────
        if path.startswith("/api/graphs/") and path.endswith("/versions"):
            graph_id = path.split("/")[-2]
            rows = graph_store.list_versions(graph_id)
            _json(self, {"ok": True, "count": len(rows), "versions": rows})
            return

        _json(self, {"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        data = _parse_body(self)

        if path == "/api/graphs":
            r = graph_store.create_graph(data)
            _json(self, r)
            return

        if path.startswith("/api/graphs/") and path.endswith("/nodes"):
            graph_id = path.split("/")[-2]
            r = graph_store.create_node(graph_id, data)
            _json(self, r)
            return

        if path.startswith("/api/graphs/") and path.endswith("/edges"):
            graph_id = path.split("/")[-2]
            r = graph_store.create_edge(graph_id, data)
            _json(self, r)
            return

        if path == "/api/sessions":
            r = graph_store.create_session(data.get("graph_id"), data.get("user_email"), data.get("context"))
            _json(self, r)
            return

        if path.startswith("/api/sessions/") and path.endswith("/advance"):
            session_id = path.split("/")[-2]
            r = graph_store.advance_session(session_id, data.get("edge_id"), data.get("choice_label"), data.get("agent_id"))
            _json(self, r)
            return

        if path.startswith("/api/sessions/") and path.endswith("/context"):
            session_id = path.split("/")[-2]
            r = graph_store.update_session_context(session_id, data.get("context", {}))
            _json(self, r)
            return

        if path.startswith("/api/sessions/") and path.endswith("/terminate"):
            session_id = path.split("/")[-2]
            r = graph_store.terminate_session(session_id, data.get("result", {}))
            _json(self, r)
            return

        if path == "/api/agents":
            r = graph_store.create_agent(data)
            _json(self, r)
            return

        # ── workspaces ──────────────────────────
        if path == "/api/workspaces":
            r = graph_store.create_workspace(data)
            _json(self, r)
            return

        if path.startswith("/api/workspaces/") and path.endswith("/share"):
            workspace_id = path.split("/")[-2]
            r = graph_store.share_graph(
                data.get("graph_id"), workspace_id,
                data.get("permission", "read"), data.get("shared_by", ""),
            )
            _json(self, r)
            return

        # ── comments ───────────────────────────
        if path.startswith("/api/graphs/") and path.endswith("/comments"):
            graph_id = path.split("/")[-2]
            r = graph_store.add_comment(
                data.get("node_id"), graph_id,
                data.get("author_email"), data.get("body"), data.get("category", "note"),
            )
            _json(self, r)
            return

        # ── versions ───────────────────────────
        if path.startswith("/api/graphs/") and path.endswith("/versions"):
            graph_id = path.split("/")[-2]
            r = graph_store.save_version(graph_id, data.get("created_by", ""), data.get("changelog", ""))
            _json(self, r)
            return

        _json(self, {"error": "not found"}, 404)

    def do_PATCH(self):
        parsed = urlparse(self.path)
        path = parsed.path
        data = _parse_body(self)

        if path.startswith("/api/graphs/") and len(path.split("/")) == 4:
            graph_id = path.split("/")[-1]
            _json(self, graph_store.update_graph(graph_id, data))
            return

        if path.startswith("/api/comments/"):
            comment_id = path.split("/")[-1]
            _json(self, graph_store.update_comment(comment_id, data.get("status", "resolved")))
            return

        _json(self, {"error": "not found"}, 404)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path
        parts = path.split("/")

        if path.startswith("/api/graphs/") and len(parts) == 4:
            graph_id = parts[-1]
            _json(self, graph_store.delete_graph(graph_id))
            return

        if path.startswith("/api/graphs/") and "nodes" in parts:
            node_id = parts[-1]
            _json(self, graph_store.delete_node(node_id))
            return

        if path.startswith("/api/graphs/") and "edges" in parts:
            edge_id = parts[-1]
            _json(self, graph_store.delete_edge(edge_id))
            return

        _json(self, {"error": "not found"}, 404)


def serve(port: int = DEFAULT_PORT):
    graph_store.init_schema()
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"[3xonnel] serving on http://127.0.0.1:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[3xonnel] shutting down")
        server.shutdown()


def main():
    ap = argparse.ArgumentParser(description="3xonnel decision graph platform")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    serve(args.port)


if __name__ == "__main__":
    main()
