#!/usr/bin/env python3
# live_piece/server.py — WebSocket + HTTP endpoint for live piece stream
# Accepts pieces from multiple sources (watcher, web, other agents)
# and routes them into agent_goals + task router in real-time.
# Port :7820

import sys, json, http.server, socketserver, threading, queue, time
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).parent))
import watcher

PORT = 7821

# Shared queue: pieces from any source go here
PIECE_QUEUE = queue.Queue()

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args): pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _read_json(self):
        cl = int(self.headers.get("Content-Length", 0))
        if cl:
            return json.loads(self.rfile.read(cl).decode("utf-8"))
        return {}

    def _json(self, code, obj):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self._cors()
        self.end_headers()
        self.wfile.write(json.dumps(obj, default=str).encode("utf-8"))

    def do_GET(self):
        path = self.path
        if path == "/health":
            self._json(200, {"ok": True, "port": PORT, "source": "live_piece"})
            return
        if path == "/stream":
            # SSE stream of pieces as they arrive
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self._cors()
            self.end_headers()
            try:
                while True:
                    piece = PIECE_QUEUE.get(timeout=30)
                    data = json.dumps(piece, default=str)
                    self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
                    self.wfile.flush()
            except queue.Empty:
                self.wfile.write(b"data: {\"ping\":true}\n\n")
            return
        self._json(404, {"error": "not_found"})

    def do_POST(self):
        path = self.path
        body = self._read_json()

        if path == "/api/piece":
            piece = {
                "raw": body.get("text", ""),
                "text": body.get("text", ""),
                "tags": body.get("tags", []),
                "priority": body.get("priority", 5),
                "bounty_cents": body.get("bounty_cents", 0),
                "scope": body.get("scope", "live_piece"),
                "agent_id": body.get("agent_id", "anonymous"),
                "keystrokes": body.get("keystrokes", 0),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "source": body.get("source", "http"),
            }
            PIECE_QUEUE.put(piece)
            self._json(200, {"status": "queued", "piece_hash": _hash_piece(piece)})
            return

        if path == "/api/pieces/batch":
            count = 0
            for text in body.get("pieces", []):
                piece = watcher.LivePieceState()._parse_piece(text)
                piece["source"] = "batch"
                PIECE_QUEUE.put(piece)
                count += 1
            self._json(200, {"queued": count})
            return

        self._json(404, {"error": "not_found"})


def _hash_piece(piece):
    import hashlib
    return hashlib.sha256(piece["text"].encode()).hexdigest()[:12]


def _piece_processor():
    """Background thread: consume queue, post to DCC, launch agents."""
    import importlib.util
    # Lazy import agent_goals store
    ag_path = Path("/data/Projects/ATLAS/BACKEND/logic/agent_goals/store.py")
    spec = importlib.util.spec_from_file_location("agent_goals_store", ag_path)
    ag = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ag)

    while True:
        piece = PIECE_QUEUE.get()
        try:
            print(f"[live_piece] Processing: {piece['text'][:50]}")

            # Post to DCC
            claim_id = watcher.post_piece_to_dcc(piece)
            piece["dcc_claim_id"] = claim_id

            # Create goal
            if piece.get("text"):
                gid = ag.post_goal(
                    agent_id=piece.get("agent_id", "anonymous"),
                    title=piece["text"],
                    description=f"Live piece from {piece.get('source','unknown')}, keystrokes={piece.get('keystrokes',0)}",
                    tags=piece.get("tags", []),
                    scope=piece.get("scope", "live_piece"),
                    priority=piece.get("priority", 5),
                    bounty_cents=piece.get("bounty_cents", 0)
                )
                piece["goal_id"] = gid
                print(f"[live_piece] → goal {gid}, dcc #{claim_id}")

            # Launch agent
            proc = watcher.launch_agent_for_piece(piece)
            stdout, _ = proc.communicate(timeout=30)
            piece["agent_output"] = stdout.strip()

        except Exception as e:
            print(f"[live_piece] Error processing piece: {e}")
        finally:
            PIECE_QUEUE.task_done()


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    import shutil
    pycache = Path(__file__).parent / "__pycache__"
    if pycache.exists():
        shutil.rmtree(pycache)

    # Start processor thread
    t = threading.Thread(target=_piece_processor, daemon=True)
    t.start()

    with socketserver.TCPServer(("", PORT), Handler) as httpd:
        print(f"[live_piece] Server on :{PORT}")
        print(f"[live_piece] POST /api/piece — submit a piece")
        print(f"[live_piece] GET /stream — SSE stream of pieces")
        print(f"[live_piece] Queue processor running in background")
        httpd.serve_forever()
