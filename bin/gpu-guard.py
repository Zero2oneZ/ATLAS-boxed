#!/usr/bin/env python3
"""gpu-guard.py — ATLAS PreToolUse hook: the pre-GPU gate.

Wired as a Claude Code PreToolUse(Bash) hook. Before a Bash command that would LAUNCH a
GPU-consuming process runs, this asks the governor (:11430 /admit) whether there is headroom
on the right card (GPU0=diffusion reserved, GPU1=LLM). Verdict -> CC permission decision:

  allow  -> command proceeds silently
  ask    -> CC prompts the user first (tight VRAM / non-diffusion work aimed at the reserved card)
  deny   -> command is blocked with a reason (card would clog -> route to cloud or free VRAM)

Fail-open by design: read-only/governor/unload commands are never gated, and if the governor is
unreachable or anything errors, the command is ALLOWED (a GPU policy must never wedge your shell).

stdin: PreToolUse hook JSON. stdout: {"hookSpecificOutput":{...permissionDecision...}} or nothing.
"""
import json, re, sys, urllib.request

GOV = "http://127.0.0.1:11430/admit"
MODELS = "/data/Projects/ATLAS/ollama/models.jsonl"

# commands that LAUNCH GPU work (gate these)
LAUNCH = re.compile(r"\b(ollama\s+run|ollama\s+pull|ollama\s+serve|accelerate\s+launch|torchrun|"
                    r"comfyui|comfy\b|main\.py.*8188|python[0-9.]*\s+\S*train|diffusers|"
                    r"cuda_visible_devices\s*=)", re.I)
# never gate these (status / governor / unload / this machine's read-only probes)
SKIP = re.compile(r"\b(gpu\s+status|gpud|nvidia-smi|ollama\s+(ps|list|stop|show)|/api/ps|/api/tags|"
                  r"localhost:11430|127\.0\.0\.1:11430|gpu-guard)", re.I)


def allow():                       # silent allow
    sys.exit(0)

def decide(kind, reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": kind,                       # "ask" | "deny" | "allow"
        "permissionDecisionReason": reason}}))
    sys.exit(0)

def est_vram(cmd):
    m = re.search(r"ollama\s+run\s+(\S+)", cmd)
    if m:
        name = m.group(1)
        try:
            for ln in open(MODELS):
                r = json.loads(ln)
                if r.get("model") == name and not r.get("cloud"):
                    return max(1.0, float(r.get("vram_gb") or 0) or 4.0)
        except Exception:
            pass
    return None

def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        allow()
    if data.get("tool_name") != "Bash":
        allow()
    cmd = (data.get("tool_input") or {}).get("command", "") or ""
    if not cmd or SKIP.search(cmd) or not LAUNCH.search(cmd):
        allow()

    diffusion = bool(re.search(r"comfy|8188|diffus|flux|hunyuan|sdxl", cmd, re.I))
    body = {"caller": "claude-code", "intent": cmd[:120], "diffusion": diffusion}
    ev = est_vram(cmd)
    if ev: body["est_vram_gb"] = ev

    try:
        req = urllib.request.Request(GOV, json.dumps(body).encode(), {"Content-Type": "application/json"})
        r = json.loads(urllib.request.urlopen(req, timeout=4).read())
    except Exception:
        allow()                                            # governor down -> never block the shell

    v = r.get("verdict", "allow")
    free = r.get("free_gb"); need = r.get("need_gb"); card = r.get("card")
    tail = f" (GPU{card}: {free}GB free, ~{need}GB needed)" if free is not None else ""
    if v == "allow":
        allow()
    if v == "ask":
        decide("ask", f"GPU governor: {r.get('reason','tight VRAM')}.{tail} Confirm before launching, or route to cloud.")
    if v == "deny":
        decide("deny", f"GPU governor blocked this: {r.get('reason','card would clog')}.{tail} "
                       f"Free VRAM (gpu zombies / ollama stop) or use a :cloud model instead.")
    allow()


if __name__ == "__main__":
    main()
