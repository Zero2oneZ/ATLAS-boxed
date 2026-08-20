"""cursor_lens.collector — passive ingestion engine for the Power Glove.

The model sits there awaiting smart action. It doesn't need prompts — it reads
the environment. When alt-hold activates the Power Glove, the collector:

  1. Reads DOM stack samples from session frames (already flowing every 250ms)
  2. Extracts structured data: color palette, font stack, design tokens, text
  3. Compares against cached collections (cursor_lens_clusters.json)
  4. Builds a "context chain" — accumulated understanding of what the user is
     working on
  5. Emits collection events when new patterns are detected

The key insight: we don't ask the model "what do you see?" — we extract
structured data from the DOM (free), then ask the model "given this accumulated
context, what workflow would help?" That's the smart action the model awaits.
"""
from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from typing import Any

ATLAS = "/data/Projects/ATLAS"
SESSION_STREAM = os.path.join(ATLAS, "streams", "cursor_lens_session.jsonl")
CAPTURE_STREAM = os.path.join(ATLAS, "streams", "cursor_lens.jsonl")
CLUSTER_STORE = os.path.join(ATLAS, "stores", "cursor_lens_clusters.json")
CONTEXT_STORE = os.path.join(ATLAS, "stores", "cursor_lens_context.json")

# How many recent session frames to analyze per collection pass.
FRAME_WINDOW = 60

# Known CSS framework class prefixes for design system detection.
FRAMEWORK_SIGNATURES = {
    "tailwind": re.compile(r"\b(bg-|text-|p-[0-9]|m-[0-9]|flex|grid|rounded|shadow|border-)"),
    "bootstrap": re.compile(r"\b(container|row|col-(md|lg|sm|xs)-[0-9]|btn-(primary|secondary|danger)|navbar|card)\b"),
    "material": re.compile(r"\b(mdc-|mat-|md-|mdc-typography|mdc-button|mdc-card)\b"),
    "chakra": re.compile(r"\b(css-[a-z0-9]+|chakra-[a-z]+)\b"),
    "custom": re.compile(r"\b([a-z]+-[a-z0-9]+)\b"),  # catch-all for custom utility classes
}


def _now() -> float:
    return time.time()


def _load_jsonl(path: str, limit: int = 200) -> list[dict]:
    """Load the last `limit` records from a JSONL stream."""
    rows: list[dict] = []
    try:
        if not os.path.isfile(path):
            return rows
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        for line in lines[-limit:]:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
    except Exception:
        pass
    return rows


def _extract_colors(stack: list[dict]) -> dict[str, Any]:
    """Extract color palette from DOM stack computed styles."""
    colors: Counter = Counter()
    bg_colors: Counter = Counter()
    for item in (stack or [])[-20:]:
        styles = item.get("styles") or item.get("computed") or {}
        for key in ("color", "backgroundColor", "borderColor"):
            val = (styles.get(key) or "").strip()
            if val and val != "rgba(0, 0, 0, 0)" and val != "transparent":
                if key == "backgroundColor":
                    bg_colors[val] += 1
                else:
                    colors[val] += 1
    # Also scan class names for color hints
    for item in (stack or [])[-20:]:
        cls = (item.get("attrs") or {}).get("class", "")
        for m in re.finditer(r"(?:bg|text|border|shadow|ring)-\[(#[\da-fA-F]{3,8})\]", cls):
            colors[m.group(1)] += 2  # explicit hex in class = strong signal
    return {
        "foreground": [c for c, _ in colors.most_common(8)],
        "background": [c for c, _ in bg_colors.most_common(5)],
        "dominant": colors.most_common(1)[0][0] if colors else None,
    }


def _extract_fonts(stack: list[dict]) -> dict[str, Any]:
    """Extract font stack from DOM stack."""
    families: Counter = Counter()
    sizes: Counter = Counter()
    weights: Counter = Counter()
    for item in (stack or [])[-20:]:
        styles = item.get("styles") or item.get("computed") or {}
        fam = (styles.get("fontFamily") or "").strip()
        if fam:
            families[fam.split(",")[0].strip().strip('"\'')] += 1
        sz = styles.get("fontSize")
        if sz:
            sizes[str(sz)] += 1
        wt = styles.get("fontWeight")
        if wt:
            weights[str(wt)] += 1
    return {
        "families": [f for f, _ in families.most_common(5)],
        "sizes": [s for s, _ in sizes.most_common(5)],
        "weights": [w for w, _ in weights.most_common(3)],
        "dominant_family": families.most_common(1)[0][0] if families else None,
    }


def _detect_framework(stack: list[dict]) -> str | None:
    """Detect CSS framework from class name patterns."""
    all_classes = ""
    for item in (stack or [])[-20:]:
        all_classes += " " + ((item.get("attrs") or {}).get("class", "") or "")
    scores: dict[str, int] = {}
    for name, pattern in FRAMEWORK_SIGNATURES.items():
        matches = len(pattern.findall(all_classes))
        if matches:
            scores[name] = matches
    if not scores:
        return None
    return max(scores, key=scores.get)


def _extract_design_tokens(stack: list[dict]) -> dict[str, Any]:
    """Extract design tokens: spacing, rounding, shadows from class names."""
    all_classes = ""
    for item in (stack or [])[-20:]:
        all_classes += " " + ((item.get("attrs") or {}).get("class", "") or "")
    tokens: dict[str, list[str]] = {}
    for m in re.finditer(r"(rounded|shadow|border|ring|gap|space-[xy])-\[?([^\s\]]+)\]?", all_classes):
        kind = m.group(1)
        val = m.group(2)
        tokens.setdefault(kind, []).append(val)
    return {k: list(set(v))[:5] for k, v in tokens.items()}


def _extract_content_summary(stack: list[dict], captures: list[dict]) -> dict[str, Any]:
    """Summarize what kind of content the user is working with."""
    text_samples: list[str] = []
    tags: Counter = Counter()
    for item in (stack or [])[-20:]:
        t = (item.get("text") or "").strip()
        if t:
            text_samples.append(t[:200])
        tag = (item.get("tag") or "").lower()
        if tag:
            tags[tag] += 1
    # Also scan recent captures for content patterns
    capture_tags: Counter = Counter()
    for cap in (captures or [])[-30:]:
        for t in (cap.get("tags") or []):
            capture_tags[t] += 1
    return {
        "top_tags": [t for t, _ in tags.most_common(8)],
        "top_capture_tags": [t for t, _ in capture_tags.most_common(8)],
        "text_sample": (text_samples[0] if text_samples else ""),
        "text_count": len(text_samples),
    }


def _detect_domain(captures: list[dict]) -> str | None:
    """Detect the working domain from capture patterns."""
    domain_signals: Counter = Counter()
    domain_keywords = {
        "insurance": ["insurance", "quote", "claim", "policy", "coverage", "deductible", "premium", "liability", "ezlynx", "applied"],
        "real_estate": ["property", "listing", "mls", "mortgage", "assessment", "parcel", "zoning", "realtor", "square feet"],
        "design": ["component", "layout", "css", "html", "font", "color", "palette", "style", "template", "ui", "ux"],
        "development": ["api", "endpoint", "function", "class", "import", "export", "database", "schema", "query", "code"],
        "data": ["csv", "table", "chart", "graph", "analytics", "metrics", "dashboard", "report", "spreadsheet"],
        "media": ["video", "image", "audio", "render", "comfyui", "flux", "animation", "screenshot"],
    }
    for cap in (captures or [])[-50:]:
        text = (
            (cap.get("describe") or "") + " " +
            (cap.get("region_summary") or "") + " " +
            " ".join(cap.get("tags") or [])
        ).lower()
        for domain, keywords in domain_keywords.items():
            if any(kw in text for kw in keywords):
                domain_signals[domain] += 1
    if domain_signals:
        return domain_signals.most_common(1)[0][0]
    return None


def collect(tenant: str = "main") -> dict[str, Any]:
    """Run a collection pass: extract structured context from the environment.

    Returns a context chain — everything the Power Glove knows about what the
    user is working on, without asking a single prompt.
    """
    frames = _load_jsonl(SESSION_STREAM, FRAME_WINDOW)
    captures = _load_jsonl(CAPTURE_STREAM, 100)

    # Aggregate the most recent DOM stacks
    all_stacks: list[dict] = []
    for f in frames:
        stack = f.get("stack") or []
        all_stacks.extend(stack)

    if not all_stacks and not captures:
        return {"ok": True, "context": {"note": "no data yet — start browsing"}, "ts": _now()}

    colors = _extract_colors(all_stacks)
    fonts = _extract_fonts(all_stacks)
    framework = _detect_framework(all_stacks)
    tokens = _extract_design_tokens(all_stacks)
    content = _extract_content_summary(all_stacks, captures)
    domain = _detect_domain(captures)

    # Build the context chain
    context: dict[str, Any] = {
        "colors": colors,
        "fonts": fonts,
        "framework": framework,
        "design_tokens": tokens,
        "content": content,
        "domain": domain,
        "frame_count": len(frames),
        "capture_count": len(captures),
        "ts": _now(),
    }

    # Persist for the context endpoint
    try:
        os.makedirs(os.path.dirname(CONTEXT_STORE), exist_ok=True)
        with open(CONTEXT_STORE, "w", encoding="utf-8") as f:
            json.dump({"tenant": tenant, **context}, f, default=str, ensure_ascii=False)
    except Exception:
        pass

    return {"ok": True, "context": context, "ts": context["ts"]}


def context_chain(tenant: str = "main") -> dict[str, Any]:
    """Return the current context chain (cached from last collect pass)."""
    try:
        if os.path.isfile(CONTEXT_STORE):
            with open(CONTEXT_STORE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("tenant") == tenant:
                return {"ok": True, "context": {k: v for k, v in data.items() if k != "tenant"}}
    except Exception:
        pass
    # No cached context — run a fresh collection
    return collect(tenant)


def collection_events(tenant: str = "main") -> list[dict]:
    """Generate human-readable collection events from the current context.

    These are the "shit-talking" commentary the Power Glove shows in the
    wireframe text layer — observations about what's being collected.
    """
    ctx = context_chain(tenant).get("context") or {}
    events: list[dict] = []

    colors = ctx.get("colors") or {}
    if colors.get("dominant"):
        events.append({
            "kind": "palette",
            "message": f"color scheme: {', '.join(colors.get('foreground', [])[:3])}",
            "icon": "🎨",
        })

    fonts = ctx.get("fonts") or {}
    if fonts.get("dominant_family"):
        events.append({
            "kind": "typography",
            "message": f"font stack: {fonts['dominant_family']}",
            "icon": "🔤",
        })

    framework = ctx.get("framework")
    if framework:
        events.append({
            "kind": "framework",
            "message": f"design system: {framework}",
            "icon": "🧩",
        })

    domain = ctx.get("domain")
    if domain:
        events.append({
            "kind": "domain",
            "message": f"working domain: {domain.replace('_', ' ')}",
            "icon": "🎯",
        })

    content = ctx.get("content") or {}
    if content.get("text_count", 0) > 5:
        events.append({
            "kind": "content",
            "message": f"collected {content['text_count']} text samples",
            "icon": "📝",
        })

    return events
