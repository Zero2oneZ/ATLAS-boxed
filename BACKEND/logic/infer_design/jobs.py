"""The one job model. Reuses design_loop's QueueStore (append-only JSONL +
sidecar status) pointed at WORKFLOWS/infer_design/queue.jsonl.

kinds: overview | section_inference | design | board_suggest | generic
"""
from __future__ import annotations

import importlib.util as _iu
from pathlib import Path
from typing import Any

from . import gateway

QUEUE_PATH = Path("/data/Projects/ATLAS/WORKFLOWS/infer_design/queue.jsonl")

# design_loop/store.py loaded by path (BACKEND/logic is not a package).
_spec = _iu.spec_from_file_location(
    "_infer_design_qstore",
    "/data/Projects/ATLAS/BACKEND/logic/design_loop/store.py")
_mod = _iu.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
QueueStore = _mod.QueueStore


def _store() -> "QueueStore":
    return QueueStore(QUEUE_PATH)


def push(kind: str, prompt: str, *, inputs: dict | None = None,
         tenant: str = "main", model: str | None = None) -> dict:
    return _store().push({"kind": kind, "prompt": prompt,
                          "inputs": inputs or {}, "tenant": tenant,
                          **({"model": model} if model else {})})


def list_jobs(status: str | None = None, kind: str | None = None,
              tenant: str | None = None) -> list[dict]:
    items = _store().list(status=status)
    if kind:
        items = [i for i in items if i.get("kind") == kind]
    if tenant:
        items = [i for i in items if i.get("tenant", "main") == tenant]
    return items


def process_one(item: dict[str, Any]) -> dict[str, Any]:
    store = _store()
    store.update(item["id"], {"status": "running", "tries": item.get("tries", 0) + 1})
    try:
        kind = item.get("kind", "generic")
        inputs = item.get("inputs") or {}
        if kind == "overview":
            from . import adapters
            text = adapters.overview_for_case(item.get("prompt", ""),
                                              tenant=item.get("tenant", "main"))
            ok, result = (text is not None), {"text": text}
        elif kind == "section_inference":
            from . import adapters
            text = adapters.section_inference(
                inputs.get("label", ""), inputs.get("body", ""),
                inputs.get("instruction", ""), inputs.get("context", ""),
                tenant=item.get("tenant", "main"))
            ok, result = (text is not None), {"text": text}
        else:  # design | board_suggest | generic → straight generate
            r = gateway.generate(item.get("prompt", ""), model=item.get("model"),
                                 caller=f"job_{kind}", intent=kind,
                                 json_mode=bool(inputs.get("json_mode")),
                                 system=inputs.get("system"),
                                 timeout=inputs.get("timeout"))
            ok, result = r["ok"], r
        if ok:
            return store.update(item["id"], {"status": "done", "result": result})
        return store.update(item["id"], {"status": "failed",
                                         "error": (result or {}).get("error", "no output")})
    except Exception as e:
        return store.update(item["id"], {"status": "failed", "error": str(e)})


def tick() -> dict[str, Any] | None:
    item = _store().next_pending()
    return process_one(item) if item else None


def run_sync(kind: str, prompt: str, *, inputs: dict | None = None,
             tenant: str = "main", model: str | None = None) -> dict:
    """Bounded inline path for small jobs the request is already waiting on.
    Runs process_one synchronously and returns {ok, result, item_id}."""
    item = push(kind, prompt, inputs=inputs, tenant=tenant, model=model)
    r = process_one(item)
    return {"ok": r.get("status") == "done", "result": r.get("result"),
            "error": r.get("error"), "item_id": item["id"]}
