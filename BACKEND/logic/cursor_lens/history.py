"""cursor_lens.history — simple accessors for the capture stream."""
from __future__ import annotations

import json
import os
from typing import Any

ATLAS = "/data/Projects/ATLAS"
STREAM = os.path.join(ATLAS, "streams", "cursor_lens.jsonl")


def _iter_stream(tenant: str | None = None):
    if not os.path.isfile(STREAM):
        return []
    rows = []
    try:
        with open(STREAM, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if tenant and row.get("tenant") != tenant:
                    continue
                rows.append(row)
    except Exception:
        pass
    return rows


def recent(limit: int = 30, tenant: str | None = None) -> list[dict]:
    return _iter_stream(tenant)[-limit:][::-1]


def by_tag(tag: str, limit: int = 20, tenant: str | None = None) -> list[dict]:
    rows = [r for r in _iter_stream(tenant) if tag in (r.get("tags") or [])]
    return rows[-limit:][::-1]


def clusters(tenant: str | None = None) -> dict[str, Any]:
    """Group recent captures by primary tag and page; also expose common axes."""
    rows = _iter_stream(tenant)
    groups: dict[str, list[dict]] = {}
    by_label: dict[str, list[dict]] = {}
    by_page: dict[str, list[dict]] = {}
    by_verb: dict[str, list[dict]] = {}
    _bad_substrings = ("no screenshot", "insufficient visual", "insufficient context", "no actionable", "no identifiable", "unable to", "i cannot", "no visual context", "no visual information", "coordinates are", "negative y", "screen region is above", "off-screen", "offscreen", "no clear actionable", "cannot determine", "cannot analyze", "no sensible action", "no ui element", "no valid screen region", "no visible ui", "above viewport", "off-screen above", "coordinates y=", "region is above", "region is off-screen")

    for r in rows:
        tags = r.get("tags") or ["misc"]
        key = f"{tags[0]}:{r.get('page','unknown')}"
        groups.setdefault(key, []).append(r)

        # derive a meaningful label; avoid vision-failure placeholders.
        label = ""
        if r.get("tool"):
            label = f"{r.get('tool')}→{r.get('target') or 'target'}"
        elif r.get("verb"):
            label = r.get("verb")
        elif r.get("describe"):
            raw = r.get("describe")
            if not any(b in raw.lower() for b in _bad_substrings):
                label = raw
        if not label:
            label = tags[0]
        by_label.setdefault(label, []).append(r)

        host = (r.get("page") or "").replace("https://", "").replace("http://", "").split("/")[0] or "unknown"
        by_page.setdefault(host, []).append(r)
        verb = r.get("verb") or r.get("tool") or tags[0]
        by_verb.setdefault(verb, []).append(r)

    today = rows[-20:][::-1] if rows else []
    return {
        "count": len(rows),
        "groups": {
            k: {"count": len(v), "last": v[-1], "items": v[-10:][::-1]}
            for k, v in groups.items()
        },
        "today": today,
        "by_label": {
            k: {"count": len(v), "items": v[-4:][::-1]}
            for k, v in sorted(by_label.items(), key=lambda x: -len(x[1]))[:12]
        },
        "by_page": {
            k: {"count": len(v), "items": v[-4:][::-1]}
            for k, v in sorted(by_page.items(), key=lambda x: -len(x[1]))[:12]
        },
        "by_verb": {
            k: {"count": len(v), "items": v[-4:][::-1]}
            for k, v in sorted(by_verb.items(), key=lambda x: -len(x[1]))[:12]
        },
    }
