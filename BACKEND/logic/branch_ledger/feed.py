"""feed — session lifecycle events land in the GUI chat feed.

The macro chat is the chat AND action manager. A child session opening, closing,
or routing is an action, so it belongs in that feed alongside what the human
typed — otherwise the human watches a chat while the system does work somewhere
they cannot see.

Writes the same shape the GUI already reads: one {"role","text"} JSON object per
line in chats/<id>.jsonl. No new surface, no new store, no polling contract to
agree on. app.jsx renders it the moment it is written.

Deliberately terse. These lines sit between human turns, so they are one line
each with the step id first — the id is the handle for every other tool here
(`spawn.py capsule <step>`, `verify.py anchors`, `/api/sessions`).
"""

import json
import os
import time

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
MACRO_CHAT = os.environ.get("ATLAS_MACRO_CHAT", "studio")


def _chat_path(chat_id):
    safe = "".join(ch for ch in (chat_id or "") if ch.isalnum() or ch in "-_") or MACRO_CHAT
    return os.path.join(ATLAS, "chats", safe + ".jsonl")


def post(text, chat_id=None, role="assistant"):
    """Append one line to the GUI feed. Never raises — a feed write must not
    break the lifecycle it is reporting on."""
    try:
        p = _chat_path(chat_id or MACRO_CHAT)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a") as fh:
            fh.write(json.dumps({"role": role, "text": text}) + "\n")
        return p
    except Exception:
        return None


def session_opened(step_id, scope, directive, cwd=None, chat_id=None):
    lines = [f"▶ session [{step_id}] opened · {scope}",
             f"   directive: {directive}"]
    if cwd:
        lines.append(f"   cd {cwd} && claude")
    lines.append(f"   close with: spawn.py capsule {step_id} <git-ref|artifact>")
    return post("\n".join(lines), chat_id)


def session_closed(step_id, scope, summary, evidence=None, next_juris=None,
                   route_ok=None, chat_id=None):
    ev = ""
    if isinstance(evidence, dict):
        ev = f" · {evidence.get('kind')}:{(evidence.get('ref') or evidence.get('cid') or '')[:12]}"
    elif evidence:
        ev = f" · {str(evidence)[:24]}"
    lines = [f"■ session [{step_id}] closed · {scope}{ev}",
             f"   {summary}"]
    if next_juris:
        if route_ok is False:
            lines.append(f"   ⚠ route → {next_juris} BLOCKED (not a jurisdiction)")
        else:
            lines.append(f"   → next: {next_juris}")
    return post("\n".join(lines), chat_id)


def session_blocked(step_id, reason, chat_id=None):
    return post(f"⚠ session [{step_id}] refused · {reason}", chat_id)


def tail(chat_id=None, n=12):
    p = _chat_path(chat_id or MACRO_CHAT)
    if not os.path.isfile(p):
        return []
    out = []
    for line in open(p, encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out[-n:]


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tail"
    if cmd == "tail":
        for r in tail(n=int(sys.argv[2]) if len(sys.argv) > 2 else 10):
            t = (r.get("text") or "").replace("\n", " ⏎ ")
            print(f"  [{r.get('role','?'):<9}] {t[:118]}")
    elif cmd == "post":
        print(post(sys.argv[2]))
