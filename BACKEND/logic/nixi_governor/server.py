#!/data/Projects/ATLAS/.venv/bin/python3
"""nixi_governor daemon — long-running governor process.

Per _NIXSTRING_BROWSER/nixi/SKILLS.md LAW 0 + LAW 5:
  - Runs always on port 7860
  - Tick loop every 5s: read DCC, update graph, reconcile conflicts
  - HTTP surface: /health, /api/nixi/graph, /api/nixi/conflicts,
    /api/nixi/prompt/{name}, /api/nixi/webapps

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
sys.path.insert(0, str(ATLAS / "BACKEND/logic"))
from nixi_governor import store, graph, reconcile, prompt  # noqa: E402

DCC = ATLAS / "bin" / "dcc"
PORT = 7860
TICK_SECONDS = 5
ENV_BASE = {**os.environ, "DCC_AGENT": "nixi_governor"}


def _read_dcc(kind: str, scope_filter: str = "") -> list[dict]:
    """Shell out to bin/dcc --json claims kind=X."""
    cmd = [str(DCC), "--json", "claims"]
    r = subprocess.run(cmd, capture_output=True, text=True, env=ENV_BASE, timeout=15)
    if r.returncode != 0:
        return []
    try:
        rows = json.loads(r.stdout)
    except json.JSONDecodeError:
        return []
    out = []
    for row in rows:
        if row.get("kind") != kind:
            continue
        if scope_filter and not row.get("scope", "").startswith(scope_filter):
            continue
        out.append(row)
    return out


def _emit_governance(body: dict) -> None:
    try:
        subprocess.run(
            [str(DCC), "claim", "governance", "nixi_governor/tick", json.dumps(body)],
            capture_output=True, text=True, env=ENV_BASE, timeout=15,
        )
    except subprocess.TimeoutExpired:
        pass


def tick() -> dict:
    """One tick of the nixi governor loop. Returns stats for the tick_log."""
    stats = {
        "new_launches": 0,
        "new_conflicts": 0,
        "reconciliations_run": 0,
        "webapps_live": 0,
        "connections_count": 0,
    }
    # 1. read new launch claims
    launches = _read_dcc("launch")
    for lc in launches:
        try:
            body = lc.get("body", {})
            if isinstance(body, str):
                body = json.loads(body)
            name = store.upsert_webapp(body)
            stats["new_launches"] += 1
        except Exception as e:  # noqa: BLE001
            print(f"  nixi tick: bad launch claim {lc.get('id')}: {e}", file=sys.stderr)
    # 2. recompute connections
    graph.recompute()
    stats["connections_count"] = len(store.list_connections())
    # 3. read open conflicts
    conflicts = _read_dcc("tri-1")
    stats["new_conflicts"] = len(conflicts)
    # 4. run reconcile loop (per-conflict)
    for c in conflicts:
        # for the skeleton: log a governance claim, do not actually mutate
        _emit_governance({
            "step": "observed_conflict",
            "conflict_id": c.get("id"),
            "scope": c.get("scope"),
            "raised_by": c.get("raised_by"),
            "summary": c.get("summary"),
            "who": "nixi_governor",
            "what": "observed tri-1 conflict",
            "why": "nixi SKILLS.md LAW 3",
            "where_loc": c.get("scope", ""),
            "when_iso": store._now(),
        })
    stats["webapps_live"] = sum(1 for w in store.list_webapps() if w["status"] == "live")
    store.record_tick(stats)
    return stats


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # noqa: A003
        sys.stderr.write("nixi_governor " + (fmt % args) + "\n")

    def _json(self, status, payload):
        body = json.dumps(payload, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path == "/health" or self.path.startswith("/health?"):
            store.init_schema()
            s = store.stats()
            s["port"] = PORT
            s["tick_seconds"] = TICK_SECONDS
            self._json(200, {"ok": True, **s})
            return
        if self.path.startswith("/api/nixi/webapps"):
            self._json(200, {"webapps": [dict(w) for w in store.list_webapps()]})
            return
        if self.path.startswith("/api/nixi/graph"):
            self._json(200, {
                "webapps": [dict(w) for w in store.list_webapps()],
                "connections": [dict(c) for c in store.list_connections()],
                "ascii_tree": graph.ascii_tree(),
            })
            return
        if self.path.startswith("/api/nixi/conflicts"):
            self._json(200, {
                "reconciliations": [dict(r) for r in store.list_reconciliations()],
            })
            return
        if self.path.startswith("/api/nixi/prompt"):
            from urllib.parse import parse_qs
            qs = parse_qs(self.path.split("?", 1)[-1])
            name = qs.get("name", ["reconcile"])[0]
            row = store.get_active_prompt(name)
            self._json(200, {"active": dict(row) if row else None,
                              "history": [dict(r) for r in store.list_prompts(name)]})
            return
        if self.path.startswith("/api/nixi/ticks"):
            self._json(200, {"ticks": [dict(t) for t in store.recent_ticks()]})
            return
        if self.path.startswith("/api/nixi/query"):
            # GET /api/nixi/query?goal=insurance-intake
            from urllib.parse import parse_qs
            qs = parse_qs(self.path.split("?", 1)[-1])
            goal = qs.get("goal", [""])[0]
            cap = qs.get("capability", [""])[0]
            results = []
            if goal:
                results.extend([dict(w) for w in store.find_by_goal(goal)])
            if cap:
                results.extend([dict(w) for w in store.find_by_capability(cap)])
            # dedup by name
            seen, dedup = set(), []
            for r in results:
                if r["name"] in seen: continue
                seen.add(r["name"]); dedup.append(r)
            self._json(200, {"results": dedup})
            return
        self._json(404, {"error": "not_found", "path": self.path})

    def do_POST(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            body = {}
        try:
            if path.startswith("/api/nixi/prompt"):
                # POST /api/nixi/prompt/reconcile  body={body, author}
                name = path.split("/")[-1] or body.get("name", "reconcile")
                version = prompt.update(name, body["body"], body.get("author", "anonymous"))
                self._json(200, {"name": name, "version": version})
                return
            if path.startswith("/api/nixi/launch"):
                # POST /api/nixi/launch  body={name, pid, port, url, ...}
                name = store.upsert_webapp(body)
                self._json(200, {"registered": name})
                return
            self._json(404, {"error": "not_found", "path": path})
        except KeyError as e:
            self._json(400, {"error": "missing_field", "field": str(e).strip("'")})
        except Exception as e:  # noqa: BLE001
            self._json(500, {"error": "internal", "detail": str(e)})


def main() -> int:
    store.init_schema()
    print(f"nixi_governor starting on 127.0.0.1:{PORT} (tick every {TICK_SECONDS}s)", file=sys.stderr)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)

    # Spawn the tick loop in a thread so HTTP can serve while it runs
    import threading
    stop = threading.Event()

    def _tick_loop():
        while not stop.is_set():
            try:
                stats = tick()
                if stats["new_launches"] or stats["new_conflicts"]:
                    print(f"  nixi tick: {stats}", file=sys.stderr)
            except Exception as e:  # noqa: BLE001
                print(f"  nixi tick error: {e}", file=sys.stderr)
            stop.wait(TICK_SECONDS)

    t = threading.Thread(target=_tick_loop, daemon=True, name="nixi-tick")
    t.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        t.join(timeout=10)
        _emit_governance({
            "step": "shutdown", "who": "nixi_governor",
            "what": "graceful shutdown", "why": "SIGTERM",
            "where_loc": "nixi_governor/server.py",
            "when_iso": store._now(),
        })
    return 0


if __name__ == "__main__":
    sys.exit(main())