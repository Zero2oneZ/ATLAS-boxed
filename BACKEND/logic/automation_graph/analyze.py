"""automation_graph/analyze.py — the frontier LLM separation pass.

Reads a finished recording (events + notes + the user's prompt) and produces:

  1. separation — every captured value classified LOCAL vs PROCESS:
       LOCAL   = account handles, names, emails, file picks — things that are
                 THE USER'S data and must be parameterized, never hard-coded
       PROCESS = the sites, the buttons, the form fields — the reusable shape
  2. dag        — the inferred async workflow: nodes (open_page, click, fill,
                  wait_for, submit, extract, branch) + edges, non-linear where
                  the user hopped tabs
  3. name       — a short automation name ("DMV license renewal")

The output is stored on the recording (analysis_json). Promotion into a real
automation_graph workflow is a separate, confirm-gated step (promote()).

Model: ollama locally by default (AUTOMATION_ANALYZE_MODEL, qwen3.5:14b —
big enough for structure, local so recordings never leave the box). A frontier
pass can be pointed at it later via env without changing the contract.
"""
from __future__ import annotations

import json
import os
import urllib.request

# Loaded by file location from the server (sys.path-order traps make a bare
# `import recorder` unsafe) — so resolve the sibling explicitly.
import importlib.util as _ilu
from pathlib import Path as _P

_rec_spec = _ilu.spec_from_file_location(
    "automation_graph_recorder", _P(__file__).resolve().parent / "recorder.py")
recorder = _ilu.module_from_spec(_rec_spec)
_rec_spec.loader.exec_module(recorder)

OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("AUTOMATION_ANALYZE_MODEL", "qwen3.5:latest")

SYSTEM = """You turn a raw browser automation recording into a reusable workflow.

Return ONE json object, no prose, exactly this shape:
{
  "name": "short automation name",
  "separation": {
    "local":   [{"key": "email", "example": "user's own gmail", "why": "account-specific"}],
    "process": [{"step_seq": 3, "what": "open dmv site"}]
  },
  "dag": {
    "nodes": [{"id": "n1", "kind": "open_page|click|fill|wait_for|submit|extract|branch",
               "label": "human label", "url": "...", "selector": "...",
               "param": "local-key-name when the node fills a LOCAL value"}],
    "edges": [{"from": "n1", "to": "n2", "label": "optional"}]
  },
  "async_hints": ["things that can run in parallel or out of order"]
}

Rules:
- LOCAL values are accounts, names, emails, uploads — parameterize them as {{key}} in the dag.
- PROCESS is the reusable skeleton: urls, selectors, order.
- If the user switched tabs, that is a parallel branch, not a mistake.
- Redacted values (passwords) are LOCAL by definition; you never see them.
- The user's notes are intent — they override what the raw clicks imply.
"""


def _ollama_chat(system: str, user: str, model: str | None = None) -> str:
    body = {
        "model": model or MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.2},
        "think": False,
    }
    req = urllib.request.Request(
        f"{OLLAMA}/api/chat",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=300) as r:
        resp = json.loads(r.read().decode())
    msg = resp.get("message", {})
    # reasoning models park the answer in `thinking` with `response` empty
    return (msg.get("content") or msg.get("thinking") or "").strip()


def analyze_session(session_id: str, model: str | None = None) -> dict:
    """Run the separation pass over a recording. Stores + returns the analysis."""
    bundle = recorder.session_bundle(session_id)
    if not bundle.get("ok"):
        return bundle
    if not bundle["events"]:
        return {"ok": False, "error": "no events recorded"}

    # Compact the event stream for the model: seq, kind, url host, label, value kind.
    events = []
    for e in bundle["events"]:
        events.append({
            "seq": e["seq"], "kind": e["kind"],
            "url": e.get("url"), "label": (e.get("label") or "")[:80],
            "value_kind": e.get("value_kind"),
            "value": "***" if e.get("value_redacted") else ((e.get("value") or "")[:40] or None),
        })
    user_payload = {
        "user_prompt": bundle["session"]["prompt"],
        "user_notes": [n["body"] for n in bundle["notes"]],
        "events": events,
    }
    raw = _ollama_chat(SYSTEM, json.dumps(user_payload), model)
    try:
        analysis = json.loads(raw)
    except Exception:
        # salvage: find the first { ... last }
        try:
            analysis = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        except Exception as e:
            return {"ok": False, "error": f"model returned non-json: {e}", "raw": raw[:400]}

    analysis.setdefault("name", bundle["session"]["prompt"][:60] or "untitled automation")
    analysis.setdefault("separation", {"local": [], "process": []})
    analysis.setdefault("dag", {"nodes": [], "edges": []})
    recorder.save_analysis(session_id, analysis)
    return {"ok": True, "session_id": session_id, "analysis": analysis}


def promote(session_id: str, store) -> dict:
    """Turn an analyzed recording into a real automation_graph workflow.

    `store` is automation_graph.store — passed in so this module never imports
    the sibling at module scope (sys.path-order traps).
    """
    s = recorder.get_session(session_id)
    if not s or not s.get("ok"):
        return {"ok": False, "error": "not found"}
    if s["status"] != "analyzed" or not s.get("analysis"):
        return {"ok": False, "error": "recording not analyzed yet"}

    a = s["analysis"]
    dag = a.get("dag", {})
    wf = store.create_workflow(
        name=a.get("name") or "recorded automation",
        description=f"Recorded session {session_id} · prompt: {s['prompt']}",
        owner_id=s.get("owner_id"))
    wf_id = wf["workflow_id"] if isinstance(wf, dict) else wf

    id_map = {}
    for n in dag.get("nodes", []):
        nid = store.add_node(
            wf_id,
            kind="action" if n.get("kind") not in ("trigger", "condition") else n["kind"],
            label=n.get("label") or n.get("kind") or "step",
            config={"recorded": n}, x=0, y=0)
        id_map[n.get("id")] = nid if isinstance(nid, str) else (nid.get("node_id") if isinstance(nid, dict) else None)

    for e in dag.get("edges", []):
        src, tgt = id_map.get(e.get("from")), id_map.get(e.get("to"))
        if src and tgt:
            store.add_edge(wf_id, src, tgt, label=e.get("label"))

    recorder.mark_promoted(session_id, wf_id)
    return {"ok": True, "workflow_id": wf_id, "name": a.get("name"),
            "nodes": len(id_map), "edges": len(dag.get("edges", []))}
