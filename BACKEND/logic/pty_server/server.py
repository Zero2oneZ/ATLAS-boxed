"""pty_server — a real PTY over HTTP+SSE for TerminalTab (2026-08-17).

The old claude-terminal (:7681) was consolidated; this is its ATLAS-native
successor on the same port. Design:

  POST /api/pty/spawn          {shell?, cwd?} → {ok, session_id}
  GET  /api/pty/<id>/stream    SSE of output events (heartbeat every 10s)
  POST /api/pty/<id>/write     {data} → write to the pty's stdin
  POST /api/pty/<id>/kill      → terminate
  GET  /api/pty/list           → live sessions

Each session spawns a real shell on a real pty (pty.openpty + subprocess),
so line editing, colors, and interactive programs behave like a terminal.
The GUI renders output in a <pre>; it does NOT emulate xterm control codes
(vim/top are out of scope for v1 — honest note in the UI).
"""
from __future__ import annotations

import json
import os
import pty
import queue
import subprocess
import threading
import time
import uuid
from http.server import HTTPServer, BaseHTTPRequestHandler

PORT = int(os.environ.get("PTY_PORT", "7681"))
SESSIONS: dict[str, dict] = {}


def _json(h, obj, code=200):
    body = json.dumps(obj).encode()
    h.send_response(code)
    h.send_header("Content-Type", "application/json")
    h.send_header("Access-Control-Allow-Origin", "*")
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


class Session:
    def __init__(self, shell: str, cwd: str):
        self.id = "pty-" + uuid.uuid4().hex[:8]
        master, slave = pty.openpty()
        self.master = master
        self.proc = subprocess.Popen(
            [shell, "-i"], stdin=slave, stdout=slave, stderr=slave,
            cwd=cwd if os.path.isdir(cwd) else None,
            env={**os.environ, "TERM": "xterm-256color", "COLORTERM": "truecolor"},
            close_fds=True, start_new_session=True,
        )
        os.close(slave)
        self.q: queue.Queue = queue.Queue()
        self.created = time.time()
        self.alive = True
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        try:
            while True:
                data = os.read(self.master, 4096)
                if not data:
                    break
                self.q.put(data.decode("utf-8", errors="replace"))
        except OSError:
            pass
        self.alive = False
        self.q.put("\r\n\x1b[90m[process exited]\x1b[0m\r\n")

    def write(self, data: str):
        os.write(self.master, data.encode())

    def kill(self):
        try:
            self.proc.terminate()
        except OSError:
            pass
        self.alive = False


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _parts(self):
        return [p for p in self.path.split("?")[0].split("/") if p]

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parts = self._parts()
        if parts == ["api", "pty", "list"]:
            return _json(self, {"ok": True, "sessions": [
                {"id": s.id, "alive": s.alive, "created": s.created, "pid": s.proc.pid}
                for s in SESSIONS.values()]})
        if parts == ["health"]:
            return _json(self, {"ok": True, "port": PORT, "sessions": len(SESSIONS)})
        if len(parts) == 4 and parts[:2] == ["api", "pty"] and parts[3] == "stream":
            return self._stream(parts[2])
        self.send_error(404)

    def _stream(self, sid: str):
        s = SESSIONS.get(sid)
        if not s:
            return _json(self, {"ok": False, "error": "no such session"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            while True:
                try:
                    chunk = s.q.get(timeout=10)
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": hb\n\n")
                    self.wfile.flush()
                if not s.alive and s.q.empty():
                    break
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        parts = self._parts()
        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        if parts == ["api", "pty", "spawn"]:
            shell = (body.get("shell") or os.environ.get("SHELL", "/bin/bash")).strip()
            cwd = (body.get("cwd") or "/data/Projects/ATLAS").strip()
            if not os.path.isfile(shell) and "/" in shell:
                shell = "/bin/bash"
            s = Session(shell, cwd)
            SESSIONS[s.id] = s
            return _json(self, {"ok": True, "session_id": s.id, "pid": s.proc.pid})
        if len(parts) == 4 and parts[:2] == ["api", "pty"]:
            s = SESSIONS.get(parts[2])
            if not s:
                return _json(self, {"ok": False, "error": "no such session"}, 404)
            if parts[3] == "write":
                try:
                    s.write(body.get("data") or "")
                    return _json(self, {"ok": True})
                except OSError as e:
                    return _json(self, {"ok": False, "error": str(e)}, 500)
            if parts[3] == "kill":
                s.kill()
                SESSIONS.pop(s.id, None)
                return _json(self, {"ok": True})
        self.send_error(404)


if __name__ == "__main__":
    print(f"[pty_server] :{PORT}")
    HTTPServer(("127.0.0.1", PORT), H).serve_forever()
