"""cascade_drive.ollama_client — thin Ollama HTTP client.

No external packages. urllib + json only.
Reuses env OLLAMA_URL (default http://localhost:11434).
Supports both /api/generate and /api/chat.
"""
from __future__ import annotations
import json
import os
import urllib.request
import urllib.error
from typing import Any

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")


def _post(endpoint: str, payload: dict, timeout: int = 300) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA_URL}{endpoint}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"HTTP {e.code}: {e.read().decode()[:200]}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def generate(prompt: str, model: str, *, system: str | None = None,
             temperature: float = 0.3, num_predict: int = 4096,
             num_ctx: int = 8192, format: str | None = None) -> dict:
    """Call /api/generate. Returns dict with at least {response, done, error?}."""
    payload: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": temperature, "num_predict": num_predict, "num_ctx": num_ctx},
    }
    if system:
        payload["system"] = system
    if format:
        payload["format"] = format
    r = _post("/api/generate", payload, timeout=600)
    if r.get("done"):
        return {"response": r.get("response", ""), "done": True,
                "eval_count": r.get("eval_count"), "model": model}
    return {"response": "", "done": False, "error": r.get("error", str(r))}


def chat(messages: list[dict], model: str, *, temperature: float = 0.3,
         num_predict: int = 4096) -> dict:
    """Call /api/chat. messages = [{role, content}]."""
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": temperature, "num_predict": num_predict},
    }
    r = _post("/api/chat", payload, timeout=600)
    msg = r.get("message", {})
    if msg:
        return {"response": msg.get("content", ""), "done": True,
                "eval_count": r.get("eval_count"), "model": model}
    return {"response": "", "done": False, "error": r.get("error", str(r))}
