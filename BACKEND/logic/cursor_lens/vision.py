"""cursor_lens.vision — accessibility descriptions for images without alt text.

When the mouse hovers an <img> that has no alt/title/aria-label, we ask the
local inference gateway to describe what it sees.  The description becomes the
image's working label in the cursor session and can be saved as alt text.
"""
from __future__ import annotations

import os
import sys
from typing import Any

ATLAS = "/data/Projects/ATLAS"


def _load_infer():
    """Lazy import of the single ollama/inference gateway."""
    p = os.path.join(ATLAS, "BACKEND", "logic", "infer_design")
    if p not in sys.path:
        sys.path.insert(0, p)
    import gateway
    return gateway


def _find_image_target(stack: list[dict]) -> dict | None:
    for item in stack:
        if item.get("tag") == "img":
            attrs = item.get("attrs") or {}
            alt = attrs.get("alt") or ""
            title = attrs.get("title") or ""
            aria = attrs.get("aria-label") or ""
            if not alt.strip() and not title.strip() and not aria.strip():
                return item
    return None


def _fallback_description(target: dict) -> str:
    attrs = target.get("attrs") or {}
    src = attrs.get("src") or ""
    name = os.path.basename(src.split("?")[0]) or "image"
    return f"Unlabeled image ({name})"


def describe_image(stack: list[dict], page_url: str, tenant: str = "main") -> dict:
    """Return an accessibility description for the first unlabeled <img> in stack."""
    target = _find_image_target(stack)
    if not target:
        return {"ok": False, "error": "no unlabeled image in stack"}

    attrs = target.get("attrs") or {}
    src = attrs.get("src") or ""
    rect = target.get("rect") or {}
    fallback = _fallback_description(target)

    prompt = (
        f"Describe this image for a blind user. Page: {page_url}\n"
        f"Image src: {src}\n"
        f"Location on page: x={rect.get('x')} y={rect.get('y')} "
        f"w={rect.get('w')} h={rect.get('h')}\n"
        "Return a single concise sentence (max 25 words)."
    )

    try:
        gateway = _load_infer()
        r = gateway.generate(
            prompt,
            system="You describe images for accessibility. Be concise and factual.",
            caller="cursor_lens",
            intent="image_description",
            timeout=30,
            num_predict=80,
        )
        description = (r.get("text") or "").strip()
        if not description:
            description = fallback
        return {
            "ok": True,
            "description": description,
            "target": target,
            "fallback": description == fallback,
            "model": r.get("model", ""),
        }
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "description": fallback, "target": target}


def enrich_stack(stack: list[dict], page_url: str, tenant: str = "main") -> list[dict]:
    """Add generated alt text to any unlabeled images in the stack."""
    out = []
    for item in stack:
        if item.get("tag") == "img":
            attrs = item.get("attrs") or {}
            alt = attrs.get("alt") or ""
            title = attrs.get("title") or ""
            aria = attrs.get("aria-label") or ""
            if not alt.strip() and not title.strip() and not aria.strip():
                d = describe_image([item], page_url, tenant=tenant)
                item["_generated_alt"] = d.get("description") or _fallback_description(item)
                item["_generated_alt_ok"] = d.get("ok", False)
        out.append(item)
    return out
