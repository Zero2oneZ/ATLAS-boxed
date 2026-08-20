"""chain.py — runtime trace token emitter + jurisdiction scorer.

The CHAIN primitive from _NIXSTRING_BROWSER/nixi/SKILLS.md LAW 6 (new).
Each token = `{seq, ts, symbol, code_output, change_magnitude,
jurisdiction_score, session, agent_id, parent_seq}`.

This module:
  - emit_token() — append to stores/chain/program.jsonl + emit DCC claim
  - compute_jurisdiction() — apply the decay formula
  - parse_token() — round-trip the jsonl format

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
CHAIN_DIR = ATLAS / "stores" / "chain"
PROGRAM_JSONL = CHAIN_DIR / "program.jsonl"

DCC = ATLAS / "bin" / "dcc"
ENV = {**os.environ, "DCC_AGENT": "nixi_chain_builder"}


# Symbol lane vocabulary (mirrors agent_tui.html glyphs)
SYMBOLS = (
    "file_change", "fork", "label", "prompt", "agent",
    "task", "context", "confusion", "synthesis",
    "agreement", "response", "user", "defcon",
)


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ensure_chain_dir() -> None:
    CHAIN_DIR.mkdir(parents=True, exist_ok=True)


def _next_seq() -> int:
    _ensure_chain_dir()
    if not PROGRAM_JSONL.exists():
        return 1
    last = 0
    with PROGRAM_JSONL.open("rb") as f:
        # tail efficient-ish: read last 4 KiB and find last seq
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - 4096))
        for line in reversed(f.read().decode("utf-8", errors="ignore").splitlines()):
            if not line.strip():
                continue
            try:
                tok = json.loads(line)
                last = int(tok.get("seq", 0))
                break
            except json.JSONDecodeError:
                continue
    return last + 1


def compute_jurisdiction(steps: int, edit_count: int, change_magnitude: float) -> float:
    """Apply the decay formula.

    jurisdiction = 0.99 / (1 + steps * edit_count * change_magnitude)

    Per spec: max is 0.99 (never 1.0). Decay grows with steps × edits × change.
    """
    if change_magnitude < 1.0:
        change_magnitude = 1.0
    return round(0.99 / (1.0 + steps * edit_count * change_magnitude), 4)


def emit_token(symbol: str, code_output: str, change_magnitude: float = 1.0,
               session: str = "", agent_id: str = "nixi_chain",
               parent_seq: int | None = None,
               steps: int = 1, edit_count: int = 1,
               extra: dict | None = None) -> dict:
    """Append a token to the program.jsonl + emit DCC kind=chain_token claim.

    Returns the token dict.
    """
    if symbol not in SYMBOLS:
        raise ValueError(f"unknown symbol {symbol!r}; valid: {SYMBOLS}")
    seq = _next_seq()
    ts = _now()
    jurisdiction = compute_jurisdiction(steps, edit_count, change_magnitude)
    token = {
        "seq": seq,
        "ts": ts,
        "symbol": symbol,
        "code_output": code_output,
        "change_magnitude": change_magnitude,
        "jurisdiction_score": jurisdiction,
        "session": session,
        "agent_id": agent_id,
        "parent_seq": parent_seq,
        "steps": steps,
        "edit_count": edit_count,
    }
    if extra:
        token["extra"] = extra
    _ensure_chain_dir()
    with PROGRAM_JSONL.open("a") as f:
        f.write(json.dumps(token, sort_keys=True) + "\n")
    # Emit DCC claim
    body = {
        "seq": seq, "symbol": symbol, "code_output": code_output,
        "change_magnitude": change_magnitude,
        "jurisdiction_score": jurisdiction,
        "session": session, "agent_id": agent_id, "parent_seq": parent_seq,
        "steps": steps, "edit_count": edit_count,
        "who": agent_id,
        "what": f"chain_token #{seq} ({symbol})",
        "why": "nixi SKILLS.md LAW 6 — runtime trace",
        "where_loc": code_output,
        "when_iso": ts,
    }
    if extra:
        body["extra"] = extra
    try:
        subprocess.run(
            [str(DCC), "claim", "chain_token", f"chain/{seq}", json.dumps(body)],
            capture_output=True, text=True, env=ENV, timeout=15,
        )
    except subprocess.TimeoutExpired:
        pass
    return token


def parse_token(line: str) -> dict | None:
    try:
        return json.loads(line)
    except json.JSONDecodeError:
        return None


def tail(n: int = 50) -> list[dict]:
    if not PROGRAM_JSONL.exists():
        return []
    out: list[dict] = []
    with PROGRAM_JSONL.open("rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - 64 * 1024))
        for line in f.read().decode("utf-8", errors="ignore").splitlines():
            tok = parse_token(line)
            if tok is not None:
                out.append(tok)
    return out[-n:]


def count_tokens() -> int:
    if not PROGRAM_JSONL.exists():
        return 0
    n = 0
    with PROGRAM_JSONL.open("rb") as f:
        for line in f:
            if line.strip():
                n += 1
    return n


def content_hash() -> str:
    if not PROGRAM_JSONL.exists():
        return ""
    h = hashlib.blake2b(digest_size=16)
    with PROGRAM_JSONL.open("rb") as f:
        for line in f:
            h.update(line.strip())
    return h.hexdigest()