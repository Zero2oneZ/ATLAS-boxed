#!/usr/bin/env python3
"""collision-shadow — ATLAS multi-agent collision gate, SHADOW MODE.

PreToolUse hook (Write/Edit/NotebookEdit). It computes WHO owns the piece being edited
(from loop.jsonl target paths + live presence) and whether this write would collide with
another live agent — and LOGS that decision. It NEVER blocks: it always emits
{"continue": true}. This lets us validate the ownership/yield model against real agent
activity with ZERO risk before any enforcing version exists.

SAFETY INVARIANTS (do not weaken):
  - Outermost finally ALWAYS writes {"continue": true}. Any error, anywhere -> ALLOW.
  - Reads only. Touches nothing but its own shadow log.
  - Bounded work (tails the log) so it stays well under the hook timeout.

Decisions are appended to presence/shadow-gate.jsonl for review (NOT acted on).
"""
import sys, json, os, time

ATLAS = "/data/Projects/ATLAS"
LOOP = f"{ATLAS}/loop.jsonl"
SHADOW = f"{ATLAS}/presence/shadow-gate.jsonl"
WRITE_TOOLS = {"Write", "Edit", "NotebookEdit"}
WINDOW = 200          # consider the last N loop records as the "active" window
TAIL_BYTES = 256_000  # only read the tail of loop.jsonl (bounded, fast)


def tail_records(path, n):
    try:
        sz = os.path.getsize(path)
        with open(path, "rb") as f:
            if sz > TAIL_BYTES:
                f.seek(sz - TAIL_BYTES)
                f.readline()  # drop partial line
            lines = f.read().decode("utf8", "ignore").splitlines()
    except Exception:
        return []
    out = []
    for ln in lines[-n:]:
        try:
            out.append(json.loads(ln))
        except Exception:
            continue
    return out


def evaluate(target, me):
    """Return a shadow decision dict. Never raises (caller also guarded)."""
    recs = tail_records(LOOP, WINDOW)
    # file -> set(sessions that recently targeted it); dir -> set(sessions)
    file_owners, dir_owners = {}, {}
    for r in recs:
        s = r.get("session") or r.get("who")
        t = r.get("target") or r.get("file") or r.get("path")
        if not s or not t:
            continue
        file_owners.setdefault(t, set()).add(s)
        dir_owners.setdefault(os.path.dirname(t), set()).add(s)

    others_file = file_owners.get(target, set()) - {me}
    others_dir = dir_owners.get(os.path.dirname(target), set()) - {me}
    if others_file:
        return {"decision": "WOULD_BLOCK", "level": "file",
                "owners": sorted(others_file), "reason": "same file held by another live agent"}
    if others_dir:
        return {"decision": "WOULD_WARN", "level": "dir",
                "owners": sorted(others_dir), "reason": "same directory active by another agent"}
    return {"decision": "ALLOW", "level": "none", "owners": [], "reason": "no overlap"}


def main():
    raw = sys.stdin.read()
    inp = json.loads(raw)                       # malformed -> caught by outer try -> ALLOW
    tool = inp.get("tool_name", "")
    if tool not in WRITE_TOOLS:
        return                                  # not a write; outer emits continue:true
    ti = inp.get("tool_input", {}) or {}
    target = ti.get("file_path") or ti.get("path") or ti.get("notebook_path")
    if not target:
        return
    me = inp.get("session_id") or os.environ.get("CLAUDE_SESSION_ID") or os.environ.get("ATLAS_AGENT") or "unknown"
    d = evaluate(target, me)
    try:
        os.makedirs(os.path.dirname(SHADOW), exist_ok=True)
        with open(SHADOW, "a") as f:
            f.write(json.dumps({"ts": time.time(), "session": me, "tool": tool,
                                "target": target, **d}) + "\n")
    except Exception:
        pass                                    # logging must never break the gate


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    finally:
        # INVARIANT: always allow. Shadow mode never blocks.
        sys.stdout.write(json.dumps({"continue": True}))
