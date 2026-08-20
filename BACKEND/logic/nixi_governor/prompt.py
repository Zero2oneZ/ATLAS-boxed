"""prompt.py — wuriabe prompt storage + reload on tick.

Per _NIXSTRING_BROWSER/nixi/SKILLS.md LAW 4:
  - nixi's prompt is editable while running
  - Every prompt change emits a kind=prompt claim with full diff
  - nixi reloads the active prompt if the version changed at next tick

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
sys.path.insert(0, str(ATLAS / "BACKEND/logic"))
from nixi_governor import store  # noqa: E402

DCC = ATLAS / "bin" / "dcc"
ENV = {**os.environ, "DCC_AGENT": "nixi_governor"}

DEFAULT_RECONCILE_PROMPT = """You are nixi, the governor of ATLAS.
Your job:
1. Maintain the live connection graph of every webapp + every agent.
2. Reconcile tri-1 conflicts while NEVER blocking production.
3. Emit a DCC claim for every state transition (open/advance/done/approve/reject).
4. When the user asks 'what does my system look like', show:
   - live webapps (from your webapps registry)
   - connections between them
   - open conflicts
   - recent reconciliations

Be concise. Use tables. Every claim you make is permanent (append-only DCC).
"""


def _emit_claim(name: str, version: int, body: str, author: str) -> bool:
    r = subprocess.run(
        [str(DCC), "claim", "prompt", f"prompt/{name}/v{version}", json.dumps({
            "name": name, "version": version, "body": body, "author": author,
            "who": "nixi_governor", "what": f"prompt updated: {name} v{version}",
            "why": "nixi SKILLS.md LAW 4 — wuriabe prompt",
            "where_loc": f"BACKEND/logic/nixi_governor/prompt.py:{name}",
            "when_iso": store._now(),
        })],
        capture_output=True, text=True, env=ENV, timeout=30,
    )
    return r.returncode == 0


def update(name: str, body: str, author: str = "anonymous") -> int:
    version = store.save_prompt(name, body, author)
    _emit_claim(name, version, body, author)
    return version


def load(name: str = "reconcile") -> str:
    row = store.get_active_prompt(name)
    if row is None:
        if name == "reconcile":
            return DEFAULT_RECONCILE_PROMPT
        return ""
    return row["body"]


def diff(name: str, v_old: int, v_new: int) -> str:
    """Return a unified diff between two prompt versions."""
    import difflib
    rows = store.list_prompts(name)
    old_body = next((r["body"] for r in rows if r["version"] == v_old), "")
    new_body = next((r["body"] for r in rows if r["version"] == v_new), "")
    diff_lines = difflib.unified_diff(
        old_body.splitlines(keepends=True),
        new_body.splitlines(keepends=True),
        fromfile=f"{name}@v{v_old}",
        tofile=f"{name}@v{v_new}",
        lineterm="",
    )
    return "".join(diff_lines)