"""Prompt builders for the local design model."""
from __future__ import annotations

from typing import Any


def design_prompt(kind: str, target: str, user_prompt: str, atlas_summary: str, prior_html: str | None = None, prior_css: str | None = None) -> str:
    """Build a compact prompt for a small local model to emit/refactor design artifacts."""
    action = "UPDATE and IMPROVE the existing design" if prior_html else "CREATE a new design"

    pieces = [
        "You are a frontend design engineer for ATLAS.",
        "Output plain HTML + CSS + XML in three fenced blocks.",
        "",
        f"ACTION: {action}",
        f"TARGET: {target}",
        f"KIND: {kind}",
        f"REQUEST: {user_prompt}",
        "",
        "ATLAS CONTEXT:",
        atlas_summary,
        "",
    ]

    if prior_html:
        pieces += [
            "EXISTING INNER HTML (keep useful structure, improve it):",
            prior_html,
            "",
        ]
    if prior_css:
        pieces += [
            "EXISTING CSS (keep useful variables, improve it):",
            prior_css,
            "",
        ]

    pieces += [
        "OUTPUT FORMAT — exactly three blocks in this order:",
        "1. ```html — inner markup only, no html/head/body wrapper",
        "2. ```css — styles for the markup",
        "3. ```xml — short manifest with target, intent, and ATLAS connection",
    ]

    return "\n".join(pieces)


def parse_model_response(text: str) -> dict[str, Any]:
    """Extract html/css/xml fenced blocks from a model response.

    Falls back to whole-text-as-html if no fences are found, and pulls inline
    <style> blocks into css if css is empty.
    """
    result: dict[str, Any] = {"html": "", "css": "", "xml": "", "raw": text}
    current_key: str | None = None
    buffer: list[str] = []

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```html"):
            if current_key and buffer:
                result[current_key] = "\n".join(buffer).strip()
            current_key = "html"
            buffer = []
        elif stripped.startswith("```css"):
            if current_key and buffer:
                result[current_key] = "\n".join(buffer).strip()
            current_key = "css"
            buffer = []
        elif stripped.startswith("```xml"):
            if current_key and buffer:
                result[current_key] = "\n".join(buffer).strip()
            current_key = "xml"
            buffer = []
        elif stripped == "```":
            if current_key and buffer:
                result[current_key] = "\n".join(buffer).strip()
            current_key = None
            buffer = []
        elif current_key == "html" and any(stripped.lower().startswith(marker) for marker in ("<!-- css", "/* css", "css that supports")):
            # Model forgot to close html fence before CSS comment; flush html and switch.
            if buffer:
                result["html"] = "\n".join(buffer).strip()
            current_key = "css"
            buffer = []
        elif current_key == "css" and stripped.lower().startswith("<!-- xml"):
            if buffer:
                result["css"] = "\n".join(buffer).strip()
            current_key = "xml"
            buffer = []
        elif current_key:
            buffer.append(line)

    if current_key and buffer:
        result[current_key] = "\n".join(buffer).strip()

    # Fallbacks for models that ignore fence instructions
    if not any((result["html"], result["css"], result["xml"])):
        result["html"] = text.strip()

    if result["html"] and not result["css"]:
        import re
        style_blocks = re.findall(r"<style[^>]*>(.*?)</style>", result["html"], re.S | re.I)
        if style_blocks:
            result["css"] = "\n".join(style_blocks).strip()
            result["html"] = re.sub(r"<style[^>]*>.*?</style>", "", result["html"], flags=re.S | re.I).strip()

    return result
