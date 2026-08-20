"""component_studio/generator.py · Ollama wrapper for SVG component generation.

Uses local models:
  - qwen3.5:0.8b  → text-to-SVG component generation
  - qwen3-vl:2b   → image understanding / OCR substitute (OvisOCR2 stand-in)

ATH-MaaS integration is a stub — for now routes directly to ollama on z21.
"""

import json, os, re, subprocess, urllib.request, urllib.error

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
DEFAULT_TEXT_MODEL = "qwen3.5:0.8b"
DEFAULT_VISION_MODEL = "qwen3-vl:2b"


def _ollama_generate(model: str, prompt: str, system: str = "", images: list = None, timeout: int = 120) -> str:
    """Call ollama /api/generate. Returns raw text response."""
    payload = {
        "model": model,
        "prompt": prompt,
        "system": system or "You are a helpful assistant.",
        "stream": False,
        "options": {"temperature": 0.3, "num_predict": 2048}
    }
    if images:
        payload["images"] = images
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(f"{OLLAMA_HOST}/api/generate",
                                 data=data, headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            return result.get("response", "")
    except Exception as e:
        return f"[ERROR: ollama call failed: {e}]"


def generate_svg_component(prompt: str, model: str = DEFAULT_TEXT_MODEL) -> dict:
    """Generate a stackable SVG component from a text prompt.

    Returns {name, svg_body, width, height, generated_by, prompt}.
    """
    system = (
        "You are an SVG component generator. "
        "Given a user description, emit ONLY a raw SVG <g> element (no <svg> wrapper, no markdown fences). "
        "The <g> must be self-contained with all shapes, text, and styles inside it. "
        "Use viewBox=\"0 0 W H\" on the <g> if needed. "
        "Include a <!-- component_meta:{\"name\":\"...\",\"width\":200,\"height\":200} --> comment at the top."
    )
    full_prompt = f"Create an SVG component for: {prompt}\n\nOutput ONLY the raw <g> SVG element."
    raw = _ollama_generate(model, full_prompt, system=system)

    # Extract SVG <g> element
    svg_match = re.search(r"(<g[\s\S]*?</g>)", raw)
    if not svg_match:
        # Fallback: wrap whatever we got in a <g>
        svg_body = f"<g viewBox=\"0 0 200 200\"><text x=\"10\" y=\"20\" fill=\"#999\">{raw[:200]}</text></g>"
        name = "generated-component"
        width, height = 200, 200
    else:
        svg_body = svg_match.group(1)
        # Try to extract meta comment
        meta_match = re.search(r"<!--\s*component_meta:(\{.*?\})\s*-->", raw)
        if meta_match:
            try:
                meta = json.loads(meta_match.group(1))
                name = meta.get("name", "generated-component")
                width = meta.get("width", 200)
                height = meta.get("height", 200)
            except Exception:
                name, width, height = "generated-component", 200, 200
        else:
            name, width, height = "generated-component", 200, 200

    return {
        "name": name,
        "svg_body": svg_body,
        "width": int(width),
        "height": int(height),
        "generated_by": model,
        "prompt": prompt,
    }


def describe_image(image_path: str, model: str = DEFAULT_VISION_MODEL) -> str:
    """Use vision model to describe an image. Returns description text.
    Falls back to text-only if vision model unavailable.
    """
    import base64
    try:
        with open(image_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("utf-8")
    except Exception as e:
        return f"[ERROR reading image: {e}]"

    system = "You are a visual analysis engine. Describe what you see concisely in 2-3 sentences, focusing on visual elements, colors, shapes, and layout."
    prompt = "Describe this image so an SVG artist could recreate it:"
    raw = _ollama_generate(model, prompt, system=system, images=[b64], timeout=180)
    if raw.startswith("[ERROR"):
        return "[Vision model unavailable — falling back to text-only generation]"
    return raw.strip()


def generate_from_image(image_path: str, extra_prompt: str = "", text_model: str = DEFAULT_TEXT_MODEL, vision_model: str = DEFAULT_VISION_MODEL) -> dict:
    """Two-pass generation: image → description → SVG component."""
    description = describe_image(image_path, model=vision_model)
    combined_prompt = f"Based on this image description: {description}\n\nAdditional request: {extra_prompt}".strip()
    if description.startswith("[ERROR") or description.startswith("[Vision model unavailable"):
        combined_prompt = extra_prompt or "Generate a simple abstract SVG component."
    return generate_svg_component(combined_prompt, model=text_model)


# ── ATH-MaaS stub ──────────────────────────

class ATHMaaSCompute:
    """Stub for ATH-MaaS compute scheduling. For now routes directly to local ollama.
    Future: queue jobs, GPU leasing, batch scheduling."""

    @staticmethod
    def schedule_generate(prompt: str, priority: int = 1) -> dict:
        """Schedule a generation job. Returns result synchronously for now."""
        return generate_svg_component(prompt)

    @staticmethod
    def schedule_vision(image_path: str) -> dict:
        return {"description": describe_image(image_path)}
