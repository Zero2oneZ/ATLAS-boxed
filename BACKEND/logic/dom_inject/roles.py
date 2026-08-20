"""roles — semantic role inference + OKLCH palette for the CL (control layer).

Ported from bin/atlas_manifest_html and generalized: role inference now reads
tag name, class, id, ARIA role, name/type (forms) and depth, so it works on
<section>/<form>/<nav> and not just <div>.
"""
from __future__ import annotations

# OKLCH color palette by semantic role
ROLE_COLORS = {
    "header":  "oklch(0.82 0.08 200)",   # cyan-blue
    "nav":     "oklch(0.78 0.09 220)",   # blue
    "hero":    "oklch(0.80 0.12 145)",   # green
    "content": "oklch(0.85 0.06 250)",   # lavender
    "footer":  "oklch(0.75 0.05 30)",    # warm dim
    "sidebar": "oklch(0.83 0.07 280)",   # violet
    "form":    "oklch(0.80 0.10 95)",    # yellow-green
    "cta":     "oklch(0.78 0.11 30)",    # amber
    "media":   "oklch(0.84 0.09 320)",   # magenta
    "table":   "oklch(0.81 0.06 170)",   # teal
    "default": "oklch(0.82 0.05 200)",   # neutral cyan
}

# Tags whose semantics fix the role outright, before class/id heuristics.
_TAG_ROLE = {
    "header": "header",
    "nav": "nav",
    "footer": "footer",
    "aside": "sidebar",
    "form": "form",
    "fieldset": "form",
    "label": "form",
    "input": "form",
    "select": "form",
    "textarea": "form",
    "button": "cta",
    "table": "table",
    "thead": "table",
    "tbody": "table",
    "tr": "table",
    "td": "table",
    "th": "table",
    "img": "media",
    "video": "media",
    "audio": "media",
    "picture": "media",
    "figure": "media",
    "svg": "media",
    "canvas": "media",
    "main": "content",
    "article": "content",
    "section": "content",
}

_KEYWORDS = (
    ("header",  ("header", "masthead", "top-bar", "topbar", "brand")),
    ("nav",     ("nav", "menu", "navigation", "breadcrumb", "tabs")),
    ("hero",    ("hero", "banner", "splash", "jumbotron")),
    ("footer",  ("footer", "bottom", "copyright", "colophon")),
    ("sidebar", ("sidebar", "widget", "aside", "rail", "drawer")),
    ("form",    ("form", "field", "input", "contact", "request", "search", "login", "signup")),
    ("cta",     ("cta", "btn", "button", "action", "submit", "call-to")),
    ("media",   ("gallery", "carousel", "slider", "image", "photo", "video", "thumb")),
    ("table",   ("table", "grid", "datatable", "listing")),
)


def infer_role(tag: str, attrs: dict, depth: int) -> str:
    """Infer a semantic role for an element.

    Precedence: explicit ARIA role > tag semantics > class/id keywords > depth.
    """
    aria = str(attrs.get("role") or "").strip().lower()
    if aria in ROLE_COLORS:
        return aria
    if aria in ("banner",):
        return "header"
    if aria in ("navigation", "menubar", "menu"):
        return "nav"
    if aria in ("contentinfo",):
        return "footer"
    if aria in ("complementary",):
        return "sidebar"
    if aria in ("main", "article", "region"):
        return "content"
    if aria in ("search", "form", "textbox", "searchbox"):
        return "form"

    tag = tag.lower()
    if tag in _TAG_ROLE:
        return _TAG_ROLE[tag]

    text = " ".join(
        str(attrs.get(k) or "") for k in ("class", "id", "name", "type", "data-testid")
    ).lower()
    for role, needles in _KEYWORDS:
        if any(n in text for n in needles):
            return role

    return "hero" if depth <= 2 else "content"


def color_for(role: str) -> str:
    return ROLE_COLORS.get(role, ROLE_COLORS["default"])
