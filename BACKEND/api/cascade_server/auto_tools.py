"""cascade_server.auto_tools — auto-discover bin/ scripts and expose as runnable GUI cards.

Endpoints:
  GET  /api/tools              → list all bin/ scripts with metadata
  POST /api/tools/run          → run a script, cache result, return output
  POST /api/tools/feedback     → signal ✓/✗ for a tool + notes (writes to DCC claim)
  POST /api/tools/ask          → natural language "what/where/why" → cascade task
"""
from __future__ import annotations
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
BIN_DIR = ATLAS / "bin"
FEEDBACK_LOG = ATLAS / "stores" / "tool_feedback.jsonl"
FEEDBACK_LOG.parent.mkdir(parents=True, exist_ok=True)

if str(ATLAS / "bin") not in sys.path:
    sys.path.insert(0, str(ATLAS / "bin"))
import ai_cache  # noqa: E402


def _now() -> str:
    return str(int(time.time()))


def discover_tools() -> list[dict[str, Any]]:
    """Scan bin/ for executable scripts, extract header docstrings."""
    tools: list[dict] = []
    for p in sorted(BIN_DIR.iterdir()):
        if p.is_dir():
            continue
        if not os.access(str(p), os.X_OK):
            # Skip non-executable files unless they have a shebang
            try:
                with open(p, "rb") as f:
                    head = f.read(64)
                if not head.startswith(b"#!/"):
                    continue
            except Exception:
                continue
        # Extract description from first 20 lines
        desc = ""
        usage = ""
        try:
            with open(p, "r", errors="replace") as f:
                lines = []
                for i, line in enumerate(f):
                    if i >= 30:
                        break
                    lines.append(line)
            # Look for docstring or comment block
            text = "".join(lines)
            # Extract quoted docstring
            if '"""' in text:
                parts = text.split('"""')
                if len(parts) >= 3:
                    doc = parts[1].strip()
                    first_line = doc.splitlines()[0] if doc else ""
                    desc = first_line[:200]
            elif "'''" in text:
                parts = text.split("'''")
                if len(parts) >= 3:
                    doc = parts[1].strip()
                    first_line = doc.splitlines()[0] if doc else ""
                    desc = first_line[:200]
            # Look for "Usage:" line
            for line in text.splitlines():
                if "usage" in line.lower() or "usage:" in line.lower():
                    usage = line.strip().replace("Usage:", "").strip()[:120]
                    break
        except Exception:
            pass
        tools.append({
            "id": p.name,
            "name": p.name,
            "path": str(p.relative_to(ATLAS)),
            "desc": desc or "ATLAS tool",
            "usage": usage,
            "mtime": int(p.stat().st_mtime),
        })
    return tools


def run_tool(tool_id: str, args: str = "", timeout: int = 120) -> dict[str, Any]:
    """Execute a bin/ script with caching."""
    tool_path = BIN_DIR / tool_id
    if not tool_path.exists():
        return {"ok": False, "error": f"tool not found: {tool_id}"}

    cmd = f"{tool_path} {args}".strip()

    def _infer():
        try:
            result = subprocess.run(
                cmd,
                shell=True,
                cwd=str(ATLAS),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            return {
                "stdout": result.stdout[:8000],
                "stderr": result.stderr[:4000],
                "exit_code": result.returncode,
                "cmd": cmd,
            }
        except subprocess.TimeoutExpired:
            return {"stdout": "", "stderr": "timeout", "exit_code": -1, "cmd": cmd}
        except Exception as e:
            return {"stdout": "", "stderr": str(e), "exit_code": -2, "cmd": cmd}

    # Cache by tool_id + args (not by full output, that's the point of caching)
    cached = ai_cache.cached(
        workflow="tool:run",
        inputs=[tool_id, args],
        infer=lambda: json.dumps(_infer()),
        params={"timeout": timeout},
        scope="rlp-tools",
        label=f"run {tool_id}",
        kind="tool_run",
        intent=f"tool:{tool_id}",
        model="local",
    )

    try:
        payload = json.loads(cached["output"])
    except Exception:
        payload = {"stdout": cached["output"], "stderr": "", "exit_code": 0, "cmd": cmd}

    payload["ok"] = payload.get("exit_code", 1) == 0
    payload["cache_hit"] = cached["cache_hit"]
    payload["tool_id"] = tool_id
    return payload


def save_feedback(tool_id: str, status: str, notes: str = "", scope: str = "rlp-tools") -> dict[str, Any]:
    """Store feedback and best-effort DCC claim."""
    entry = {
        "ts": _now(),
        "tool_id": tool_id,
        "status": status,  # "works" | "broken" | "slow" | "unclear"
        "notes": notes,
        "scope": scope,
    }
    with open(FEEDBACK_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")

    # Best-effort DCC claim
    try:
        body = json.dumps({"tool_id": tool_id, "status": status, "notes": notes})
        subprocess.run(
            ["bin/dcc", "claim", "state", f"tool/{tool_id}", body],
            cwd=str(ATLAS),
            capture_output=True,
            timeout=10,
        )
    except Exception:
        pass

    return {"ok": True, "entry": entry}


def load_feedback(tool_id: str | None = None, limit: int = 200) -> list[dict]:
    if not FEEDBACK_LOG.exists():
        return []
    rows = []
    with open(FEEDBACK_LOG, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
                if tool_id is None or e.get("tool_id") == tool_id:
                    rows.append(e)
            except Exception:
                pass
    return rows[-limit:]
