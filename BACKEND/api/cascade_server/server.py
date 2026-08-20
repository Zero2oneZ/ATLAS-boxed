#!/usr/bin/env python3
"""cascade_server — HTTP API for cascade_drive task planning, file tree ingestion,
Claude Code session spawn/monitor, and unified chat stream.

Port: 7825 (canonical)
Endpoints:
  POST /api/cascade/task           → submit prompt → planner → router → actor
  GET  /api/cascade/status/{id}    → full task state + plan + steps + sessions
  GET  /api/cascade/sessions       → active claude sessions
  POST /api/cascade/sessions/{id}/kill → SIGTERM a session
  POST /api/cascade/tree           → force re-ingest file tree
  GET  /api/cascade/chats          → unified chat stream
  GET  /health                     → {ok: true, port: 7825}
"""
from __future__ import annotations
import json
import os
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

# ── resolve ATLAS root ───────────────────────────────────────────────────
ATLAS = Path(__file__).resolve().parents[3]
ATLAS_STR = str(ATLAS)
if ATLAS_STR not in sys.path:
    sys.path.insert(0, ATLAS_STR)
if str(ATLAS / "BACKEND" / "logic") not in sys.path:
    sys.path.insert(0, str(ATLAS / "BACKEND" / "logic"))

from cascade_drive import cascade, drive, index, tree_ingest, claude_spawner  # noqa: E402
from auto_tools import discover_tools, run_tool, save_feedback, load_feedback  # noqa: E402

PORT = int(os.environ.get("CASCADE_PORT", "7825"))


def _json_response(handler, status: int, payload: dict) -> None:
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _read_body(handler) -> bytes:
    length = int(handler.headers.get("Content-Length", "0"))
    return handler.rfile.read(length) if length > 0 else b""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # Suppress default logging; ATLAS services manage their own logs
        pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        p = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if p == "/" or p == "/tools":
            # Serve the flat HTML dashboard
            try:
                html_path = Path(__file__).parent / "tools_dashboard.html"
                with open(html_path, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                _json_response(self, 500, {"ok": False, "error": str(e)})
            return

        if p == "/health":
            _json_response(self, 200, {"ok": True, "port": PORT, "service": "cascade_server"})
            return

        if p == "/api/cascade/sessions":
            active_only = (qs.get("active", ["1"])[0] or "1") != "0"
            rows = claude_spawner.list_sessions(active_only=active_only)
            _json_response(self, 200, {"ok": True, "sessions": rows, "count": len(rows)})
            return

        if p.startswith("/api/cascade/status/"):
            task_id = p.split("/api/cascade/status/", 1)[-1]
            if not task_id:
                _json_response(self, 400, {"ok": False, "error": "missing task_id"})
                return
            # Gather state from drive + index
            state = drive.state_latest(task_id)
            plan = drive.plan_read(task_id)
            steps = index.query_steps(task_id)
            sessions = [s for s in claude_spawner.list_sessions(active_only=False) if s["session_id"].startswith(task_id)]
            chain = drive.chain_for_task(task_id)
            _json_response(self, 200, {
                "ok": True,
                "task_id": task_id,
                "state": state,
                "plan": plan,
                "steps": steps,
                "sessions": sessions,
                "chain": chain,
            })
            return

        if p == "/api/cascade/chats":
            # Unified stream: cascade tasks + claude sessions + index artifacts
            limit = 100
            try:
                limit = int(qs.get("limit", ["100"])[0])
            except Exception:
                pass
            tasks = index.query_tasks(limit=limit)
            sessions = claude_spawner.list_sessions(active_only=False)
            # Merge into a single chronological-ish stream
            stream: list[dict] = []
            for t in tasks:
                stream.append({
                    "id": t["task_id"],
                    "kind": "cascade_task",
                    "scope": t.get("scope", ""),
                    "status": t["status"],
                    "prompt": t.get("prompt", "")[:200],
                    "model": t.get("plan_model", ""),
                    "ts": t.get("created_at", "0"),
                })
            for s in sessions:
                stream.append({
                    "id": s["session_id"],
                    "kind": "claude_session",
                    "status": s.get("status", ""),
                    "model": s.get("model", ""),
                    "pid": s.get("pid", 0),
                    "ts": s.get("started_at", "0"),
                })
            # Sort by ts desc
            stream.sort(key=lambda x: int(x.get("ts") or "0"), reverse=True)
            _json_response(self, 200, {"ok": True, "stream": stream[:limit]})
            return

        # ── auto_tools ──────────────────────────────────────────────────────
        if p == "/api/tools":
            tools = discover_tools()
            # Enrich with feedback
            fb = load_feedback()
            fb_by_tool: dict[str, list] = {}
            for e in fb:
                fb_by_tool.setdefault(e["tool_id"], []).append(e)
            for t in tools:
                t["feedback"] = fb_by_tool.get(t["id"], [])[-5:]
                t["last_status"] = t["feedback"][-1]["status"] if t["feedback"] else "unknown"
            _json_response(self, 200, {"ok": True, "tools": tools, "count": len(tools)})
            return

        if p.startswith("/api/tools/feedback"):
            tool_id = qs.get("tool_id", [""])[0]
            rows = load_feedback(tool_id=tool_id if tool_id else None, limit=50)
            _json_response(self, 200, {"ok": True, "feedback": rows})
            return

        _json_response(self, 404, {"ok": False, "error": f"GET {p} not found"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        p = parsed.path
        body = _read_body(self)
        try:
            req = json.loads(body.decode("utf-8")) if body else {}
        except Exception:
            req = {}

        if p == "/api/cascade/task":
            prompt = req.get("prompt", "").strip()
            scope = req.get("scope", "rlp-cascade").strip()
            include_tree = req.get("include_tree", True)
            focus_paths = req.get("focus_paths") or []
            if not prompt:
                _json_response(self, 400, {"ok": False, "error": "missing prompt"})
                return
            # Run cascade async so we don't block the HTTP response
            task_id = drive.inbox_append(prompt, scope)
            drive.state_transition(task_id, "pending")
            index.upsert_task(task_id, scope, prompt, "pending")

            def _run_bg():
                try:
                    cascade.run_task(
                        prompt, scope,
                        include_tree=include_tree, focus_paths=focus_paths,
                        task_id=task_id,
                    )
                except Exception as e:
                    drive.state_transition(task_id, "error", str(e))

            threading.Thread(target=_run_bg, daemon=True).start()
            _json_response(self, 202, {"ok": True, "task_id": task_id, "status": "pending", "scope": scope})
            return

        if p == "/api/cascade/tree":
            scope = req.get("scope", "rlp-cascade")
            max_depth = req.get("max_depth", 4)
            focus_paths = req.get("focus_paths")
            try:
                snap = tree_ingest.ingest_for_prompt(scope=scope, max_depth=max_depth, focus_paths=focus_paths or [])
                _json_response(self, 200, {"ok": True, "snapshot": snap, "scope": scope})
            except Exception as e:
                _json_response(self, 500, {"ok": False, "error": str(e)})
            return

        if p.startswith("/api/cascade/sessions/") and p.endswith("/kill"):
            parts = p.split("/")
            if len(parts) >= 5:
                task_id = parts[4]
                ok = claude_spawner.kill_session(task_id)
                _json_response(self, 200, {"ok": ok, "task_id": task_id, "action": "SIGTERM"})
                return

        # ── auto_tools POST ─────────────────────────────────────────────────
        if p == "/api/tools/run":
            tool_id = req.get("tool_id", "").strip()
            args = req.get("args", "")
            timeout = req.get("timeout", 120)
            if not tool_id:
                _json_response(self, 400, {"ok": False, "error": "missing tool_id"})
                return
            result = run_tool(tool_id, args, timeout)
            _json_response(self, 200, result)
            return

        if p == "/api/tools/feedback":
            tool_id = req.get("tool_id", "").strip()
            status = req.get("status", "").strip()  # works | broken | slow | unclear
            notes = req.get("notes", "").strip()
            scope = req.get("scope", "rlp-tools")
            if not tool_id or not status:
                _json_response(self, 400, {"ok": False, "error": "missing tool_id or status"})
                return
            result = save_feedback(tool_id, status, notes, scope)
            _json_response(self, 200, result)
            return

        if p == "/api/tools/ask":
            prompt = req.get("prompt", "").strip()
            scope = req.get("scope", "rlp-tools").strip()
            if not prompt:
                _json_response(self, 400, {"ok": False, "error": "missing prompt"})
                return
            # Submit to cascade (natural language → plan → action)
            task_id = drive.inbox_append(prompt, scope)
            drive.state_transition(task_id, "pending")
            index.upsert_task(task_id, scope, prompt, "pending")

            def _run_bg():
                try:
                    cascade.run_task(prompt, scope, task_id=task_id)
                except Exception as e:
                    drive.state_transition(task_id, "error", str(e))

            threading.Thread(target=_run_bg, daemon=True).start()
            _json_response(self, 202, {"ok": True, "task_id": task_id, "status": "pending", "scope": scope})
            return

        _json_response(self, 404, {"ok": False, "error": f"POST {p} not found"})


def main():
    server = HTTPServer(("127.0.0.1", PORT), Handler)
    print(f"[cascade_server] listening on :{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[cascade_server] shutting down")
        server.shutdown()


if __name__ == "__main__":
    main()
