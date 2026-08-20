#!/usr/bin/env python3
"""Wave 4 agent 03/30 — backfill 100 qwen2.5vl:3b glimpse labels."""
import base64
import json
import os
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone

LABELS = "/data/Projects/ATLAS/assets/labels"
CAS = "/data/Projects/ATLAS/assets/cas"
MODEL = "qwen2.5vl:3b"
PROMPT = "Describe this asset in 2-3 sentences. Note category, subject, style, and any salient objects/composition. Be concise."
OLLAMA = "http://localhost:11434/api/generate"
TARGETS = "/tmp/glimpse_targets.txt"
AGENT = "wave4_agent_03_30"

with open(TARGETS) as f:
    cids = [c.strip() for c in f if c.strip()]

ok = 0
err = 0
errs = []
for i, cid in enumerate(cids, 1):
    out = os.path.join(LABELS, f"{cid}.glimpse.json")
    img = os.path.join(CAS, f"{cid}.png")
    if os.path.exists(out):
        continue
    if not os.path.exists(img):
        err += 1
        errs.append(f"MISS_IMG {cid}")
        continue
    with open(img, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    payload = {
        "model": MODEL,
        "prompt": PROMPT,
        "images": [b64],
        "stream": False,
        "options": {"num_predict": 150, "temperature": 0.2},
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        OLLAMA, data=data, headers={"Content-Type": "application/json"}
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            body = r.read()
        ms = int((time.time() - t0) * 1000)
        resp = json.loads(body)
        text = (resp.get("response") or "").strip()
        if not text:
            err += 1
            errs.append(f"EMPTY {cid}")
            print(f"[{i}/100] EMPTY {cid} ms={ms}", flush=True)
            continue
        rec = {
            "cid": cid,
            "model": MODEL,
            "ms": ms,
            "path": img,
            "prompt": PROMPT,
            "response": text,
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "agent": AGENT,
        }
        with open(out, "w") as f:
            json.dump(rec, f, indent=2)
        ok += 1
        print(f"[{i}/100] OK {cid} ms={ms} len={len(text)}", flush=True)
    except Exception as e:
        err += 1
        errs.append(f"ERR {cid} {type(e).__name__}: {e}")
        print(f"[{i}/100] ERR {cid} {type(e).__name__}: {e}", flush=True)

print(f"DONE ok={ok} err={err}", flush=True)
if errs:
    print("ERRORS:", flush=True)
    for e in errs[:20]:
        print(f"  {e}", flush=True)
