"""signature.py — Element signature extraction for ATH-MaaS.

Captures `{ocr_text, bbox, visual_hash, src_hash}` for a web element so that
notes can lock-in to it across DOM drift.

Pipeline:
  1. Same-origin: read `iframe.contentDocument.querySelector(selector)` →
     extract bounding rect + textContent + element HTML.
  2. Cross-origin or no iframe snapshot: screenshot the element via CDP +
     call local Ollama `qwen3-vl:2b` (or `glm-ocr:latest`) for OCR text +
     bbox.
  3. Hash: `visual_hash = blake2b(ocr_text + bbox, 16 bytes)`.

Per the recon, the local Ollama is at `http://127.0.0.1:11434` with the
models `qwen3-vl:2b` (VLM, preferred for visual signatures) and
`glm-ocr:latest` (dedicated OCR, preferred for PDF text). This module
defaults to `qwen3-vl:2b`; callers can override.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import base64
import json
import urllib.request
import urllib.error
from typing import Any

OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen3-vl:2b"
DEFAULT_TIMEOUT = 30


def _hash(ocr_text: str, bbox: dict[str, float]) -> str:
    import hashlib
    payload = (ocr_text or "").strip() + "|" + json.dumps(bbox or {}, sort_keys=True)
    return hashlib.blake2b(payload.encode("utf-8"), digest_size=16).hexdigest()


def _src_hash(page_text: str) -> str:
    import hashlib
    return hashlib.blake2b((page_text or "").encode("utf-8"), digest_size=16).hexdigest()


def sign_from_element(element: dict[str, Any]) -> dict[str, Any]:
    """Sign an element from a structured snapshot (same-origin path).

    element = {"text": str, "bbox": {x,y,w,h}, "page_text": str}
    Returns a signature dict ready to persist via annotate_store.upsert_signature.
    """
    text = element.get("text") or ""
    bbox = element.get("bbox") or {"x": 0, "y": 0, "w": 0, "h": 0}
    src_h = _src_hash(element.get("page_text") or "")
    return {
        "ocr_text": text,
        "bbox": bbox,
        "visual_hash": _hash(text, bbox),
        "src_hash": src_h,
    }


def sign_from_image(image_b64: str, model: str = DEFAULT_MODEL,
                    prompt: str | None = None) -> dict[str, Any]:
    """Sign an element from a base64-encoded screenshot via Ollama VLM.

    Used when the element is cross-origin (can't read contentDocument) or
    when we want a richer visual signature than textContent alone.
    """
    if prompt is None:
        prompt = (
            "Extract the text content of the element in this image and "
            "report its bounding box as JSON with keys `text` and `bbox` "
            "({x,y,w,h} in pixels). Respond with JSON only, no prose."
        )
    payload = {
        "model": model,
        "prompt": prompt,
        "images": [image_b64],
        "stream": False,
        "format": "json",
    }
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/generate",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=DEFAULT_TIMEOUT) as r:
            data = json.loads(r.read())
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return {
            "ocr_text": "",
            "bbox": {"x": 0, "y": 0, "w": 0, "h": 0},
            "visual_hash": _hash("", {}),
            "src_hash": "",
            "error": f"ollama_unreachable: {e!r}",
        }
    raw = data.get("response", "").strip()
    try:
        parsed = json.loads(raw)
        text = parsed.get("text") or ""
        bbox = parsed.get("bbox") or {"x": 0, "y": 0, "w": 0, "h": 0}
    except (json.JSONDecodeError, TypeError):
        # model returned prose; use the whole response as text
        text, bbox = raw, {"x": 0, "y": 0, "w": 0, "h": 0}
    return {
        "ocr_text": text,
        "bbox": bbox,
        "visual_hash": _hash(text, bbox),
        "src_hash": "",
        "ollama_model": model,
    }


def sign_from_image_bytes(image_bytes: bytes, **kwargs) -> dict[str, Any]:
    return sign_from_image(base64.b64encode(image_bytes).decode("ascii"), **kwargs)


def sign(url: str, selector: str | None = None,
         element: dict[str, Any] | None = None,
         image_bytes: bytes | None = None,
         model: str = DEFAULT_MODEL) -> dict[str, Any]:
    """Top-level signature extractor. Pick the cheapest valid path:

    1. If `element` provided (same-origin snapshot), use sign_from_element.
    2. Else if `image_bytes` provided (CDP screenshot), use sign_from_image_bytes.
    3. Else return a degraded signature with `bbox={0,0,0,0}` and empty text.
    """
    if element is not None:
        sig = sign_from_element(element)
    elif image_bytes is not None:
        sig = sign_from_image_bytes(image_bytes, model=model)
    else:
        sig = {
            "ocr_text": "",
            "bbox": {"x": 0, "y": 0, "w": 0, "h": 0},
            "visual_hash": _hash("", {}),
            "src_hash": "",
            "error": "no_input",
        }
    sig["url"] = url
    sig["selector"] = selector
    return sig