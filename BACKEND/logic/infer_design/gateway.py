"""The one ollama gateway. Never raises — failures come back as {ok:False,...}.

Model resolution order:
  explicit model → INFER_DESIGN_MODEL_<CALLER> → INFER_DESIGN_MODEL → qwen3.5:0.8b
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import time
import urllib.request
import urllib.error

ATLAS = "/data/Projects/ATLAS"
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
GOVERNOR = "http://127.0.0.1:11430/route"
DEFAULT_MODEL = "qwen3.5:0.8b"
DRY_RUN = os.environ.get("INFER_DESIGN_DRY_RUN", "").lower() in ("1", "true", "yes")


def _global_active_model() -> str | None:
    """The system-wide switch: atoms/models.json `active` (the shelf picker /
    POST /api/model writes it). One flip moves the whole platform."""
    try:
        with open(f"{ATLAS}/atoms/models.json", "r", encoding="utf-8") as f:
            d = json.load(f)
        return d.get("active") or None
    except Exception:
        return None


def resolve_model(model: str | None, caller: str) -> str:
    if model:
        chosen = model
    else:
        env = os.environ.get(f"INFER_DESIGN_MODEL_{caller.upper().replace('-', '_')}")
        chosen = env or os.environ.get("INFER_DESIGN_MODEL") or _global_active_model() or DEFAULT_MODEL
    # LAW: cursor_lens and vision may never use :cloud models — screen content
    # must not leave the box. Fallback to local default, log refusal.
    if ":cloud" in chosen and caller in ("cursor_lens", "vision"):
        try:
            with open(f"{ATLAS}/dataset/ollama/cloud_refusal.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                      "caller": caller, "requested": chosen,
                                      "fallback": DEFAULT_MODEL, "reason": "screen-content-local-only"}) + "\n")
        except Exception:
            pass
        return DEFAULT_MODEL
    return chosen


def _log(model, prompt, output, caller="", served_by="daemon"):
    """Live capture, same shape/location as server.py ollama_log. Best-effort."""
    try:
        if not output:
            return
        os.makedirs(f"{ATLAS}/dataset/ollama", exist_ok=True)
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        safe = "".join(ch for ch in (model or "ollama") if ch.isalnum() or ch in "-_.") or "ollama"
        lbl = hashlib.sha256(f"ollama|{model}|{caller}".encode()).hexdigest()[:10]
        rec = {"label": "ollama-task", "src": "live", "model": model or "(unknown)",
               "provider": "ollama", "served_by": served_by, "caller": caller,
               "task": (prompt.strip().splitlines() or [""])[0][:200], "goal": "",
               "reasoning": "", "chain_label": lbl,
               "prompt": prompt[:8000], "output": output[:8000], "ts": ts}
        with open(f"{ATLAS}/dataset/ollama/live-{safe}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def generate(prompt: str, *, model: str | None = None, caller: str = "infer_design",
             intent: str = "generic", system: str | None = None, json_mode: bool = False,
             think: bool = False, timeout: int | None = None,
             temperature: float = 0.4, num_predict: int = 2048) -> dict:
    """→ {ok, text, model, served_by, elapsed_ms, error?}. Never raises."""
    model = resolve_model(model, caller)
    t0 = time.time()
    if DRY_RUN:
        return {"ok": True, "text": f"[dry-run:{caller}] model would answer here",
                "model": model, "served_by": "dry-run", "elapsed_ms": 0}

    # Optional governor-first for plain calls (no system/json/think needed).
    if (os.environ.get("INFER_DESIGN_GOVERNOR", "").lower() in ("1", "true", "yes")
            and not system and not json_mode):
        try:
            body = json.dumps({"caller": caller, "intent": intent, "prompt": prompt,
                               "model": model, "io_sig": "TEXT->TEXT", "local": True,
                               "images": [], "max_tokens": num_predict, "stream": False}).encode()
            req = urllib.request.Request(GOVERNOR, data=body,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout or 120) as r:
                d = json.load(r)
            if d.get("ok"):
                text = (d.get("response") or "").strip()
                served = d.get("model") or model
                _log(served, prompt, text, caller=caller, served_by="governor")
                return {"ok": True, "text": text, "model": served,
                        "served_by": "governor",
                        "elapsed_ms": int((time.time() - t0) * 1000)}
        except Exception:
            pass  # governor down/refused → direct daemon, never hard-break

    payload = {"model": model, "prompt": prompt, "stream": False,
               "options": {"temperature": temperature, "num_predict": num_predict}}
    if system:
        payload["system"] = system
    if json_mode:
        payload["format"] = "json"
    if not think:
        payload["think"] = False
    try:
        req = urllib.request.Request(f"{OLLAMA_URL}/api/generate",
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout or 120) as r:
            d = json.load(r)
        # reasoning models may leave response empty and put the answer in thinking
        text = (d.get("response") or d.get("thinking") or "").strip()
        _log(model, prompt, text, caller=caller, served_by="daemon")
        return {"ok": bool(text), "text": text, "model": model,
                "served_by": "daemon", "elapsed_ms": int((time.time() - t0) * 1000),
                **({} if text else {"error": "empty response"})}
    except urllib.error.URLError as e:
        return {"ok": False, "text": "", "model": model, "served_by": "daemon",
                "elapsed_ms": int((time.time() - t0) * 1000),
                "error": f"ollama unreachable: {e.reason}"}
    except Exception as e:
        return {"ok": False, "text": "", "model": model, "served_by": "daemon",
                "elapsed_ms": int((time.time() - t0) * 1000), "error": str(e)}


_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*\}|\[.*\])\s*```", re.S)


def generate_json(prompt: str, **kw) -> dict:
    """generate(json_mode=True) + tolerant parse. → {ok, data, raw, error?}"""
    kw["json_mode"] = True
    r = generate(prompt, **kw)
    if not r.get("ok"):
        return {"ok": False, "data": None, "raw": r.get("text", ""),
                "error": r.get("error", "generate failed")}
    raw = r["text"]
    for candidate in (raw, *(_FENCE_RE.findall(raw))):
        try:
            return {"ok": True, "data": json.loads(candidate), "raw": raw,
                    "model": r["model"], "served_by": r["served_by"]}
        except Exception:
            continue
    # last resort: first { to last }
    try:
        return {"ok": True, "data": json.loads(raw[raw.index("{"):raw.rindex("}") + 1]),
                "raw": raw, "model": r["model"], "served_by": r["served_by"]}
    except Exception:
        return {"ok": False, "data": None, "raw": raw, "error": "unparseable JSON"}
