"""dcc_bridge.py — post claims to the ATLAS DCC coordination DB from lyv hub.

Uses the canonical `bin/dcc claim` CLI so the hub never holds DCC credentials.
Claims are best-effort; failures are logged but do not block request handling.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parents[2]
DCC_BIN = ROOT / "bin" / "dcc"
DEFAULT_AGENT = "lyv_hub_pipeline"

_REGISTERED: set[str] = set()


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_agent_registered(agent_id: str, kind: str = "system", who: str = "lyv hub pipeline") -> dict:
    """Idempotently register an agent in DCC. Cached per process."""
    if agent_id in _REGISTERED:
        return {"ok": True, "cached": True, "agent_id": agent_id}
    cmd = [str(DCC_BIN), "register", agent_id, kind, who]
    try:
        result = subprocess.run(
            cmd, cwd=str(ROOT), env=os.environ.copy(), capture_output=True, text=True, timeout=15, check=False,
        )
        ok = result.returncode == 0 or "already exists" in (result.stderr + result.stdout).lower()
        if ok:
            _REGISTERED.add(agent_id)
        return {"ok": ok, "returncode": result.returncode, "stdout": result.stdout.strip(), "stderr": result.stderr.strip()}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def post_claim(
    kind: str,
    scope: str,
    payload: dict,
    agent_id: str | None = None,
) -> dict:
    """Post a DCC claim via bin/dcc claim.

    kind: identity | awareness | intent | checkpoint | state | message
    scope: DCC scope string, e.g. "lyv_hub_intake_pipeline"
    payload: JSON-serializable dict
    """
    agent_id = agent_id or os.environ.get("DCC_AGENT") or DEFAULT_AGENT
    ensure_agent_registered(agent_id, "system", f"lyv hub pipeline {agent_id}")
    env = os.environ.copy()
    env["DCC_AGENT"] = agent_id
    body = json.dumps(payload, sort_keys=True, default=str)
    cmd = [str(DCC_BIN), "claim", kind, scope, body]
    try:
        result = subprocess.run(
            cmd,
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return {
            "ok": result.returncode == 0,
            "returncode": result.returncode,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
            "agent_id": agent_id,
            "kind": kind,
            "scope": scope,
            "ts": _now(),
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": str(exc),
            "agent_id": agent_id,
            "kind": kind,
            "scope": scope,
            "ts": _now(),
        }


def checkpoint(scope: str, step: str, session_id: str, extra: dict | None = None, agent_id: str | None = None) -> dict:
    """Convenience: post a checkpoint claim."""
    payload = {"step": step, "session_id": session_id, "ts": _now()}
    if extra:
        payload.update(extra)
    return post_claim("checkpoint", scope, payload, agent_id=agent_id)


def intent(scope: str, action: str, session_id: str, details: dict | None = None, agent_id: str | None = None) -> dict:
    """Convenience: post an intent claim."""
    payload = {"action": action, "session_id": session_id, "ts": _now()}
    if details:
        payload.update(details)
    return post_claim("intent", scope, payload, agent_id=agent_id)
