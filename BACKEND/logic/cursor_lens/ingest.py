"""cursor_lens.ingest — turn a screen box into structured context.

The overlay lives in the chrome renderer and can read its own DOM. For Slice 1 it
sends pre-extracted data; the backend normalizes, deduplicates, and appends it
to the cursor_lens stream. Later slices can reach into the BrowserView content
via the Electron preload bridge or screenshot OCR.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import Any

ATLAS = "/data/Projects/ATLAS"
STREAM = os.path.join(ATLAS, "streams", "cursor_lens.jsonl")


def _now() -> float:
    return time.time()


def _stream_append(rec: dict) -> None:
    try:
        os.makedirs(os.path.dirname(STREAM), exist_ok=True)
        with open(STREAM, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _cid(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def _normalize_text(text: str) -> str:
    """Collapse whitespace, strip bullets, deduplicate repeated lines."""
    lines = [re.sub(r"\s+", " ", line).strip() for line in (text or "").splitlines()]
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        if not line:
            continue
        # strip common bullet chars
        clean = re.sub(r"^[\s•·\-\*\+]+", "", line)
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return "\n".join(out)


def _normalize_dom(selector: str, html: str | None) -> dict:
    """Trim outerHTML to a reasonable snippet; keep the selector."""
    snippet = (html or "")[:2400]
    return {
        "selector": selector,
        "html_snippet": snippet,
        "length": len(html or ""),
    }


def _normalize_style(styles: dict) -> dict:
    """Keep only the style fields a human usually wants from a UI element."""
    wanted = (
        "color", "backgroundColor", "fontFamily", "fontSize", "fontWeight",
        "lineHeight", "letterSpacing", "textAlign", "borderColor",
    )
    return {k: styles.get(k) for k in wanted if styles.get(k)}


def ingest(
    mode: str,
    box: dict,
    page_url: str,
    tenant: str = "main",
    actor: str = "gui",
    text: str | None = None,
    selector: str | None = None,
    html_snippet: str | None = None,
    styles: dict | None = None,
    screenshot: str | None = None,
) -> dict:
    """Record an ingestion capture and return a normalized record.

    The overlay supplies whichever field matches the active mode:
      text   → pre-extracted text under the box
      dom    → selector + optional outerHTML snippet
      style  → computed styles map
      screenshot → path to a captured region image
    """
    rec: dict[str, Any] = {
        "ts": _now(),
        "kind": "ingest",
        "tenant": tenant,
        "actor": actor,
        "mode": mode,
        "page": page_url,
        "box": box,
        "cid": _cid(json.dumps({"mode": mode, "box": box, "page": page_url}, sort_keys=True)),
    }

    if screenshot:
        rec["screenshot"] = screenshot

    if mode == "text":
        rec["text"] = _normalize_text(text or "")
        rec["word_count"] = len(rec["text"].split())
    elif mode == "dom":
        rec["dom"] = _normalize_dom(selector or "", html_snippet)
    elif mode == "style":
        rec["style"] = _normalize_style(styles or {})
    else:
        # see / default: just record the box
        rec["note"] = "no extractor for mode"

    _stream_append(rec)
    return {"ok": True, "record": rec}


def _to_markdown(text: str, target: dict | None) -> str:
    """Best-effort markdown block from extracted text + target metadata."""
    tag = (target or {}).get("tag", "region")
    selector = ((target or {}).get("attrs") or {}).get("class", "")
    head = f"## {tag} {selector}".strip()
    return f"{head}\n\n{_normalize_text(text)}\n"


def _to_bash(text: str) -> dict:
    """Try to pull an executable-looking command from text."""
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    cmd = None
    for line in lines:
        if line.startswith(("!", "$ ", "# ", "./", "python", "bash", "curl")):
            cmd = line.lstrip("!$ ").strip()
            break
    if not cmd and lines:
        # Fallback: first line if it looks like a shell command
        first = lines[0]
        if any(c in first for c in "=|/;") and not first.startswith("http"):
            cmd = first
    return {"command": cmd or "", "candidates": lines[:5]}


def _to_mermaid(text: str) -> str:
    """Wrap extracted text as a mermaid flowchart stub."""
    lines = _normalize_text(text).splitlines()
    nodes = []
    for i, line in enumerate(lines[:12]):
        safe = re.sub(r"[^\w\s-]", "", line)[:30].strip()
        if safe:
            nodes.append(f"    n{i}[{safe}]")
    edges = []
    for i in range(len(nodes) - 1):
        edges.append(f"    n{i} --> n{i+1}")
    return "graph TD\n" + "\n".join(nodes + edges)


def _webhook_payload(text: str, target: dict | None, url: str | None) -> dict:
    """Shape region data for a generic webhook."""
    return {
        "source": "cursor_lens",
        "timestamp": _now(),
        "text": _normalize_text(text),
        "target": target,
        "page_url": url,
    }


def _to_csv(text: str) -> str:
    """Best-effort CSV from lines that look like rows."""
    lines = _normalize_text(text).splitlines()
    if not lines:
        return ""
    # If first line has commas, trust it; else wrap each line as one column.
    if "," in lines[0]:
        return "\n".join(lines)
    return "\n".join(f'"{l.replace('"', '""')}"' for l in lines)


def _to_htmx(target: dict | None) -> str:
    """HTMX snippet pointing at the captured element/region."""
    tag = (target or {}).get("tag", "div")
    selector = (target or {}).get("selector", "")
    return f'<{tag} hx-get="/api/cursor/lens/ingest" hx-vals=\'{{"selector": "{selector}"}}\'></{tag}>'


def _to_css_dict(target: dict | None, styles: dict | None) -> dict:
    """CSS dict from target + computed styles."""
    tag = (target or {}).get("tag", "div")
    selector = (target or {}).get("selector", tag)
    return {
        "selector": selector,
        "computed": _normalize_style(styles or {}),
    }


# ── NIxAssist research handlers (2026-08-03) ──

def _research_dispatch(mode: str | None, text: str | None, target: dict | None,
                       url: str | None, tenant: str) -> dict:
    """Normalize capture data for the appropriate research endpoint."""
    if not mode:
        return {"error": "no research mode specified"}
    clean_text = _normalize_text(text or "")
    handler = {
        "source": lambda: {
            "url": url or "",
            "title": (target or {}).get("label", "") or (url or "")[:80],
            "snippet": clean_text[:400],
        },
        "note": lambda: {
            "topic": (target or {}).get("label", "") or "captured note",
            "body": clean_text,
        },
        "section": lambda: {
            "label": (target or {}).get("label", "") or "captured section",
            "body": clean_text,
        },
        "snippet": lambda: {
            "label": (target or {}).get("label", "") or "code snippet",
            "language": (target or {}).get("tag", ""),
            "code": text or "",
        },
        "todo": lambda: {
            "text": clean_text[:500],
        },
        "graph": lambda: {
            "label": "captured graph",
            "body": _to_mermaid(text or ""),
        },
        "infer": lambda: {
            "label": "captured inference",
            "body": clean_text,
            "instruction": "analyze and expand this captured text",
        },
    }.get(mode)
    if handler:
        return {"mode": mode, "data": handler(), "tenant": tenant}
    return {"error": f"unknown research mode: {mode}"}


def command(
    command: str,
    box: dict,
    page_url: str,
    tenant: str = "main",
    actor: str = "gui",
    text: str | None = None,
    target: dict | None = None,
    url: str | None = None,
) -> dict:
    """Run a command-style transform on a captured region."""
    rec: dict[str, Any] = {
        "ts": _now(),
        "kind": "command",
        "tenant": tenant,
        "actor": actor,
        "command": command,
        "page": page_url,
        "box": box,
        "cid": _cid(json.dumps({"command": command, "box": box, "page": page_url}, sort_keys=True)),
    }

    if command == "markdown":
        rec["output"] = _to_markdown(text or "", target)
        rec["out_kind"] = "markdown"
    elif command == "bash":
        rec["output"] = _to_bash(text or "")
        rec["out_kind"] = "bash"
    elif command == "graph":
        rec["output"] = _to_mermaid(text or "")
        rec["out_kind"] = "mermaid"
    elif command == "webhook":
        rec["output"] = _webhook_payload(text or "", target, url)
        rec["out_kind"] = "webhook_payload"
    elif command == "output_csv":
        rec["output"] = _to_csv(text or "")
        rec["out_kind"] = "csv"
    elif command == "output_htmx":
        rec["output"] = _to_htmx(target)
        rec["out_kind"] = "htmx"
    elif command == "output_css":
        rec["output"] = _to_css_dict(target, None)
        rec["out_kind"] = "css_dict"
    elif command in ("hover_label", "pin", "box_element", "vector", "layers",
                     "monitor", "tab_new", "chat_open", "project_switch", "tray_pin",
                     "click", "database", "watch"):
        # Out-of-flow / modifier actions: record intent, execute later or route to other subsystems.
        rec["out_kind"] = "intent"
        rec["output"] = {"command": command, "target": target, "note": "queued for downstream subsystem"}
    elif command.startswith("research:"):
        # NIxAssist research dispatch (2026-08-03)
        # command format: "research:source", "research:note", etc.
        mode = command.split(":", 1)[1] if ":" in command else None
        rec["out_kind"] = f"research_{mode}" if mode else "research"
        rec["output"] = _research_dispatch(mode, text, target, url, tenant)
    elif command == "research":
        # Bare research command — mode comes from payload context
        rec["out_kind"] = "research"
        rec["output"] = {"note": "research intent recorded, no mode specified"}
    else:
        rec["note"] = f"command '{command}' not yet implemented"

    _stream_append(rec)
    return {"ok": True, "record": rec}


def latest_ingest(tenant: str = "main", mode: str | None = None) -> dict | None:
    """Return the most recent ingest record for this tenant/mode."""
    try:
        if os.path.isfile(STREAM):
            with open(STREAM, "r", encoding="utf-8", errors="replace") as f:
                for line in reversed(f.readlines()):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except Exception:
                        continue
                    if row.get("kind") != "ingest" or row.get("tenant") != tenant:
                        continue
                    if mode and row.get("mode") != mode:
                        continue
                    return row
    except Exception:
        pass
    return None
