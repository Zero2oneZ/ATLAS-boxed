"""orch_client.py — DCC + orchestrator_loop integration for the lyv hub.

Posts claims to the DCC database and notifies the local orchestrator loop
when state changes happen in the ARCHVIZ hub.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
DEFAULT_AGENT = os.environ.get("DCC_AGENT", "claude-main-z21")


def post_claim(kind: str, scope: str, body: dict) -> dict:
    """Post a claim to DCC."""
    try:
        payload = json.dumps(body, default=str)
        r = subprocess.run(
            [str(ATLAS / "bin" / "dcc"), "claim", kind, scope, payload],
            capture_output=True, text=True, timeout=15,
        )
        return {"ok": r.returncode == 0, "stdout": r.stdout, "stderr": r.stderr, "returncode": r.returncode}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def notify_orchestrator(domain: str, loop: str = "hub") -> dict:
    """Ask orchestrator_loop to tick a domain."""
    try:
        r = subprocess.run(
            [str(ATLAS / "bin" / "orchestrator_loop"), "tick", domain, loop],
            capture_output=True, text=True, timeout=30,
        )
        return {"ok": r.returncode == 0, "stdout": r.stdout, "stderr": r.stderr}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def service_start(port: int) -> dict:
    return post_claim("service_start", "archviz_hub", {
        "agent": DEFAULT_AGENT,
        "port": port,
        "routes": ["/archviz/api/*", "/lyv/api/*"],
        "status": "active",
    })


def state_change(event: str, slug: str, meta: dict | None = None) -> dict:
    return post_claim("state_change", f"archviz_hub/{slug}", {
        "agent": DEFAULT_AGENT,
        "event": event,
        "slug": slug,
        **(meta or {}),
    })
