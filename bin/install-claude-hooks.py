#!/usr/bin/env python3
"""Install ALL ATLAS hooks into ~/.claude/settings.json (appends — never replaces your gently hooks).

  SessionStart -> atlas hook-start   announce "I'm here" in ATLAS
  SessionStart -> chain eat          feed the assembled orchestrator loop into the session
  SessionStart -> gpu status --brief emit the GPU governor state as session context (silent if down)
  PreToolUse   -> chain coord        record the intent coordinate (NON-blocking; never waits)
  PostToolUse  -> chain append       every action appends a coordinate link to the loop
  Stop         -> atlas hook-stop    refresh heartbeat / mark idle

Idempotent. Backs up to ~/.claude/settings.json.atlas-bak before writing.
Undo: restore that backup, or delete the lines whose command starts with /data/Projects/ATLAS/bin.
"""
import json, os, shutil

P = os.path.expanduser("~/.claude/settings.json")
ATLAS = "/data/Projects/ATLAS/bin/atlas"
CHAIN = "/data/Projects/ATLAS/bin/chain"
GPU   = "/data/Projects/ATLAS/bin/gpu"

WANT = [
    ("SessionStart", f"{ATLAS} hook-start"),
    ("SessionStart", f"{CHAIN} eat"),
    ("SessionStart", f"{GPU} status --brief"),   # GPU governor state -> session additionalContext (silent if gpud down)
    ("PreToolUse",   f"{CHAIN} coord"),
    ("PostToolUse",  f"{CHAIN} append"),
    ("Stop",         f"{ATLAS} hook-stop"),
]

d = json.load(open(P))
shutil.copy(P, P + ".atlas-bak")
hooks = d.setdefault("hooks", {})

for event, cmd in WANT:
    groups = hooks.setdefault(event, [{"matcher": "", "hooks": []}])
    g = groups[0]; g.setdefault("hooks", [])
    if any(h.get("command") == cmd for h in g["hooks"]):
        print(f"{event:14} already · {cmd}")
    else:
        g["hooks"].append({"type": "command", "command": cmd, "timeout": 4000})
        print(f"{event:14} ADDED    · {cmd}")

json.dump(d, open(P, "w"), indent=1)
json.load(open(P))  # validate
print("\nok · settings.json valid · backup at", P + ".atlas-bak")
print("Open a NEW claude session anywhere — it will auto-eat that dir's chain,")
print("auto-append every action, and take turns on shared files. `chain show` to watch it.")
