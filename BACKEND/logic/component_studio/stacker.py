"""component_studio/stacker.py · Compose multiple SVG components into a stacked document.

Each component is a self-contained <g>. A stack wraps them in an <svg> with
<g transform="translate(x,y)"> positioning. Components can overlap; z-order is
determined by list order (later = higher).
"""

import json, re
import store


def extract_svg_g(svg_text: str) -> str:
    """If the input already contains a <g>, extract it. Otherwise wrap in <g>."""
    m = re.search(r"(<g\b[\s\S]*?</g>)", svg_text)
    if m:
        return m.group(1)
    # Wrap raw SVG content in a <g>
    return f"<g>{svg_text}</g>"


def compose(placements: list[dict], width: int = 800, height: int = 600) -> str:
    """Build a composite SVG from placements.

    placements = [{"component_id": str, "x": int, "y": int, "z": int}, ...]
    z determines paint order (ascending = back to front).
    """
    # Sort by z ascending
    placements_sorted = sorted(placements, key=lambda p: p.get("z", 0))

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" data-type="component-stack">',
        '  <defs>',
        '    <style>.component-group { overflow: visible; } </style>',
        '  </defs>',
    ]

    for p in placements_sorted:
        cid = p.get("component_id")
        x = p.get("x", 0)
        y = p.get("y", 0)
        comp = store.get_component(cid)
        if not comp:
            continue
        svg_body = extract_svg_g(comp.get("svg_body", ""))
        # Sanitize: remove any xmlns declarations from inner SVGs
        svg_body = re.sub(r'\sxmlns="[^"]*"', '', svg_body)
        # Ensure the <g> has a class and data attributes
        if svg_body.startswith("<g"):
            svg_body = svg_body[:2] + f' class="component-group" data-component-id="{cid}" data-x="{x}" data-y="{y}"' + svg_body[2:]
        parts.append(f'  <g transform="translate({x}, {y})" data-z="{p.get("z",0)}">')
        parts.append("    " + svg_body)
        parts.append("  </g>")

    parts.append("<!-- stack_meta: " + json.dumps({"placements": placements, "width": width, "height": height}) + " -->")
    parts.append("</svg>")
    return "\n".join(parts)


def decompose(svg_text: str) -> list[dict]:
    """Extract placements from a composed stack SVG."""
    m = re.search(r"<!--\s*stack_meta:\s*(\{.*?\})\s*-->", svg_text, re.S)
    if m:
        try:
            meta = json.loads(m.group(1))
            return meta.get("placements", [])
        except Exception:
            pass
    # Fallback: scrape transform attributes
    placements = []
    for g_match in re.finditer(r'<g\s+transform="translate\(([-\d.]+),\s*([-\d.]+)\)"[^>]*data-component-id="([^"]+)"', svg_text):
        x, y, cid = g_match.groups()
        placements.append({"component_id": cid, "x": int(float(x)), "y": int(float(y)), "z": 0})
    return placements


def preview_stack(placements: list[dict], width: int = 800, height: int = 600) -> str:
    """Same as compose but returns a minimal HTML wrapper for preview."""
    svg = compose(placements, width=width, height=height)
    return f"""
<!doctype html>
<html><head><meta charset="utf-8"><title>Stack Preview</title></head>
<body style="margin:0;background:#0b0f14;display:flex;align-items:center;justify-content:center;height:100vh;">
{svg}
</body></html>
"""
