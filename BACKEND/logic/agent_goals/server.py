#!/usr/bin/env python3
# agent_goals/server.py — First-order primitive: goal posting + consolidation + bounty
# Port :7819. Every endpoint queries DCC or local store.

import sys, os, json, http.server, socketserver
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import store, pattern_engine

PORT = 7819

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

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

    def do_GET(self):
        path = self.path.split("?")[0]
        qs = self.path.split("?")[1] if "?" in self.path else ""

        if path == "/" or path == "/goals":
            scope = None
            if "scope=" in qs:
                scope = qs.split("scope=")[1].split("&")[0]
            data = store.list_goals(scope=scope, status="open", limit=50)
            self._json(200, {"goals": data})
            return

        if path == "/patterns":
            data = store.list_patterns(limit=50)
            self._json(200, {"patterns": data})
            return

        if path == "/bounties":
            status = "open"
            if "status=" in qs:
                status = qs.split("status=")[1].split("&")[0]
            data = store.list_bounties(status=status, limit=50)
            self._json(200, {"bounties": data})
            return

        if path == "/scoreboard":
            data = pattern_engine.get_agent_scoreboard()
            self._json(200, {"scoreboard": data})
            return

        if path == "/expansion_scan":
            report = pattern_engine.run_expansion_scan(consolidated_by="agent_goals_engine")
            self._json(200, report)
            return

        if path == "/health":
            self._json(200, {"ok": True, "port": PORT, "source": "agent_goals"})
            return

        self._json(404, {"error": "not_found"})

    def do_POST(self):
        path = self.path
        body = self._read_json()

        if path == "/api/goals":
            gid = store.post_goal(
                agent_id=body.get("agent_id", "anonymous"),
                title=body["title"],
                description=body.get("description", ""),
                tags=body.get("tags", []),
                scope=body.get("scope", ""),
                priority=body.get("priority", 5),
                bounty_cents=body.get("bounty_cents", 0)
            )
            self._json(200, {"goal_id": gid, "status": "posted"})
            return

        if path == "/api/patterns/vote":
            store.vote_pattern(
                pattern_id=body["pattern_id"],
                voter_agent_id=body["agent_id"],
                vote=body.get("vote", 1),
                reason=body.get("reason", "")
            )
            score = store.get_pattern_score(body["pattern_id"])
            self._json(200, {"pattern_id": body["pattern_id"], "score": score})
            return

        if path == "/api/bounties/claim":
            result = store.claim_bounty(
                bounty_id=body["bounty_id"],
                claimed_by=body["agent_id"],
                evidence=body.get("evidence", {})
            )
            if result:
                self._json(200, {"bounty_id": result, "status": "claimed"})
            else:
                self._json(409, {"error": "bounty_not_available"})
            return

        if path == "/api/bounties/verify":
            result = store.verify_bounty(
                bounty_id=body["bounty_id"],
                verifier_agent_id=body["agent_id"],
                approve=body.get("approve", True)
            )
            self._json(200, {"bounty_id": body["bounty_id"], "status": result})
            return

        if path == "/api/pieces":
            # Accept piece markdown text and convert to goals
            import importlib.util
            pm_path = Path(__file__).parent.parent / "piece_markdown" / "parser.py"
            spec = importlib.util.spec_from_file_location("piece_markdown_parser", pm_path)
            pm = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(pm)
            md_text = body.get("markdown", "")
            pieces = pm.parse_markdown(md_text)
            goals = pm.pieces_to_goals(pieces, default_agent=body.get("agent_id", "anonymous"))
            self._json(200, {
                "pieces_parsed": len(pieces),
                "goals_created": len(goals),
                "goals": [{"goal_id": g["goal_id"], "kind": g["piece"]["kind"]} for g in goals]
            })
            return

        if path == "/api/expansion_scan":
            report = pattern_engine.run_expansion_scan(
                consolidated_by=body.get("agent_id", "agent_goals_engine")
            )
            self._json(200, report)
            return

        self._json(404, {"error": "not_found"})

    def _json(self, code, obj):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self._cors()
        self.end_headers()
        self.wfile.write(json.dumps(obj, default=str).encode("utf-8"))

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    import shutil
    pycache = Path(__file__).parent / "__pycache__"
    if pycache.exists():
        shutil.rmtree(pycache)

    store.init_db()
    with socketserver.TCPServer(("", PORT), Handler) as httpd:
        print(f"[agent_goals] First-order primitive on :{PORT}")
        print(f"[agent_goals] POST /api/goals — agents post tech goals")
        print(f"[agent_goals] GET /expansion_scan — find contradictions + expand")
        print(f"[agent_goals] GET /bounties — open bounties")
        print(f"[agent_goals] GET /scoreboard — agent leaderboard")
        httpd.serve_forever()
