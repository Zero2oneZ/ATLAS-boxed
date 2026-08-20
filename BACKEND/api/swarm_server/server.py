#!/data/Projects/ATLAS/.venv/bin/python3
"""swarm_server/server.py — ATLAS swarm cache + intelligence gather on :7803.

Hot-cache layer: every DB mutation routes through here.
Intelligence gather: cross-references incoming writes against existing state,
detects patterns (duplicate workflows, orphan nodes, prediction drift),
and emits alerts via SSE.

The swarm stays cold until proxy_matrix fans a request to it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ATLAS = Path("/data/Projects/ATLAS")
DB_PATH = ATLAS / "stores" / "bot_memory.sqlite"
PORT = 7803
VERSION = "0.1.0"

# ═══ CODIE compression ═══
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic"))
try:
    import codie_codec as _codie
except Exception:
    _codie = None

# ═══ Hot cache: last-N of each entity type ═══
_HOT = {
    "dag_workflows": [],
    "dag_nodes": [],
    "dag_edges": [],
    "dag_predictions": [],
    "gui_apps": [],
    "network_plans": [],
    "chat_turns": [],
    "recipes": [],
}
_HOT_LOCK = threading.Lock()
_HOT_LIMIT = 200

# ═══ Intelligence gather: pattern alerts ═══
_ALERTS = []
_ALERT_LOCK = threading.Lock()
_ALERT_LIMIT = 500

# ═══ SSE subscribers ═══
_SSE_SUBS: list[queue.Queue] = []
_SSE_LOCK = threading.Lock()


def _emit(evt_type: str, payload: dict):
    msg = f"data: {json.dumps({'t': evt_type, 'p': payload}, default=str)}\n\n"
    with _SSE_LOCK:
        dead = []
        for q in _SSE_SUBS:
            try:
                q.put_nowait(msg)
            except queue.Full:
                dead.append(q)
        for q in dead:
            try:
                _SSE_SUBS.remove(q)
            except ValueError:
                pass


def _bot_db():
    conn = sqlite3.connect(DB_PATH, isolation_level=None, timeout=8.0)
    conn.row_factory = sqlite3.Row
    return conn


def _cache_put(table: str, row: dict):
    with _HOT_LOCK:
        _HOT.setdefault(table, [])
        _HOT[table].insert(0, row)
        if len(_HOT[table]) > _HOT_LIMIT:
            _HOT[table] = _HOT[table][:_HOT_LIMIT]


def _alert(level: str, scope: str, msg: str, meta: dict | None = None):
    a = {"ts": time.time(), "level": level, "scope": scope, "msg": msg, "meta": meta or {}}
    with _ALERT_LOCK:
        _ALERTS.insert(0, a)
        if len(_ALERTS) > _ALERT_LIMIT:
            _ALERTS[:] = _ALERTS[:_ALERT_LIMIT]
    _emit("intel.alert", a)


def _intel_gather(table: str, row: dict):
    """Cross-reference incoming writes. Called inside DB write transaction."""
    if table == "dag_workflows":
        # Detect duplicate workflow names
        c = _bot_db()
        name = row.get("name", "")
        dup = c.execute(
            "SELECT COUNT(*) n FROM dag_workflows WHERE name = ?",
            (name,),
        ).fetchone()
        c.close()
        if dup and dup["n"] > 1:
            _alert("warn", "dag", f"duplicate workflow name '{name}' ({dup['n']} copies)", {"name": name})

    elif table == "dag_nodes":
        # Detect orphan nodes (no edges)
        wf = row.get("workflow_cid", "")
        c = _bot_db()
        orphan = c.execute(
            "SELECT COUNT(*) n FROM dag_nodes WHERE workflow_cid = ? AND node_id NOT IN (SELECT from_node FROM dag_edges WHERE workflow_cid = ?)",
            (wf, wf),
        ).fetchone()
        c.close()
        if orphan and orphan["n"] > 0:
            _alert("info", "dag", f"{orphan['n']} orphan nodes in {wf}", {"workflow_cid": wf})

    elif table == "dag_predictions":
        # Detect prediction drift: same intent/asset_kind but wildly different recipes
        intent = row.get("intent", "")
        asset = row.get("asset_kind", "")
        recipe = row.get("recipe_cid", "")
        if intent and asset and recipe:
            c = _bot_db()
            prior = c.execute(
                "SELECT recipe_cid FROM dag_predictions WHERE intent = ? AND asset_kind = ? AND recipe_cid != ? ORDER BY predicted_at DESC LIMIT 1",
                (intent, asset, recipe),
            ).fetchone()
            c.close()
            if prior and prior["recipe_cid"] != recipe:
                _alert(
                    "info",
                    "predict",
                    f"recipe drift: {intent}/{asset} switched {prior['recipe_cid'][:8]}→{recipe[:8]}",
                    {"intent": intent, "asset_kind": asset, "old_recipe": prior["recipe_cid"], "new_recipe": recipe},
                )

    elif table == "gui_apps":
        _alert("info", "app", f"app registered: {row.get('name','?')} on port {row.get('port','?')}", {"app_cid": row.get("app_cid"), "name": row.get("name")})

    elif table == "network_plans":
        _alert("info", "plan", f"network plan {row.get('action','saved')}: {row.get('title','?')}", {"plan_cid": row.get("plan_cid"), "owner": row.get("owner_ident")})


def _handle_cache(body: dict) -> dict:
    """Receive a mutation, write to DB, cache it, intelligence-gather, emit."""
    table = body.get("table", "")
    action = body.get("action", "")  # insert | update | delete
    row = body.get("row", {})
    where = body.get("where", {})

    if not table or not action:
        return {"ok": False, "error": "table + action required"}

    c = _bot_db()
    try:
        if action == "insert":
            cols = list(row.keys())
            vals = list(row.values())
            ph = ",".join("?" for _ in cols)
            c.execute(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({ph})", vals)
        elif action == "update":
            if not where:
                return {"ok": False, "error": "where required for update"}
            sets = ",".join(f"{k}=?" for k in row)
            wcols = list(where.keys())
            wvals = list(where.values())
            c.execute(f"UPDATE {table} SET {sets} WHERE {' AND '.join(f'{k}=?' for k in wcols)}", list(row.values()) + wvals)
        elif action == "delete":
            if not where:
                return {"ok": False, "error": "where required for delete"}
            wcols = list(where.keys())
            wvals = list(where.values())
            c.execute(f"DELETE FROM {table} WHERE {' AND '.join(f'{k}=?' for k in wcols)}", wvals)
        else:
            return {"ok": False, "error": f"unknown action {action}"}
    except Exception as e:
        return {"ok": False, "error": f"db write failed: {e}"}
    finally:
        c.close()

    # Hot cache + intel
    _cache_put(table, {"action": action, "row": row, "where": where, "ts": time.time()})
    _intel_gather(table, row)

    # Notify subscribers
    _emit("swarm.mutated", {"table": table, "action": action, "row_keys": list(row.keys())})

    return {"ok": True, "cached": True, "table": table, "action": action}


def _handle_query(body: dict) -> dict:
    """Read from DB via swarm (always hits sqlite, but can be hot-cached later)."""
    sql = body.get("sql", "")
    params = body.get("params", [])
    if not sql:
        return {"ok": False, "error": "sql required"}
    c = _bot_db()
    try:
        rows = [dict(r) for r in c.execute(sql, params)]
        return {"ok": True, "rows": rows, "count": len(rows)}
    except Exception as e:
        return {"ok": False, "error": f"query failed: {e}"}
    finally:
        c.close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[swarm:{PORT}] {self.address_string()} - {fmt % args}")

    def _send_json(self, data: dict, status: int = 200, codie: bool = False):
        raw = json.dumps(data, default=str)
        if codie and _codie:
            raw = _codie.encode(raw)
        body = raw.encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        if codie:
            self.send_header("X-Codie-Compressed", "1")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            return json.loads(raw.decode())
        except Exception:
            return {}

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        qs = parse_qs(urlparse(self.path).query)
        use_codie = bool(qs.get("codie", [""])[0])

        if path in ("/health", "/api/swarm/health"):
            self._send_json({"ok": True, "version": VERSION, "port": PORT, "cache_tables": list(_HOT.keys()), "alerts": len(_ALERTS)}, codie=use_codie)
            return

        if path == "/api/swarm/events":
            # SSE — intelligence + mutation stream
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            q = queue.Queue(maxsize=256)
            with _SSE_LOCK:
                _SSE_SUBS.append(q)
            self.wfile.write(": connected\n\n".encode())
            self.wfile.flush()
            try:
                while True:
                    try:
                        msg = q.get(timeout=25)
                        self.wfile.write(msg.encode())
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(": heartbeat\n\n".encode())
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                with _SSE_LOCK:
                    try:
                        _SSE_SUBS.remove(q)
                    except ValueError:
                        pass
            return

        if path == "/api/swarm/cache":
            table = (qs.get("table", [""])[0] or "").strip()
            with _HOT_LOCK:
                data = _HOT.get(table, [])
            self._send_json({"ok": True, "table": table, "count": len(data), "rows": data[:50]}, codie=use_codie)
            return

        if path == "/api/swarm/alerts":
            level = (qs.get("level", [""])[0] or "").strip()
            scope = (qs.get("scope", [""])[0] or "").strip()
            with _ALERT_LOCK:
                alerts = _ALERTS[:]
            if level:
                alerts = [a for a in alerts if a["level"] == level]
            if scope:
                alerts = [a for a in alerts if a["scope"] == scope]
            self._send_json({"ok": True, "count": len(alerts), "alerts": alerts[:100]}, codie=use_codie)
            return

        self._send_json({"error": "not found"}, 404, codie=use_codie)

    def do_POST(self):
        path = urlparse(self.path).path
        body = self._read_body()
        qs_post = parse_qs(urlparse(self.path).query)
        use_codie = bool(qs_post.get("codie", [""])[0])

        if path == "/api/swarm/cache":
            self._send_json(_handle_cache(body), codie=use_codie)
            return

        if path == "/api/swarm/query":
            self._send_json(_handle_query(body), codie=use_codie)
            return

        if path == "/api/swarm/intel":
            # On-demand intelligence gather against current state
            scope = body.get("scope", "global")
            c = _bot_db()
            intel = {}
            try:
                if scope in ("global", "dag"):
                    wf = c.execute("SELECT COUNT(*) n FROM dag_workflows").fetchone()
                    nd = c.execute("SELECT COUNT(*) n FROM dag_nodes").fetchone()
                    ed = c.execute("SELECT COUNT(*) n FROM dag_edges").fetchone()
                    rc = c.execute("SELECT COUNT(*) n FROM recipes").fetchone()
                    intel["dag"] = {"workflows": wf["n"], "nodes": nd["n"], "edges": ed["n"], "recipes": rc["n"]}
                if scope in ("global", "app"):
                    ap = c.execute("SELECT COUNT(*) n FROM gui_apps").fetchone()
                    intel["apps"] = {"registered": ap["n"]}
                if scope in ("global", "plan"):
                    pl = c.execute("SELECT COUNT(*) n FROM network_plans").fetchone()
                    intel["plans"] = {"total": pl["n"]}
                if scope in ("global", "predict"):
                    pr = c.execute("SELECT COUNT(*) n FROM dag_predictions").fetchone()
                    intel["predictions"] = {"total": pr["n"]}
            finally:
                c.close()
            _emit("intel.gathered", {"scope": scope, "intel": intel})
            self._send_json({"ok": True, "scope": scope, "intel": intel}, codie=use_codie)
            return

        self._send_json({"error": "not found"}, 404, codie=use_codie)


def serve(port: int = PORT):
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"[swarm_server] serving on http://127.0.0.1:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[swarm_server] shutting down")
        server.shutdown()


def main():
    ap = argparse.ArgumentParser(description="ATLAS swarm_server")
    ap.add_argument("--port", type=int, default=PORT)
    args = ap.parse_args()
    serve(args.port)


if __name__ == "__main__":
    main()
