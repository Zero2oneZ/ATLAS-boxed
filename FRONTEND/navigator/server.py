#!/usr/bin/env python3
"""ATLAS Navigator Dashboard Server

Serves the navigator HTML dashboard and provides APIs for:
  - GET  /api/scripts        → list executable scripts from bin/
  - POST /api/run            → run a script and return output
  - POST /api/focus          → update claude_focus.json
  - GET  /api/focus          → read claude_focus.json
  - GET  /api/layout         → serve layout_proposal_v3.json

Usage:
    python3 server.py --port 7999
    ./launch navigator          # via atlas_reorg_materialize generated launch script
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ATLAS = Path("/data/Projects/ATLAS")
BIN_DIR = ATLAS / "bin"
FOCUS_PATH = Path(__file__).parent / "claude_focus.json"
LAYOUT_PATH = Path(__file__).parent / "layout_proposal_v3.json"
SHELL_API = "http://127.0.0.1:7000"

# ── ATLAS/Projects (2026-08-02) ─────────────────────────────────────────────
# The page reads the SAME composer the shell's shelf reads — one data source,
# two renderers, or the grid and the tree drift.
def rail_proxy(key: str) -> dict:
    """Forward /api/rail/<key> to the shell server on :7000."""
    try:
        with urllib.request.urlopen(f"{SHELL_API}/api/rail/{key}", timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        return {"ok": False, "error": f"shell unreachable: {e}", "items": []}


_OVERVIEW_PREFAB = """## Vision
one paragraph — what this is, who it is for, what done looks like.

## Goals
-
-

## Plan
1.
2.
3.

## Dependencies
-

## Frontend
pages · components · style

## Backend & Schema
tools · agents · flows · tables

## Media & Assets
images · video · generated

## Notes
"""

def overview_paths(case_id: str) -> tuple[Path, Path]:
    docs = ATLAS / ".nix" / case_id / "docs"
    return docs / "OVERVIEW.md", docs / "OVERVIEW.meta.json"


def overview_read(case_id: str) -> dict:
    """Read .nix/<case>/docs/OVERVIEW.md (+ sidecar meta). Seed the prefab
    scaffold on first open — the general-audience face of the project."""
    md_path, meta_path = overview_paths(case_id)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    if not md_path.exists():
        md_path.write_text(_OVERVIEW_PREFAB, encoding="utf-8")
    meta = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
    meta.setdefault("sections", {})
    return {"ok": True, "case_id": case_id,
            "markdown": md_path.read_text(encoding="utf-8"), "meta": meta}


def overview_write(case_id: str, markdown: str, meta: dict) -> dict:
    md_path, meta_path = overview_paths(case_id)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(markdown or "", encoding="utf-8")
    meta_path.write_text(json.dumps(meta or {"sections": {}}, indent=1),
                         encoding="utf-8")
    return {"ok": True, "case_id": case_id, "bytes": len(markdown or "")}


_PROJECT_SCAFFOLD = [
    ("goal", "Goal & ideas"),
    ("plan", "Pre-plan"),
    ("scope", "Dependencies"),
    ("kind", "Design frontend"),
    ("kind", "Schema backend"),
]

def project_new(name: str) -> dict:
    """Add-project: mint the zNix and inject the starter template —
    the 5 prefab segments + the prefab OVERVIEW.md. Mirrors the shell's
    Build scaffold so a project started here and one started there are
    the same shape."""
    import hashlib
    import time as _t
    slug = "".join(c if c.isalnum() else "-" for c in (name or "").lower()).strip("-") or "project"
    case_id = f"main-{slug[:28]}-{hashlib.sha256(str(_t.time()).encode()).hexdigest()[:6]}"
    sup = str(ATLAS / "bin" / "nix_supervisor")
    r = subprocess.run([sup, "mkdir", case_id], capture_output=True, text=True, timeout=10)
    if r.returncode != 0:
        return {"ok": False, "error": (r.stderr or "mkdir failed")[:300]}
    mf = ATLAS / ".nix" / case_id / "manifest.json"
    if mf.exists() and name:
        m = json.loads(mf.read_text(encoding="utf-8"))
        m["name"] = name
        mf.write_text(json.dumps(m, indent=2), encoding="utf-8")
    # the starter chain — sequential, so `order` is deterministic
    for kind, text in _PROJECT_SCAFFOLD:
        subprocess.run([sup, "cascade-add", case_id, kind,
                        json.dumps({"text": text})],
                       capture_output=True, text=True, timeout=10)
    # the starter document (overview_read seeds prefab when missing;
    # writing it here makes the injection explicit)
    md_path, _ = overview_paths(case_id)
    if not md_path.exists():
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(_OVERVIEW_PREFAB.replace(
            "one paragraph — what this is, who it is for, what done looks like.",
            name or "one paragraph — what this is, who it is for, what done looks like.", 1),
            encoding="utf-8")
    return {"ok": True, "case_id": case_id, "name": name,
            "segments": len(_PROJECT_SCAFFOLD)}



# Agent Snake ASCII identity map
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "agent_snake"))
from store import get_tree  # noqa: E402
from grid import build_grid, expand_all, toggle  # noqa: E402
from tui_grid import get_tui_grid  # noqa: E402
from tui_state import save_block as tui_save_block, append_program as tui_append_program  # noqa: E402
from dcc_bridge import (  # noqa: E402
    snapshot as dcc_snapshot, claims_for_scope as dcc_claims_for_scope,
    post_claim as dcc_post_claim, open_conflict as dcc_open_conflict,
    reconcile as dcc_reconcile, register as dcc_register, resolve as dcc_resolve,
)
from tui_tape import TAPE, turn_detail as ouro_turn_detail  # noqa: E402  (OURO §8 tape)
from tui_entropy import H as ouro_H, record_ghosts_if_needed as ouro_ghosts  # noqa: E402
from tui_edit import (  # noqa: E402  (OURO §4 edit contract)
    open_zone as ouro_open_zone, commit_zone as ouro_commit_zone,
    concurrent_edit_detected as ouro_concurrent_edit, status as ouro_edit_status,
    flag_piece as ouro_flag_piece, resolve_piece as ouro_resolve_piece,
    fan_out_swarm as ouro_fan_out_swarm,
)
from tui_chat import (  # noqa: E402  (OURO chat — the <>-<>-<> chain)
    prompt_agent as ouro_prompt_agent, chain_as_segments as ouro_chain,
    chain_as_lanes as ouro_lanes, prompt_piece as ouro_prompt_piece,
)

# agent_chain ASCII IDE
AGENT_CHAIN_DIR = ATLAS / "BACKEND" / "logic" / "agent_chain"
sys.path.insert(0, str(AGENT_CHAIN_DIR))
# register the module under its own name so dataclasses can resolve annotations
import importlib.util  # noqa: E402
_spec = importlib.util.spec_from_file_location("agent_chain_engine", AGENT_CHAIN_DIR / "engine.py")
chain_engine = importlib.util.module_from_spec(_spec)
sys.modules["agent_chain_engine"] = chain_engine
_spec.loader.exec_module(chain_engine)
chain_launch = chain_engine.launch_agent
chain_heartbeat = chain_engine.heartbeat
chain_block_open = chain_engine.block_open
chain_block_close = chain_engine.block_close
chain_block_line = chain_engine.block_line
chain_bang = chain_engine.bang
chain_halt = chain_engine.halt
chain_query = chain_engine.query_block
chain_state = chain_engine.get_state
chain_conflict_open = chain_engine.conflict_open
chain_conflict_chat = chain_engine.conflict_chat
chain_conflict_resolve = chain_engine.conflict_resolve
chain_conflicts = chain_engine.get_conflicts

AGENT_SNAKE_WIDTH = 80
AGENT_SNAKE_STATE = ATLAS / "stores" / "agent_snake_state.json"
AGENT_TUI_WIDTH = 100

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
}


def _read_snake_state() -> set[str]:
    if AGENT_SNAKE_STATE.exists():
        try:
            return set(json.loads(AGENT_SNAKE_STATE.read_text()).get("expanded", []))
        except Exception:
            pass
    return {"claude-main"}


def _write_snake_state(expanded: set[str]):
    AGENT_SNAKE_STATE.parent.mkdir(parents=True, exist_ok=True)
    AGENT_SNAKE_STATE.write_text(json.dumps({"expanded": sorted(expanded)}))


def list_scripts() -> list:
    """Scan bin/ for executable files and extract metadata from header comments."""
    scripts = []
    if not BIN_DIR.exists():
        return scripts
    for f in sorted(BIN_DIR.iterdir()):
        if f.is_file() and os.access(f, os.X_OK) and not f.name.startswith("."):
            meta = {"name": f.name, "path": str(f), "size": f.stat().st_size}
            try:
                with open(f, "r", encoding="utf-8", errors="ignore") as fh:
                    lines = [fh.readline() for _ in range(8)]
                    desc = ""
                    for line in lines:
                        if line.startswith("# ") or line.startswith('"""'):
                            desc = line.strip("#\"\' \n")
                            if len(desc) > 10:
                                break
                    meta["description"] = desc[:120]
            except Exception:
                meta["description"] = ""
            scripts.append(meta)
    return scripts


def run_script(script_name: str, args: list = None) -> dict:
    """Execute a script from bin/ and capture output."""
    target = BIN_DIR / script_name
    if not target.exists() or not os.access(target, os.X_OK):
        return {"ok": False, "error": f"Script not found or not executable: {script_name}", "stdout": "", "stderr": ""}
    cmd = [str(target)] + (args or [])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return {"ok": True, "returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "Timeout after 60s", "stdout": "", "stderr": ""}
    except Exception as e:
        return {"ok": False, "error": str(e), "stdout": "", "stderr": ""}


def update_focus(payload: dict) -> dict:
    """Write claude_focus.json."""
    data = {
        "focus_id": payload.get("focus_id"),
        "focus_path": payload.get("focus_path", ""),
        "model": payload.get("model", "qwen3.5:27b"),
        "status": payload.get("status", "active"),
        "updated": datetime.now(timezone.utc).isoformat(),
    }
    with open(FOCUS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    return data


def read_focus() -> dict:
    if FOCUS_PATH.exists():
        with open(FOCUS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"focus_id": None, "focus_path": "", "model": "", "status": "idle", "updated": ""}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # Suppress default logging to keep console clean
        pass

    def _json(self, data: dict, status: int = 200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for k, v in CORS_HEADERS.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path, content_type: str = "application/octet-stream"):
        if not path.exists():
            self._json({"error": "not found"}, 404)
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        for k, v in CORS_HEADERS.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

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
            self._file(Path(__file__).parent / "index.html", "text/html")
        elif path == "/api/scripts":
            self._json({"scripts": list_scripts()})
        elif path == "/api/focus":
            self._json(read_focus())
        elif path == "/api/layout":
            self._file(LAYOUT_PATH, "application/json")
        elif path.startswith("/api/rail/"):
            # ATLAS/Projects reads the same composer as the shell's shelf.
            self._json(rail_proxy(path.rsplit("/", 1)[-1]))
        elif path == "/api/templates":
            # Template option sets for the new-project modal (checkbox options
            # + fields + design import). DATA from passes/templates_vN.json.
            try:
                tpls = sorted((ATLAS / "passes").glob("templates_v*.json"))
                if tpls:
                    d = json.loads(tpls[-1].read_text(encoding="utf-8"))
                    self._json({"ok": True, "templates": d.get("templates", [])})
                else:
                    self._json({"ok": True, "templates": []})
            except Exception as e:
                self._json({"ok": False, "error": str(e), "templates": []})
        elif path.startswith("/api/project/") and path.endswith("/overview"):
            case_id = path[len("/api/project/"):-len("/overview")].strip("/")
            self._json(overview_read(case_id))
        elif path == "/agent_snake" or path == "/agent_snake.html":
            self._file(Path(__file__).parent / "agent_snake.html", "text/html")
        elif path == "/api/agent_snake/grid":
            width = int(qs.get("width", [AGENT_SNAKE_WIDTH])[0])
            use_demo = qs.get("demo", [""])[0].lower() in ("1", "true", "yes")
            nodes, root = get_tree(use_demo)
            expanded = _read_snake_state()
            grid = build_grid(nodes, root, expanded, width)
            self._json({
                "lines": grid.lines(),
                "click_map": grid.click_map,
                "root": root.label,
                "expanded": sorted(expanded),
            })
        elif path == "/api/agent_snake/tree":
            use_demo = qs.get("demo", [""])[0].lower() in ("1", "true", "yes")
            nodes, root = get_tree(use_demo)
            out = {k: n.__dict__ for k, n in nodes.items()}
            self._json({"nodes": out, "root": root.label})
        elif path == "/agent_tui" or path == "/agent_tui.html":
            self._file(Path(__file__).parent / "agent_tui.html", "text/html")
        elif path == "/agent_chain" or path == "/agent_chain.html":
            self._file(Path(__file__).parent / "agent_chain.html", "text/html")
        elif path == "/api/agent_chain/state":
            self._json(chain_state())
        elif path == "/api/agent_chain/agents":
            self._json({"agents": list(chain_state()["agents"].values())})
        elif path == "/api/agent_tui/grid":
            width = int(qs.get("width", [AGENT_TUI_WIDTH])[0])
            use_demo = qs.get("demo", [""])[0].lower() in ("1", "true", "yes")
            self._json(get_tui_grid(use_demo=use_demo, width=width))
        elif path == "/api/agent_tui/dcc":
            self._json(dcc_snapshot())
        elif path == "/api/agent_tui/tape":
            # OURO §8 tape — the .bb session projection (rebuilt from DCC).
            recs = TAPE.all_turns()
            self._json({"records": [r.__dict__ for r in recs], "count": len(recs)})
        elif path == "/api/agent_tui/entropy":
            scope = qs.get("scope", [""])[0]
            if not scope:
                self._json({"error": "missing scope"}, 400); return
            self._json({"scope": scope, "H": ouro_H(scope), "threshold": 0.6})
        elif path == "/api/agent_tui/edit/status":
            scope = qs.get("scope", [""])[0]
            if not scope:
                self._json({"error": "missing scope"}, 400); return
            self._json(ouro_edit_status(scope))
        elif path == "/api/agent_tui/chain":
            # The <>-<>-<> chain, grown from the tape (one segment per turn).
            self._json(ouro_chain())
        elif path == "/api/agent_tui/lanes":
            # Parallel lanes grouped by agent, shared turn axis.
            self._json(ouro_lanes())
        elif path == "/api/agent_tui/turn":
            # Full piece detail: record, bodies, children, linked DCC conflict.
            tid = qs.get("id", [""])[0]
            if not tid or not tid.isdigit():
                self._json({"error": "missing/invalid id"}, 400); return
            self._json(ouro_turn_detail(int(tid)))
        elif path == "/api/agent_snake/dcc":
            # Live DCC snapshot for the TUI header + panel.
            self._json(dcc_snapshot())
        elif path == "/api/agent_snake/node_claims":
            scope = qs.get("scope", [""])[0]
            if not scope:
                self._json({"error": "missing scope"}, 400)
            else:
                self._json({"scope": scope, "claims": dcc_claims_for_scope(scope)})
        elif path == "/api/dcc/claims":
            scope = qs.get("scope", [""])[0]
            if not scope:
                self._json({"error": "missing scope"}, 400); return
            self._json(dcc_claims_for_scope(scope))
            return
        else:
            # Try serving as static file relative to this script
            static = Path(__file__).parent / path.lstrip("/")
            if static.exists() and static.is_file():
                # Guess content type
                ext = static.suffix.lower()
                ct = {
                    ".html": "text/html", ".js": "application/javascript",
                    ".css": "text/css", ".json": "application/json",
                    ".svg": "image/svg+xml", ".png": "image/png",
                }.get(ext, "application/octet-stream")
                self._file(static, ct)
            else:
                self._json({"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8") if length > 0 else ""

        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError:
            payload = {}

        if path == "/api/run":
            script = payload.get("script", "")
            args = payload.get("args", [])
            result = run_script(script, args)
            self._json(result)
            return

        if path.startswith("/api/project/") and path.endswith("/overview"):
            case_id = path[len("/api/project/"):-len("/overview")].strip("/")
            self._json(overview_write(case_id, payload.get("markdown", ""),
                                      payload.get("meta") or {"sections": {}}))
            return

        if path == "/api/template/instantiate":
            # Proxy to the shell — it owns minting, segments, the design
            # import and the AI overview pass.
            try:
                body = json.dumps(payload).encode()
                req = urllib.request.Request(
                    f"{SHELL_API}/api/template/instantiate", data=body,
                    headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=45) as r:
                    self._json(json.loads(r.read().decode("utf-8")))
            except Exception as e:
                self._json({"ok": False, "error": str(e)[:300]})
            return

        if path == "/api/project/new":
            # Add-project: mint + inject the starter template (5 prefab
            # segments + prefab OVERVIEW.md). Same shape as the shell's
            # Build scaffold.
            self._json(project_new((payload.get("name") or "").strip()))
            return

        if path == "/api/focus":
            self._json(update_focus(payload))
            return

        if path == "/api/agent_snake/expand":
            label = payload.get("label") or qs.get("label", [""])[0]
            if not label:
                self._json({"error": "missing label"}, 400)
                return
            nodes, root = get_tree()
            expanded = _read_snake_state()
            expanded = toggle(expanded, label)
            _write_snake_state(expanded)
            width = int(payload.get("width", qs.get("width", [AGENT_SNAKE_WIDTH])[0]))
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
            nodes, root = get_tree()
            expanded = _read_snake_state()
            if kind == "expand":
                if label:
                    expanded.add(label)
            elif kind == "collapse":
                expanded.discard(label)
            elif kind == "all":
                expanded = expand_all(nodes, root)
            width = int(payload.get("width", qs.get("width", [AGENT_SNAKE_WIDTH])[0]))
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

        # ── nix_chains DCC bridge (POST only) ─────────────────────────
        if path == "/api/dcc/claim":
            body = payload or {}
            kind = body.get("kind", "intent")
            scope = body.get("scope", "")
            data = body.get("data", {})
            agent = body.get("agent")
            if not scope:
                self._json({"error": "missing scope"}, 400); return
            self._json(dcc_post_claim(kind, scope, data, agent))
            return

        # ── TUI → DCC write path ────────────────────────────────────────
        # Every action here lands in the shared DCC database (append-only).
        if path == "/api/agent_snake/claim":
            kind = payload.get("kind", "intent")
            scope = payload.get("scope", "")
            body = payload.get("body", {})
            agent = payload.get("agent")
            if not scope:
                self._json({"error": "missing scope"}, 400); return
            self._json(dcc_post_claim(kind, scope, body, agent))
            return

        if path == "/api/agent_snake/open-conflict":
            scope = payload.get("scope", "")
            summary = payload.get("summary", "tri-1")
            agent = payload.get("agent")
            if not scope:
                self._json({"error": "missing scope"}, 400); return
            self._json(dcc_open_conflict(scope, summary, agent))
            return

        if path == "/api/agent_snake/reconcile":
            cid = payload.get("conflict_id") or payload.get("id")
            step = payload.get("step", "proposed")
            note = payload.get("note", "")
            agent = payload.get("agent")
            if not cid:
                self._json({"error": "missing conflict_id"}, 400); return
            self._json(dcc_reconcile(int(cid), step, note, agent))
            return

        if path == "/api/agent_snake/resolve":
            cid = payload.get("conflict_id") or payload.get("id")
            resolution = payload.get("resolution", {})
            agent = payload.get("agent")
            if not cid:
                self._json({"error": "missing conflict_id"}, 400); return
            self._json(dcc_resolve(int(cid), resolution, agent))
            return

        if path == "/api/agent_snake/register":
            agent_id = payload.get("agent_id", "")
            kind = payload.get("kind", "claude")
            who = payload.get("who_i_am", "")
            scope = payload.get("scope")
            if not agent_id or not who:
                self._json({"error": "missing agent_id or who_i_am"}, 400); return
            self._json(dcc_register(agent_id, kind, who, scope))
            return

        if path == "/api/agent_tui/block":
            block_id = payload.get("id", "")
            text = payload.get("text", [])
            if not block_id:
                self._json({"error": "missing id"}, 400); return
            tui_save_block(block_id, text)
            self._json({"ok": True, "id": block_id})
            return

        if path == "/api/agent_tui/program":
            token = payload.get("token", "")
            p = payload.get("payload", {})
            if not token:
                self._json({"error": "missing token"}, 400); return
            tui_append_program(token, p)
            self._json({"ok": True, "token": token})
            return

        # ── OURO §4 EditZone ↔ DCC contract ───────────────────────────────
        # open = DCC intent claim (soft lock); commit = propose if a tri-1 is
        # open, else apply+checkpoint; a concurrent agent edit opens a tri-1.
        if path == "/api/agent_tui/edit/open":
            scope = payload.get("scope", ""); agent = payload.get("agent", "claude-main-z21")
            zone = payload.get("zone", "PATCH")
            if not scope: self._json({"error": "missing scope"}, 400); return
            self._json(ouro_open_zone(scope, agent, zone)); return
        if path == "/api/agent_tui/edit/commit":
            scope = payload.get("scope", ""); agent = payload.get("agent", "claude-main-z21")
            body = payload.get("body", {}); zone = payload.get("zone", "PATCH")
            if not scope: self._json({"error": "missing scope"}, 400); return
            self._json(ouro_commit_zone(scope, agent, body, zone)); return
        if path == "/api/agent_tui/edit/concurrent":
            scope = payload.get("scope", ""); agent = payload.get("agent", "")
            file = payload.get("file", "")
            if not scope or not agent: self._json({"error": "missing scope/agent"}, 400); return
            self._json(ouro_concurrent_edit(scope, agent, file)); return
        # ── OURO chat — prompt an agent, grow the <>-<>-<> chain ─────────
        if path == "/api/agent_tui/prompt":
            scope = payload.get("scope", ""); message = payload.get("message", "")
            agent = payload.get("agent", "agent:ouro"); model = payload.get("model")
            route = payload.get("route", "ollama")
            if not scope or not message: self._json({"error": "missing scope/message"}, 400); return
            try:
                self._json(ouro_prompt_agent(scope, message, agent, model=model, route=route))
            except Exception as e:
                self._json({"error": str(e)}, 500); return
        if path == "/api/agent_tui/prompt_piece":
            tid = payload.get("turn_id")
            message = payload.get("message", "")
            agent = payload.get("agent", "agent:ouro"); model = payload.get("model")
            route = payload.get("route", "ollama")
            if not tid or not message: self._json({"error": "missing turn_id/message"}, 400); return
            try:
                self._json(ouro_prompt_piece(int(tid), message, agent, model=model, route=route))
            except Exception as e:
                self._json({"error": str(e)}, 500); return
        if path == "/api/agent_tui/flag":
            tid = payload.get("turn_id"); reason = payload.get("reason", "")
            agent = payload.get("agent", "human-tom")
            if not tid: self._json({"error": "missing turn_id"}, 400); return
            try:
                self._json(ouro_flag_piece(int(tid), reason, agent))
            except Exception as e:
                self._json({"error": str(e)}, 500); return
        if path == "/api/agent_tui/resolve":
            tid = payload.get("turn_id"); note = payload.get("note", "")
            agent = payload.get("agent", "human-tom")
            if not tid: self._json({"error": "missing turn_id"}, 400); return
            try:
                self._json(ouro_resolve_piece(int(tid), note, agent))
            except Exception as e:
                self._json({"error": str(e)}, 500); return
        if path == "/api/agent_tui/swarm":
            pieces = payload.get("piece_ids", []) or []
            to_agents = payload.get("to_agents", []) or []
            goal = payload.get("goal", "")
            from_agent = payload.get("from_agent", "human-tom")
            if not pieces or not to_agents or not goal:
                self._json({"error": "need piece_ids, to_agents, goal"}, 400); return
            try:
                self._json(ouro_fan_out_swarm([int(p) for p in pieces], to_agents, goal, from_agent))
            except Exception as e:
                self._json({"error": str(e)}, 500); return

        # ── agent_chain ASCII IDE ─────────────────────────────────────────
        if path == "/api/agent_chain/launch":
            glyph = payload.get("glyph", "A")[:3]
            name = payload.get("name", "").strip()
            system_prompt = payload.get("system_prompt", "").strip()
            color = payload.get("color", "#74b9ff")
            if not name or not system_prompt:
                self._json({"error": "missing name or system_prompt"}, 400); return
            self._json(chain_launch(glyph, name, system_prompt, color)); return
        if path == "/api/agent_chain/heartbeat":
            agent_id = payload.get("agent_id", "")
            if not agent_id: self._json({"error": "missing agent_id"}, 400); return
            self._json(chain_heartbeat(agent_id, payload.get("meta", {}))); return
        if path == "/api/agent_chain/block_open":
            agent_id = payload.get("agent_id", "")
            turn = payload.get("turn")
            if not agent_id: self._json({"error": "missing agent_id"}, 400); return
            self._json(chain_block_open(agent_id, turn)); return
        if path == "/api/agent_chain/block_line":
            agent_id = payload.get("agent_id", "")
            turn = payload.get("turn")
            line = payload.get("line", "")
            if not agent_id or turn is None: self._json({"error": "missing agent_id/turn"}, 400); return
            self._json(chain_block_line(agent_id, int(turn), line)); return
        if path == "/api/agent_chain/block_close":
            agent_id = payload.get("agent_id", "")
            turn = payload.get("turn")
            lines = payload.get("lines")
            if not agent_id or turn is None: self._json({"error": "missing agent_id/turn"}, 400); return
            self._json(chain_block_close(agent_id, int(turn), lines)); return
        if path == "/api/agent_chain/bang":
            agent_id = payload.get("agent_id", "")
            if not agent_id: self._json({"error": "missing agent_id"}, 400); return
            self._json(chain_bang(agent_id)); return
        if path == "/api/agent_chain/halt":
            agent_id = payload.get("agent_id", "")
            reason = payload.get("reason", "")
            if not agent_id: self._json({"error": "missing agent_id"}, 400); return
            self._json(chain_halt(agent_id, reason)); return
        if path == "/api/agent_chain/query":
            agent_id = payload.get("agent_id", "")
            turn = payload.get("turn")
            query = payload.get("query", "")
            if not agent_id or turn is None: self._json({"error": "missing agent_id/turn"}, 400); return
            self._json(chain_query(agent_id, int(turn), query)); return
        if path == "/api/agent_chain/conflict_open":
            agent_ids = payload.get("agent_ids", []) or []
            scope = payload.get("scope", "")
            file = payload.get("file", "")
            reason = payload.get("reason", "")
            offender = payload.get("offender", {})
            if len(agent_ids) < 2 or not scope or not reason:
                self._json({"error": "missing agent_ids/scope/reason"}, 400); return
            self._json(chain_conflict_open(agent_ids, scope, file, reason, offender)); return
        if path == "/api/agent_chain/conflict_chat":
            cid = payload.get("cid", "")
            from_agent = payload.get("from_agent", "")
            line = payload.get("line", "")
            if not cid or not from_agent: self._json({"error": "missing cid/from_agent"}, 400); return
            self._json(chain_conflict_chat(cid, from_agent, line)); return
        if path == "/api/agent_chain/conflict_resolve":
            cid = payload.get("cid", "")
            agreement = payload.get("agreement", "")
            from_agent = payload.get("from_agent", "")
            if not cid or not agreement: self._json({"error": "missing cid/agreement"}, 400); return
            self._json(chain_conflict_resolve(cid, agreement, from_agent)); return
        if path == "/api/agent_chain/conflicts":
            status = payload.get("status") or qs.get("status", [""])[0]
            self._json(chain_conflicts(status or None)); return

        self._json({"error": "unknown endpoint"}, 404)


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=7999)
    parser.add_argument("--bind", default="127.0.0.1")
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    print(f"ATLAS Navigator Server → http://{args.bind}:{args.port}/")
    print(f"  Dashboard: http://{args.bind}:{args.port}/index.html")
    print(f"  Scripts API: http://{args.bind}:{args.port}/api/scripts")
    print(f"  Focus API: http://{args.bind}:{args.port}/api/focus")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.shutdown()


if __name__ == "__main__":
    main()
