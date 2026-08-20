"""cursor_lens.dag — the mouse as a contextual action DAG.

Given a target element, a screen region, or a gesture, prerealize the valid
action edges. The chrome overlay renders only these edges, so the menu is never
cluttered with impossible choices.

Rules are simple predicates on the target context:
  - tag/attributes of the hovered element
  - whether text is selected
  - whether the region covers media (img, video, canvas)
  - whether a URL/link is under the cursor
  - whether a command/typed string is available

Each valid edge maps to a token_gate verb + payload builder.
"""
from __future__ import annotations

from typing import Any, Callable

import json as _json
import os as _os

try:
    from . import tools as _tools
except ImportError:
    import tools as _tools

# ── Adjacency maps (P1, 2026-08-17) — curated adjacent possibilities ─────────
# WORKFLOWS/cursor_lens/adjacency_v1.json: gateway-context × hover-kind → ≤5
# curated edges that rank ABOVE the generic registry. Data, not code — the
# loader hot-reloads on mtime so curation never requires a restart.
_ADJ_PATH = _os.path.join(_os.path.dirname(__file__), "..", "..", "..",
                          "WORKFLOWS", "cursor_lens", "adjacency_v1.json")
_adj_cache: dict = {"mtime": 0.0, "data": {}}


def _adjacency() -> dict:
    try:
        mt = _os.path.getmtime(_ADJ_PATH)
        if mt != _adj_cache["mtime"]:
            with open(_ADJ_PATH) as f:
                _adj_cache.update(mtime=mt, data=_json.load(f))
    except OSError:
        pass
    return _adj_cache["data"]

# Edge = what the mouse can do next.  The panel renders these.
EDGE_REGISTRY: dict[str, dict[str, Any]] = {
    "see": {
        "label": "see",
        "icon": "👁",
        "color": "#4b9fd5",
        "verb": "mouse.see",
        "needs_target": True,
        "describe": "ask the lens what this is",
    },
    "text": {
        "label": "text",
        "icon": "T",
        "color": "#7ad57a",
        "verb": "mouse.ingest",
        "payload": {"mode": "text"},
        "needs_text": True,
        "describe": "vacuum text from region",
    },
    "dom": {
        "label": "dom",
        "icon": "◈",
        "color": "#d56b6b",
        "verb": "mouse.ingest",
        "payload": {"mode": "dom"},
        "needs_target": True,
        "describe": "capture DOM selector + snippet",
    },
    "style": {
        "label": "style",
        "icon": "🎨",
        "color": "#d5a24b",
        "verb": "mouse.ingest",
        "payload": {"mode": "style"},
        "needs_target": True,
        "describe": "grab color/font info",
    },
    "markdown": {
        "label": "markdown",
        "icon": "M↓",
        "color": "#a67ad5",
        "verb": "mouse.command",
        "payload": {"command": "markdown"},
        "needs_text": True,
        "describe": "region → markdown block",
    },
    "graph": {
        "label": "graph",
        "icon": "G",
        "color": "#4bd5c8",
        "verb": "mouse.command",
        "payload": {"command": "graph"},
        "needs_text": True,
        "describe": "text → mermaid graph",
    },
    "bash": {
        "label": "bash",
        "icon": "$",
        "color": "#ff9f43",
        "verb": "mouse.command",
        "payload": {"command": "bash"},
        "needs_text": True,
        "describe": "convert to executable command",
    },
    "webhook": {
        "label": "hook",
        "icon": "⇡",
        "color": "#d54b9f",
        "verb": "mouse.command",
        "payload": {"command": "webhook"},
        "needs_text": True,
        "describe": "send region data to webhook",
    },
    "scrape": {
        "label": "scrape",
        "icon": "🕸",
        "color": "#54a0ff",
        "verb": "mouse.command",
        "payload": {"command": "scrape"},
        "needs_url": True,
        "describe": "HTTP scrape / ingest URL",
    },
    "anchor": {
        "label": "anchor",
        "icon": "⚓",
        "color": "#5f27cd",
        "verb": "mouse.command",
        "payload": {"command": "anchor"},
        "needs_url": True,
        "describe": "anchor this page to case",
    },
    "tab_open": {
        "label": "tab",
        "icon": "⊕",
        "color": "#00d2d3",
        "verb": "mouse.command",
        "payload": {"command": "tab_open"},
        "needs_url": True,
        "describe": "open link in new tab",
    },
    "pen": {
        "label": "pen",
        "icon": "✎",
        "color": "#ff6b6b",
        "verb": "mouse.pen",
        "payload": {"mode": "draw"},
        "needs_region": True,
        "describe": "paint / draw on canvas",
    },
    "label": {
        "label": "label",
        "icon": "🏷",
        "color": "#feca57",
        "verb": "mouse.command",
        "payload": {"command": "label"},
        "needs_target": True,
        "describe": "tag element with instruction",
    },
    "znix": {
        "label": "zNix",
        "icon": "⬡",
        "color": "#48dbfb",
        "verb": "mouse.command",
        "payload": {"command": "znix"},
        "needs_target": True,
        "describe": "compose capture into zNix node",
    },
    # ── NIxAssist research edges (2026-08-03) ──
    "source": {
        "label": "source",
        "icon": "🔗",
        "color": "#48dbfb",
        "verb": "mouse.research",
        "payload": {"mode": "source"},
        "needs_url": True,
        "describe": "add link to NIxAssist bibliography",
    },
    "note": {
        "label": "note",
        "icon": "📝",
        "color": "#7ad57a",
        "verb": "mouse.research",
        "payload": {"mode": "note"},
        "needs_text": True,
        "describe": "capture text as research note",
    },
    "section": {
        "label": "section",
        "icon": "📄",
        "color": "#4b9fd5",
        "verb": "mouse.research",
        "payload": {"mode": "section"},
        "needs_text": True,
        "describe": "capture text as document section",
    },
    "snippet": {
        "label": "snippet",
        "icon": "💻",
        "color": "#a67ad5",
        "verb": "mouse.research",
        "payload": {"mode": "snippet"},
        "needs_text": True,
        "describe": "save code block as snippet",
    },
    "todo": {
        "label": "todo",
        "icon": "✅",
        "color": "#ff9f43",
        "verb": "mouse.research",
        "payload": {"mode": "todo"},
        "needs_text": True,
        "describe": "create todo from selection",
    },
    "graph": {
        "label": "graph",
        "icon": "📈",
        "color": "#4bd5c8",
        "verb": "mouse.research",
        "payload": {"mode": "graph"},
        "needs_text": True,
        "describe": "text → mermaid graph section",
    },
    "infer": {
        "label": "infer",
        "icon": "🧠",
        "color": "#d54b9f",
        "verb": "mouse.research",
        "payload": {"mode": "infer"},
        "needs_text": True,
        "describe": "run inference on captured text",
    },
    # ── Power Glove edges (2026-08-03) — alt-hold context menu ──
    "collect_styles": {
        "label": "collect",
        "icon": "🎨",
        "color": "#f4a300",
        "verb": "mouse.collect",
        "payload": {"mode": "styles"},
        "needs_target": True,
        "describe": "vacuum color palette + font stack + design tokens",
    },
    "collect_component": {
        "label": "component",
        "icon": "🧩",
        "color": "#39ff14",
        "verb": "mouse.collect",
        "payload": {"mode": "component"},
        "needs_target": True,
        "describe": "capture a UI component for later injection",
    },
    "render_from_selection": {
        "label": "render",
        "icon": "🖼",
        "color": "#d54b9f",
        "verb": "mouse.render",
        "payload": {"mode": "render"},
        "needs_region": True,
        "describe": "text-to-image from selected region",
    },
    "inject_component": {
        "label": "inject",
        "icon": "💉",
        "color": "#39ff14",
        "verb": "mouse.inject",
        "payload": {"mode": "inject"},
        "needs_target": True,
        "describe": "inject a styled GUI component at cursor",
    },
    "wireframe_overlay": {
        "label": "wireframe",
        "icon": "📝",
        "color": "#48dbfb",
        "verb": "mouse.wireframe",
        "payload": {"mode": "wireframe"},
        "needs_region": True,
        "describe": "toggle the layer wireframe text output",
    },
    "tutor_toggle": {
        "label": "tutor",
        "icon": "📡",
        "color": "#ff9f43",
        "verb": "mouse.tutor",
        "payload": {"mode": "toggle"},
        "needs_target": False,
        "describe": "toggle persistent tutorial stream",
    },
    "workflow_from_context": {
        "label": "workflow",
        "icon": "💡",
        "color": "#feca57",
        "verb": "mouse.workflow",
        "payload": {"mode": "suggest"},
        "needs_target": False,
        "describe": "suggest workflow from collected context",
    },
    # ── Per-context edges (2026-08-09) — gateway-specific actions ──
    # NixPortal marketplace context
    "marketplace_buy": {
        "label": "buy",
        "icon": "🛒",
        "color": "#39ff14",
        "verb": "mouse.marketplace",
        "payload": {"action": "buy"},
        "needs_target": True,
        "needs_context": "nixportal",
        "describe": "purchase this listing",
    },
    "marketplace_share": {
        "label": "share",
        "icon": "📤",
        "color": "#48dbfb",
        "verb": "mouse.marketplace",
        "payload": {"action": "share"},
        "needs_target": True,
        "needs_context": "nixportal",
        "describe": "share this listing",
    },
    "marketplace_boost": {
        "label": "boost",
        "icon": "🚀",
        "color": "#f4a300",
        "verb": "mouse.marketplace",
        "payload": {"action": "boost"},
        "needs_target": True,
        "needs_context": "nixportal",
        "describe": "boost this listing",
    },
    "marketplace_report": {
        "label": "report",
        "icon": "🚩",
        "color": "#ff4757",
        "verb": "mouse.marketplace",
        "payload": {"action": "report"},
        "needs_target": True,
        "needs_context": "nixportal",
        "describe": "report this listing",
    },
    # Chat message context
    "chat_reply": {
        "label": "reply",
        "icon": "↩",
        "color": "#39ff14",
        "verb": "mouse.chat",
        "payload": {"action": "reply"},
        "needs_target": True,
        "needs_context": "chat",
        "describe": "reply to this message",
    },
    "chat_fork": {
        "label": "fork",
        "icon": "⑂",
        "color": "#48dbfb",
        "verb": "mouse.chat",
        "payload": {"action": "fork"},
        "needs_target": True,
        "needs_context": "chat",
        "describe": "fork conversation from here",
    },
    "chat_summarize": {
        "label": "summarize",
        "icon": "📋",
        "color": "#a67ad5",
        "verb": "mouse.chat",
        "payload": {"action": "summarize"},
        "needs_text": True,
        "needs_context": "chat",
        "describe": "summarize this message",
    },
    "chat_translate": {
        "label": "translate",
        "icon": "🌐",
        "color": "#f4a300",
        "verb": "mouse.chat",
        "payload": {"action": "translate"},
        "needs_text": True,
        "needs_context": "chat",
        "describe": "translate this message",
    },
}

# Level 2: modifier stack / deep tools. Appear when center hub is clicked.
LEVEL2_REGISTRY: dict[str, dict[str, Any]] = {
    "draw": {
        "label": "draw", "icon": "✎", "color": "#ff6b6b",
        "verb": "mouse.pen", "payload": {"mode": "draw"},
        "describe": "direct paint / draw mode",
    },
    "hover_label": {
        "label": "label", "icon": "🏷", "color": "#feca57",
        "verb": "mouse.command", "payload": {"command": "hover_label"},
        "describe": "hover-to-label elements",
    },
    "pin": {
        "label": "pin", "icon": "📌", "color": "#ff9ff3",
        "verb": "mouse.command", "payload": {"command": "pin"},
        "describe": "pin multi-element selection",
    },
    "box_element": {
        "label": "box", "icon": "▣", "color": "#54a0ff",
        "verb": "mouse.command", "payload": {"command": "box_element"},
        "describe": "box element → canvas inject",
    },
    "vector": {
        "label": "vector", "icon": "⬟", "color": "#5f27cd",
        "verb": "mouse.command", "payload": {"command": "vector"},
        "describe": "drop vector shape / pathfinder",
    },
    "layers": {
        "label": "layers", "icon": "▥", "color": "#00d2d3",
        "verb": "mouse.command", "payload": {"command": "layers"},
        "describe": "stack layer styles / compositing",
    },
    "search": {
        "label": "search", "icon": "🔍", "color": "#ff9f43",
        "verb": "mouse.search", "payload": {"kind": "all"},
        "describe": "slide out search shelf",
    },
    "primitive_image": {
        "label": "image", "icon": "🖼", "color": "#d56b6b",
        "verb": "mouse.primitive", "payload": {"kind": "image"},
        "describe": "Pinterest-style image search",
    },
    "primitive_icon": {
        "label": "icon", "icon": "◈", "color": "#a67ad5",
        "verb": "mouse.primitive", "payload": {"kind": "icon"},
        "describe": "NounProject icon search",
    },
    "primitive_font": {
        "label": "font", "icon": "F", "color": "#4b9fd5",
        "verb": "mouse.primitive", "payload": {"kind": "font"},
        "describe": "Google Fonts search",
    },
    "output_csv": {
        "label": "csv", "icon": "CSV", "color": "#7ad57a",
        "verb": "mouse.command", "payload": {"command": "output_csv"},
        "describe": "region → CSV output",
    },
    "output_htmx": {
        "label": "htmx", "icon": "H", "color": "#d5a24b",
        "verb": "mouse.command", "payload": {"command": "output_htmx"},
        "describe": "region → HTMX block",
    },
    "output_css": {
        "label": "css", "icon": "CSS", "color": "#48dbfb",
        "verb": "mouse.command", "payload": {"command": "output_css"},
        "describe": "region → CSS dict",
    },
    "monitor": {
        "label": "watch", "icon": "👁", "color": "#ff6b6b",
        "verb": "mouse.command", "payload": {"command": "monitor"},
        "describe": "monitor tab / element for changes",
    },
}

# Pullback actions: vertical-y drag in the menu triggers these out-of-flow
# moves (tabs, chats, projects). They are always available.
PULLBACK_REGISTRY: dict[str, dict[str, Any]] = {
    "tab_new": {
        "label": "tab", "icon": "⊕", "color": "#00d2d3",
        "verb": "mouse.command", "payload": {"command": "tab_new"},
        "describe": "open new tab",
    },
    "chat_open": {
        "label": "chat", "icon": "💬", "color": "#a67ad5",
        "verb": "mouse.command", "payload": {"command": "chat_open"},
        "describe": "open case chat",
    },
    "project_switch": {
        "label": "project", "icon": "P", "color": "#feca57",
        "verb": "mouse.command", "payload": {"command": "project_switch"},
        "describe": "switch project / case",
    },
    "tray_pin": {
        "label": "pin", "icon": "📌", "color": "#ff9ff3",
        "verb": "mouse.command", "payload": {"command": "tray_pin"},
        "describe": "pin tool to floating tray",
    },
}


def _tag(target: dict | None) -> str:
    return ((target or {}).get("tag") or "").lower()


def _attr(target: dict | None, name: str) -> str:
    return ((target or {}).get("attrs") or {}).get(name) or ""


def _has_text(ctx: dict) -> bool:
    return bool((ctx.get("text") or "").strip())


def _has_url(ctx: dict) -> bool:
    return bool(ctx.get("url"))


def _has_target(ctx: dict) -> bool:
    return bool(ctx.get("target"))


def _has_region(ctx: dict) -> bool:
    box = ctx.get("box") or {}
    return bool(box.get("w") and box.get("h"))


def _is_link(target: dict) -> bool:
    return _tag(target) == "a" and bool(_attr(target, "href"))


def _is_input(target: dict) -> bool:
    return _tag(target) in ("input", "textarea", "select")


def _is_media(target: dict) -> bool:
    return _tag(target) in ("img", "video", "canvas", "svg", "iframe")


def _is_editable(target: dict) -> bool:
    return _is_input(target) or _attr(target, "contenteditable") == "true"


def _is_code_block(target: dict) -> bool:
    return _tag(target) in ("pre", "code") or "code" in (_attr(target, "class") or "")


# Predicates: each returns True if the edge is valid for this context.
PREDICATES: dict[str, Callable[[dict], bool]] = {
    "see":       lambda ctx: _has_target(ctx) or _has_region(ctx),
    "text":      lambda ctx: _has_region(ctx) and _has_text(ctx),
    "dom":       lambda ctx: _has_target(ctx),
    "style":     lambda ctx: _has_target(ctx),
    "markdown":  lambda ctx: _has_region(ctx) and _has_text(ctx),
    "graph":     lambda ctx: _has_region(ctx) and _has_text(ctx),
    "bash":      lambda ctx: _has_region(ctx) and (_has_text(ctx) or _is_code_block(ctx.get("target"))),
    "webhook":   lambda ctx: _has_region(ctx) and _has_text(ctx),
    "scrape":    lambda ctx: _has_url(ctx),
    "anchor":    lambda ctx: _has_url(ctx),
    "tab_open":  lambda ctx: _is_link(ctx.get("target")) and _has_url(ctx),
    "pen":       lambda ctx: _has_region(ctx),
    "label":     lambda ctx: _has_target(ctx),
    "znix":      lambda ctx: _has_target(ctx) or _has_region(ctx),
}


def _hover_kind(ctx: dict) -> str:
    """Classify what the pointer is on: media / link / text / target / '_'."""
    t = ctx.get("target")
    if _is_media(t):
        return "media"
    if _is_link(t):
        return "link"
    if _has_text(ctx):
        return "text"
    if _has_target(ctx):
        return "target"
    return "_"


def adjacency_edges(ctx: dict) -> list[dict]:
    """Curated adjacent possibilities for (context, hover-kind), ≤5, ranked first."""
    contexts = (_adjacency().get("contexts") or {})
    active = (ctx.get("context") or "").lower()
    cell = contexts.get(active) or {}
    kind = _hover_kind(ctx)
    raw = list(cell.get(kind) or [])
    if kind != "_":
        raw += [e for e in (cell.get("_") or []) if e.get("key") not in {r.get("key") for r in raw}]
    out = []
    for e in raw[:5]:
        out.append({"key": e.get("key"), "label": e.get("label"), "icon": e.get("icon"),
                    "color": e.get("color"), "verb": e.get("verb", "mouse.suggest"),
                    "suggest": e.get("suggest"), "adjacent": True,
                    "describe": e.get("describe")})
    return out


def prerealize(ctx: dict) -> list[dict]:
    """Return the list of valid action edges for the current mouse context.

    ctx fields:
      target   : {tag, attrs, selector?}
      box      : {x,y,w,h}
      text     : selected/extracted text
      url      : page or link URL
      case_id  : active case
      typed    : anything typed while target focused
      context  : active gateway context (e.g. "nixportal", "chat", "nixassist")
    """
    active_context = (ctx.get("context") or "").lower()
    valid = []
    for key, meta in EDGE_REGISTRY.items():
        # Context filter: if edge requires a specific context, only include
        # it when the active context matches. Edges without needs_context
        # are always available (global actions).
        req_ctx = (meta.get("needs_context") or "").lower()
        if req_ctx and req_ctx != active_context:
            continue
        pred = PREDICATES.get(key)
        if pred and pred(ctx):
            valid.append({"key": key, **meta})
    # Stable order: global actions first, then context-specific.
    order = {"see": 0, "text": 1, "dom": 2, "style": 3,
             "markdown": 4, "graph": 5, "bash": 6, "webhook": 7,
             "scrape": 8, "anchor": 9, "tab_open": 10,
             "pen": 11, "label": 12, "znix": 13,
             "source": 14, "note": 15, "section": 16, "snippet": 17,
             "todo": 18, "infer": 19,
             "collect_styles": 20, "collect_component": 21,
             "render_from_selection": 22, "inject_component": 23,
             "wireframe_overlay": 24, "tutor_toggle": 25,
             "workflow_from_context": 26,
             "marketplace_buy": 30, "marketplace_share": 31,
             "marketplace_boost": 32, "marketplace_report": 33,
             "chat_reply": 40, "chat_fork": 41,
             "chat_summarize": 42, "chat_translate": 43}
    valid.sort(key=lambda e: order.get(e["key"], 99))
    # Adjacent possibilities rank above the generic registry — the curated
    # answer to "what should I do next HERE" (P1, 2026-08-17).
    return adjacency_edges(ctx) + valid


def default_edge(ctx: dict) -> dict | None:
    """The first valid edge, or a generic 'see' fallback."""
    valid = prerealize(ctx)
    if valid:
        return valid[0]
    return EDGE_REGISTRY.get("see")


def build_payload(edge_key: str, ctx: dict) -> dict:
    """Merge the edge's base payload with live context."""
    registry = {**EDGE_REGISTRY, **LEVEL2_REGISTRY, **PULLBACK_REGISTRY}
    base = dict(registry.get(edge_key, {}).get("payload") or {})
    base.update({
        "target": ctx.get("target"),
        "box": ctx.get("box"),
        "text": ctx.get("text"),
        "url": ctx.get("url"),
        "case_id": ctx.get("case_id"),
        "typed": ctx.get("typed"),
    })
    return base


def prerealize_level2(ctx: dict) -> list[dict]:
    """Level-2 modifier stack edges. Always available once drilled in."""
    order = ["draw", "hover_label", "pin", "box_element", "vector", "layers",
             "search", "primitive_image", "primitive_icon", "primitive_font",
             "output_csv", "output_htmx", "output_css", "monitor"]
    return [{"key": k, **LEVEL2_REGISTRY[k]} for k in order if k in LEVEL2_REGISTRY]


def prerealize_pullback(_ctx: dict) -> list[dict]:
    """Out-of-flow pullback actions (vertical y-axis)."""
    order = ["tab_new", "chat_open", "project_switch", "tray_pin"]
    return [{"key": k, **PULLBACK_REGISTRY[k]} for k in order]


def is_pullback(dy: float, radius: float = 50) -> bool:
    """A downward drag beyond radius is a pullback action."""
    return dy > radius


# Tier-2 target ring predicates: what the active tool can act upon.
TARGET_PREDICATES: dict[str, Callable[[dict], bool]] = {
    "click":     lambda ctx: _has_target(ctx) and (_is_link(ctx.get("target")) or _is_input(ctx.get("target")) or _tag(ctx.get("target")) in ("button",)),
    "webhook":   lambda ctx: _has_region(ctx) or _has_url(ctx),
    "database":  lambda ctx: _has_region(ctx) or _has_target(ctx),
    "pin":       lambda ctx: _has_target(ctx) or _has_region(ctx),
    "monitor":   lambda ctx: _has_target(ctx),
    # NIxAssist targets (only surfaced when the nixassist tool is active).
    "source":    lambda ctx: _has_url(ctx),
    "note":      lambda ctx: _has_region(ctx) and _has_text(ctx),
    "section":   lambda ctx: _has_region(ctx) and _has_text(ctx),
    "snippet":   lambda ctx: _has_region(ctx) and (_has_text(ctx) or _is_code_block(ctx.get("target"))),
    "todo":      lambda ctx: _has_region(ctx) and _has_text(ctx),
    "graph":     lambda ctx: _has_region(ctx) and _has_text(ctx),
    "infer":     lambda ctx: _has_region(ctx) and _has_text(ctx),
    # ── Power Glove predicates (2026-08-03) ──
    "collect_styles":       lambda ctx: _has_target(ctx),
    "collect_component":    lambda ctx: _has_target(ctx),
    "render_from_selection": lambda ctx: _has_region(ctx),
    "inject_component":     lambda ctx: _has_target(ctx),
    "wireframe_overlay":    lambda ctx: _has_region(ctx),
    "tutor_toggle":         lambda ctx: True,
    "workflow_from_context": lambda ctx: True,
}


def prerealize_targets(ctx: dict) -> list[dict]:
    """Return the ordered Tier-2 target ring, filtered by context + active tool."""
    active_tool = (ctx.get("active_tool") or "pen")
    targets = _tools.targets_for_tool(active_tool)
    valid = []
    for t in targets:
        pred = TARGET_PREDICATES.get(t["key"])
        if pred is None or pred(ctx):
            valid.append(dict(t))
    return valid


def resolve(tool_key: str, target_key: str | None, ctx: dict) -> dict[str, Any]:
    """Resolve a tool + target into a concrete action."""
    return _tools.resolve_action(tool_key, target_key, ctx)
