"""cursor_lens.lens — hover, pause, vacuum context, propose verbs.

Best-effort everywhere. Never raises; failures return {ok:False,error}.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any

ATLAS = "/data/Projects/ATLAS"
STREAM = os.path.join(ATLAS, "streams", "cursor_lens.jsonl")
SHOT_DIR = os.path.join(ATLAS, "stores", "screenshots")
PENDING: dict[str, Any] = {}  # in-memory guard against duplicate captures


def _now() -> float:
    return time.time()


def _safe_id(s: str) -> str:
    return "".join(c for c in s if c.isalnum() or c in "._-") or "x"


def _stream_append(rec: dict):
    try:
        os.makedirs(os.path.dirname(STREAM), exist_ok=True)
        with open(STREAM, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _load_infer():
    """Lazy import of the single ollama/inference gateway."""
    import sys
    p = os.path.join(ATLAS, "BACKEND", "logic", "infer_design")
    if p not in sys.path:
        sys.path.insert(0, p)
    import gateway
    return gateway


def _load_gate():
    import sys
    p = os.path.join(ATLAS, "BACKEND", "logic", "token_gate")
    if p not in sys.path:
        sys.path.insert(0, p)
    import gate
    return gate


def _load_dag():
    import sys
    p = os.path.join(ATLAS, "BACKEND", "logic", "cursor_lens")
    if p not in sys.path:
        sys.path.insert(0, p)
    import dag
    return dag


def _load_ingest():
    import sys
    p = os.path.join(ATLAS, "BACKEND", "logic", "cursor_lens")
    if p not in sys.path:
        sys.path.insert(0, p)
    import ingest
    return ingest


def _latest_screenshot() -> str | None:
    """Return path to the most recent screenshot in stores/screenshots."""
    try:
        files = [
            os.path.join(SHOT_DIR, f)
            for f in os.listdir(SHOT_DIR)
            if f.endswith(".png") and f.startswith("shot_")
        ]
        if not files:
            return None
        return max(files, key=os.path.getmtime)
    except Exception:
        return None


def _region_hash(x: int, y: int, w: int, h: int, url: str) -> str:
    return hashlib.sha256(f"{x}|{y}|{w}|{h}|{url}|{int(_now())//5}".encode()).hexdigest()[:16]


SYSTEM_PROMPT = """You are the cursor's intelligence engine. The user paused their mouse over a screen region. Describe what is there and propose ONE safe ATLAS verb from this allowlist:

!node.add {kind, label, parent_path?, case_id?}
!tree.inject {target_path, node}
!docs.update {case_id, doc, content}
!vault.table.create {table_name, schema}
!bot.mint {bot_name, persona}
!stream.patch {stream_id, system_prompt}
!agent.spawn {task, path?}
!service.ping {host, port}
!sandbox.materialize {graph_id}

Return JSON only:
{
  "verb": "...",
  "payload": {...},
  "describe": "human-readable one-liner",
  "confidence": 0.0-1.0,
  "tags": ["ui", "data", "tool", ...],
  "region_summary": "what you see in 12 words"
}

If nothing sensible can be proposed, set verb to "" and confidence 0."""


def see(x: int, y: int, w: int, h: int, page_url: str, tenant: str = "main") -> dict:
    """Capture a region and ask the model what to do there."""
    region_id = _region_hash(x, y, w, h, page_url)
    if PENDING.get(region_id):
        return {"ok": False, "error": "capture already in flight", "region_id": region_id}

    PENDING[region_id] = True
    try:
        screenshot = _latest_screenshot()
        prompt = (
            f"Cursor paused at screen region x={x} y={y} w={w} h={h} on page {page_url}.\n"
            f"Latest screenshot path: {screenshot or 'none'}\n"
            "Infer the best action and return JSON."
        )
        gateway = _load_infer()
        r = gateway.generate_json(
            prompt,
            system=SYSTEM_PROMPT,
            caller="cursor_lens",
            intent="cursor_context",
            timeout=45,
            num_predict=512,
        )
        data = r.get("data") or {}
        raw_verb = (data.get("verb") or "").strip()
        verb = raw_verb.lstrip("!") if raw_verb else ""
        rec = {
            "ts": _now(),
            "region_id": region_id,
            "tenant": tenant,
            "x": x, "y": y, "w": w, "h": h,
            "page": page_url,
            "screenshot": screenshot,
            "verb": verb,
            "payload": data.get("payload", {}),
            "describe": data.get("describe", ""),
            "confidence": data.get("confidence", 0),
            "tags": data.get("tags", []),
            "region_summary": data.get("region_summary", ""),
            "raw": r.get("raw", ""),
            "model": r.get("model", ""),
        }
        _stream_append(rec)
        return {"ok": True, "region_id": region_id, "proposal": rec}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "region_id": region_id}
    finally:
        PENDING.pop(region_id, None)


def confirm(region_id: str, actor: str = "gui") -> dict:
    """Execute the proposal for a captured region through the token_gate."""
    try:
        rec = None
        if os.path.isfile(STREAM):
            with open(STREAM, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                        if row.get("region_id") == region_id:
                            rec = row
                    except Exception:
                        continue
        if not rec:
            return {"ok": False, "error": "region not found"}
        verb = rec.get("verb")
        payload = rec.get("payload") or {}
        if not verb:
            return {"ok": False, "error": "no verb in proposal"}
        gate = _load_gate()
        result = gate.execute_direct(verb, payload, confirm=True, actor=actor)
        return {"ok": result.get("ok", False), "verb": verb, "result": result}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def act(tool_key: str, target_key: str | None, ctx: dict, actor: str = "gui") -> dict:
    """Execute the resolved tool+target action.

    ctx should contain target, box, text, url, case_id, tenant, page.
    """
    try:
        dag = _load_dag()
        resolved = dag.resolve(tool_key, target_key, ctx)
        verb = resolved.get("verb", "mouse.command")
        payload = resolved.get("payload") or {}
        tenant = payload.get("tenant") or ctx.get("tenant") or "main"
        page = ctx.get("page") or ctx.get("url") or ""

        r: dict[str, Any] = {"ok": True, "verb": verb, "resolved": resolved}

        if verb == "mouse.see":
            box = payload.get("box") or {}
            r = see(
                int(box.get("x", 0)), int(box.get("y", 0)),
                int(box.get("w", 160)), int(box.get("h", 120)),
                page, tenant=tenant,
            )
        elif verb == "mouse.ingest":
            ingest = _load_ingest()
            r = ingest.ingest(
                mode=payload.get("mode", "text"),
                box=payload.get("box") or {},
                page_url=page,
                tenant=tenant,
                actor=f"lens:{actor}",
                text=payload.get("text"),
                selector=payload.get("selector"),
                html_snippet=payload.get("html_snippet"),
                styles=payload.get("styles"),
                screenshot=payload.get("screenshot"),
            )
        elif verb == "mouse.pen":
            # Freehand strokes are recorded by the overlay and posted separately;
            # act() on a pen tool without a stroke just records an intent box.
            rec = {
                "ts": _now(),
                "kind": "pen_intent",
                "tenant": tenant,
                "actor": f"lens:{actor}",
                "tool": tool_key,
                "mode": payload.get("mode", "draw"),
                "page": page,
                "box": payload.get("box"),
                "target": payload.get("ctx_target"),
            }
            _stream_append(rec)
            r = {"ok": True, "record": rec}
        elif verb == "mouse.command":
            ingest = _load_ingest()
            r = ingest.command(
                command=payload.get("command", "markdown"),
                box=payload.get("box") or {},
                page_url=page,
                tenant=tenant,
                actor=f"lens:{actor}",
                text=payload.get("text"),
                target=payload.get("ctx_target"),
                url=payload.get("url"),
            )
        elif verb == "mouse.monitor":
            try:
                import sys
                p = os.path.join(ATLAS, "BACKEND", "logic", "cursor_lens")
                if p not in sys.path:
                    sys.path.insert(0, p)
                import monitor as _monitor
                target = payload.get("ctx_target")
                selector = target.get("selector") if target else None
                r = _monitor.watch(
                    selector=selector,
                    tenant=tenant,
                    case_id=payload.get("case_id"),
                    url=page,
                    target=target,
                )
            except Exception as e:
                r = {"ok": False, "error": f"monitor failed: {e}"}
        elif verb == "mouse.research" or verb.startswith("mouse.research_"):
            # NIxAssist research dispatch (2026-08-03)
            # New targets resolve to mouse.research_source/note/section/snippet/todo/graph/infer.
            # The legacy mouse.research tool uses payload.mode.
            # If the nixassist tool fires with no target, default to a note capture.
            if verb == "mouse.research_nixassist":
                verb = "mouse.research_note"
            if verb == "mouse.research":
                verb = f"mouse.research_{payload.get('mode', 'note')}"
            gate = _load_gate()
            research_payload = {
                "tenant": tenant,
                "project_id": payload.get("project_id") or ctx.get("project_id"),
                "case_id": payload.get("case_id") or ctx.get("case_id"),
                "text": payload.get("text") or "",
                "url": payload.get("url") or page,
                "page": page,
                "target": payload.get("ctx_target") or ctx.get("target"),
                "box": payload.get("box") or ctx.get("box") or {},
            }
            r = gate.execute_direct(verb, research_payload, confirm=True, actor=f"lens:{actor}")
        else:
            r = {"ok": False, "error": f"unknown verb: {verb}"}

        rec = {
            "ts": _now(),
            "kind": "act",
            "tenant": tenant,
            "actor": f"lens:{actor}",
            "tool": tool_key,
            "target": target_key,
            "verb": verb,
            "page": page,
            "tags": [tool_key, target_key or "no_target", verb.replace("mouse.", ""), "ui"],
            "result_ok": r.get("ok", False),
        }
        # Surface a friendly mode for capture trays and history views.
        if verb.startswith("mouse.research_"):
            rec["mode"] = verb.replace("mouse.research_", "")
        elif verb == "mouse.research" and isinstance(payload, dict):
            rec["mode"] = payload.get("mode", "note")
        _stream_append(rec)
        return r
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def shoot(region_id: str, case_id: str | None = None) -> dict:
    """Push a capture into the PenOverlay workbench as a draggable node."""
    try:
        rec = None
        if os.path.isfile(STREAM):
            with open(STREAM, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                        if row.get("region_id") == region_id:
                            rec = row
                    except Exception:
                        continue
        if not rec:
            return {"ok": False, "error": "region not found"}
        target = case_id or "lens"
        pen_path = os.path.join(ATLAS, ".cc", "scope", f"{target}_pen.json")
        try:
            state = json.load(open(pen_path)) if os.path.isfile(pen_path) else {"nodes": [], "wires": [], "strokes": []}
        except Exception:
            state = {"nodes": [], "wires": [], "strokes": []}
        node = {
            "id": f"lens_{region_id}",
            "kind": "lens",
            "label": rec.get("describe", "lens capture")[:40],
            "x": 120,
            "y": 80 + len(state.get("nodes", [])) * 70,
            "w": 200,
            "h": 70,
            "meta": rec,
        }
        state["nodes"] = state.get("nodes", []) + [node]
        os.makedirs(os.path.dirname(pen_path), exist_ok=True)
        with open(pen_path, "w", encoding="utf-8") as f:
            json.dump(state, f, default=str, ensure_ascii=False)
        return {"ok": True, "case_id": target, "node": node}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
