#!/data/Projects/ATLAS/.venv/bin/python3
"""._gateway/gateway.py — highest-order local gateway for _NIXSTRING_BROWSER.

Every inbound byte to the browser project passes through this gate first.
Responsibilities:
  1. Label the source of each request.
  2. Route to the correct downstream ._ gate.
  3. Log the passage to the canonical stream.

Restored verbatim from the legacy
ARCHIVE/tmp/browser_legacy_20260726_135939/._gateway/gateway.py (2026-07-26).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STREAM = Path("/data/Projects/ATLAS/_BACKEND/._streams/streams/live")
STREAM_FILE = STREAM / "gateway_log.jsonl"


def _log(entry: dict):
    parent = STREAM_FILE.parent.resolve()
    parent.mkdir(parents=True, exist_ok=True)
    with open(STREAM_FILE, "a") as f:
        f.write(json.dumps({**entry, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}) + "\n")


def route(source: str, kind: str, payload: dict) -> dict:
    """Route a labeled request to the correct downstream gate."""
    if source == "droplet":
        downstream = ROOT / "._droplet"
    elif kind == "mcp":
        downstream = ROOT / "._mcp"
    elif kind in ("http", "ws"):
        downstream = ROOT / "._backend"
    elif kind == "device":
        downstream = ROOT / "._device"
    else:
        downstream = ROOT / "._chrome"

    result = {"source": source, "kind": kind, "downstream": str(downstream)}
    _log(result)
    return result


if __name__ == "__main__":
    print(json.dumps(route("droplet", "http", {}), indent=2))