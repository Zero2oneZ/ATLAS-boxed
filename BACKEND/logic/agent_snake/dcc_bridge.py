"""DCC bridge for agent_snake — the TUI ↔ DCC write path.

A thin wrapper over `bin/dcc` so the agent_snake map (and any other TUI) can
read live DCC state and post claims / open tri-1 conflicts / reconcile them,
landing every action in the shared DCC database. This is the "communication"
between the game TUI and the agentic management of the DCC.
"""
from __future__ import annotations

import json
import os
import subprocess
from typing import Any

ATLAS = "/data/Projects/ATLAS"
DCC = f"{ATLAS}/bin/dcc"


def _run(args: list[str], timeout: int = 30, env: dict | None = None) -> tuple[int, str]:
    env = env if env is not None else dict(os.environ)
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as e:
        return 1, str(e)


def _dcc_json(args: list[str]) -> list | dict:
    """Run `bin/dcc <args...> --json` and parse the JSON blob. Returns [] for
    list-shaped endpoints, {} for status, on failure."""
    rc, out = _run([DCC, *args, "--json"])
    if rc != 0 or not out.strip():
        return {} if "status" in args else []
    try:
        return json.loads(out)
    except Exception:
        return {} if "status" in args else []


def snapshot() -> dict[str, Any]:
    """Live DCC state for the TUI header / panel."""
    rc, out = _run([DCC, "status", "--json"])
    if rc != 0 or not out.strip():
        return {"online": False, "error": out.strip()[:200] or "dcc unreachable"}
    try:
        data = json.loads(out)
        data["online"] = True
        return data
    except Exception as e:
        return {"online": False, "error": str(e)}


def claims_for_scope(scope: str) -> list[dict]:
    """All claims touching a scope (the node's DCC history)."""
    all_claims = []
    rc, out = _run([DCC, "claims", "--json"])
    if rc == 0 and out.strip():
        try:
            all_claims = json.loads(out)
        except Exception:
            pass
    return [c for c in all_claims if c.get("scope") == scope]


def post_claim(kind: str, scope: str, body: dict | str, agent: str | None = None) -> dict:
    args = [DCC, "claim", kind, scope]
    body_str = body if isinstance(body, str) else json.dumps(body)
    args.append(body_str)
    env = dict(os.environ)
    if agent:
        env["DCC_AGENT"] = agent
    rc, out = _run(args, env=env)
    return {"ok": rc == 0, "returncode": rc, "output": out.strip()[-400:]}


def open_conflict(scope: str, summary: str, agent: str | None = None) -> dict:
    env = dict(os.environ)
    if agent:
        env["DCC_AGENT"] = agent
    r = subprocess.run([DCC, "open-conflict", scope, summary],
                      capture_output=True, text=True, timeout=30, env=env)
    return {"ok": r.returncode == 0, "returncode": r.returncode, "output": (r.stdout + r.stderr).strip()[-400:]}


def reconcile(conflict_id: int, step: str, note: str, agent: str | None = None) -> dict:
    env = dict(os.environ)
    if agent:
        env["DCC_AGENT"] = agent
    r = subprocess.run([DCC, "reconcile", str(conflict_id), step, note],
                      capture_output=True, text=True, timeout=30, env=env)
    return {"ok": r.returncode == 0, "returncode": r.returncode, "output": (r.stdout + r.stderr).strip()[-400:]}


def register(agent_id: str, kind: str, who_i_am: str, scope: str | None = None) -> dict:
    env = dict(os.environ)
    if scope:
        env["DCC_SCOPE"] = scope
    r = subprocess.run([DCC, "register", agent_id, kind, who_i_am],
                      capture_output=True, text=True, timeout=30, env=env)
    return {"ok": r.returncode == 0, "returncode": r.returncode, "output": (r.stdout + r.stderr).strip()[-400:]}


def resolve(conflict_id: int, resolution: dict | str, agent: str | None = None) -> dict:
    env = dict(os.environ)
    if agent:
        env["DCC_AGENT"] = agent
    res_str = resolution if isinstance(resolution, str) else json.dumps(resolution)
    r = subprocess.run([DCC, "resolve", str(conflict_id), res_str],
                      capture_output=True, text=True, timeout=30, env=env)
    return {"ok": r.returncode == 0, "returncode": r.returncode, "output": (r.stdout + r.stderr).strip()[-400:]}


def message(to: str | None, subject: str, body: str, agent: str | None = None) -> dict:
    """Post a DCC message. `to=None` (or '-') broadcasts to all agents."""
    env = dict(os.environ)
    if agent:
        env["DCC_AGENT"] = agent
    to_arg = to if to else "-"
    payload = f"{subject}: {body}"
    r = subprocess.run([DCC, "message", to_arg, payload],
                      capture_output=True, text=True, timeout=30, env=env)
    return {"ok": r.returncode == 0, "returncode": r.returncode, "output": (r.stdout + r.stderr).strip()[-400:]}