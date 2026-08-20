"""cascade_drive.drive — persistent drive I/O + state machine.

Drive root: stores/cascade_drive/
All writes are append-only or atomic rename.
"""
from __future__ import annotations
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
DRIVE = ATLAS / "stores" / "cascade_drive"

for sub in ("plan", "act"):
    (DRIVE / sub).mkdir(parents=True, exist_ok=True)


def _ts() -> str:
    return str(int(time.time()))


def _task_id(prompt: str, scope: str) -> str:
    seed = f"{prompt}|{scope}|{_ts()}"
    return hashlib.sha256(seed.encode()).hexdigest()[:16]


# ── inbox ───────────────────────────────────────────────────────────────────
def inbox_append(prompt: str, scope: str) -> str:
    task_id = _task_id(prompt, scope)
    entry = {"task_id": task_id, "scope": scope, "prompt": prompt, "created_at": _ts()}
    inbox = DRIVE / "inbox.jsonl"
    with open(inbox, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return task_id


def inbox_list(limit: int = 50) -> list[dict]:
    inbox = DRIVE / "inbox.jsonl"
    if not inbox.exists():
        return []
    lines = inbox.read_text(encoding="utf-8").strip().splitlines()
    return [json.loads(line) for line in lines[-limit:]]


# ── plan ───────────────────────────────────────────────────────────────────
def plan_write(task_id: str, plan: dict) -> str:
    plan_cid = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()[:16]
    plan["plan_cid"] = plan_cid
    path = DRIVE / "plan" / f"{task_id}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)
    return plan_cid


def plan_read(task_id: str) -> dict | None:
    path = DRIVE / "plan" / f"{task_id}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


# ── act ────────────────────────────────────────────────────────────────────
def act_write(task_id: str, step_idx: int, output: dict) -> str:
    path = DRIVE / "act" / f"{task_id}_{step_idx}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    return str(path)


def act_read(task_id: str, step_idx: int) -> dict | None:
    path = DRIVE / "act" / f"{task_id}_{step_idx}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


# ── state machine ──────────────────────────────────────────────────────────
def state_transition(task_id: str, status: str, note: str = "") -> None:
    entry = {"task_id": task_id, "status": status, "ts": _ts(), "note": note}
    state = DRIVE / "state.jsonl"
    with open(state, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def state_latest(task_id: str) -> dict:
    state = DRIVE / "state.jsonl"
    if not state.exists():
        return {"task_id": task_id, "status": "unknown", "ts": "0", "note": ""}
    latest: dict = {}
    for line in state.read_text(encoding="utf-8").strip().splitlines():
        e = json.loads(line)
        if e.get("task_id") == task_id:
            latest = e
    return latest or {"task_id": task_id, "status": "unknown", "ts": "0", "note": ""}


def state_all(limit: int = 100) -> list[dict]:
    state = DRIVE / "state.jsonl"
    if not state.exists():
        return []
    lines = state.read_text(encoding="utf-8").strip().splitlines()
    # Return latest per task_id
    by_task: dict[str, dict] = {}
    for line in lines:
        e = json.loads(line)
        by_task[e["task_id"]] = e
    return sorted(by_task.values(), key=lambda x: int(x["ts"]), reverse=True)[:limit]


# ── chain (.bb program tokens) ─────────────────────────────────────────────
def chain_append(tokens: list[str]) -> None:
    chain = DRIVE / "chain.jsonl"
    with open(chain, "a", encoding="utf-8") as f:
        for tok in tokens:
            f.write(json.dumps({"tok": tok, "ts": _ts()}, ensure_ascii=False) + "\n")


def chain_read(limit: int = 200) -> list[str]:
    chain = DRIVE / "chain.jsonl"
    if not chain.exists():
        return []
    lines = chain.read_text(encoding="utf-8").strip().splitlines()
    return [json.loads(line)["tok"] for line in lines[-limit:]]


def chain_for_task(task_id: str) -> list[str]:
    """Return all tokens that mention this task_id."""
    all_toks = chain_read(limit=10000)
    in_block = False
    block: list[str] = []
    out: list[list[str]] = []
    for tok in all_toks:
        if f"task {task_id}" in tok:
            in_block = True
            block = [tok]
        elif in_block:
            block.append(tok)
            if tok == "#>":
                out.append(block)
                in_block = False
                block = []
    # flatten
    return [t for b in out for t in b]
