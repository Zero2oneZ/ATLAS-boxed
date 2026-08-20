"""The SVG primitive — defaults to an SVG loaded with depth + color value, stacked.

Our svg primitive (svg_emit.py + layer_cache.py) is the typed-layer SVG·.bb: each
<atlas:layer z="N"> carries color (OKLCH) + transform + opacity, stacked by depth.
This module makes that the DEFAULT, self-describing form: an SVG where EVERY element
carries its depth (data-z) and its color value (data-color), the depths are stacked
in <g class="depth"> groups, and the raster — all the pixels of all the colors at
that depth — is the <image> inside each depth group.

So the SVG IS the depth+color volume:
  - load it → read data-z + data-color off every element (no external manifest needed)
  - the <image> per depth = every pixel of every color at that z, stacked across z
  - the <rect>/<text>/<line> per depth = the structured depth+color values on top
  - the WebGL compositor (webgl_compositor.js) can read depth+color straight from the DOM

This is the default emit: emit_depth_color_svg(records, page_cids) → the canonical SVG.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

try:
    from svg_emit import _oklch, _conf_stroke, _esc, SVGNS, ATLASNS
except ImportError:
    from .svg_emit import _oklch, _conf_stroke, _esc, SVGNS, ATLASNS  # type: ignore

DOC_TYPE = "depth-color-svg"   # the default primitive


def emit_depth_color_svg(records: list[dict], page_w: int = 1000, page_h: int = 1414,
                         page_cids: dict | None = None) -> str:
    """The default SVG primitive: every element carries data-z (depth) + data-color
    (its OKLCH value); depths stack in <g class="depth" data-z="N"> groups; the raster
    (all pixels of all colors at that depth) is the <image> in each group."""
    cids = page_cids or {}
    pages = sorted({r.get("page", 0) for r in records})
    # index records by page
    by_page: dict[int, list[dict]] = {}
    for r in records:
        by_page.setdefault(r.get("page", 0), []).append(r)

    parts = [f'<svg xmlns="{SVGNS}" xmlns:atlas="{ATLASNS}" '
             f'viewBox="0 0 {page_w} {page_h}" data-type="{DOC_TYPE}">']
    for z in pages:
        parts.append(f'  <g class="depth" data-z="{z}" data-color="depth">')
        # the raster — every pixel of every color at this depth
        cid = cids.get(z)
        if cid:
            parts.append(
                f'    <image href="cid:{_esc(cid)}" x="0" y="0" width="{page_w}" '
                f'height="{page_h}" data-z="{z}" data-color="raster" '
                f'data-label="page_raster" opacity="0.6"/>')
        # the structured depth+color values on top of the pixels
        for r in by_page.get(z, []):
            if r["kind"] != "ELEM" or r["variant"] in ("page",):
                continue
            l, t, rgt, b = r["bbox"]
            if rgt <= l or b <= t:
                continue
            dash, width = _conf_stroke(r["confidence"])
            color = _oklch(r["variant"], r["confidence"])
            parts.append(
                f'    <rect x="{l}" y="{t}" width="{rgt-l}" height="{b-t}" fill="none" '
                f'stroke="{color}" stroke-width="{width}" stroke-dasharray="{dash}" '
                f'data-z="{z}" data-color="{color}" data-label="{_esc(r["variant"])}" '
                f'data-conf="{r["confidence"]}" data-state="{_esc(r["state"])}"/>')
        parts.append('  </g>')
    parts.append('</svg>')
    return "\n".join(parts)


def load_depth_color_svg(svg_text: str) -> list[dict[str, Any]]:
    """Load the primitive: read depth (data-z) + color value (data-color) off every
    element. Proves the SVG is self-describing — no external manifest needed to know
    the depth+color stack. Returns a list of {tag, z, color, label, conf, bbox}."""
    root = ET.fromstring(svg_text)
    out = []
    for el in root.iter():
        z = el.get("data-z")
        color = el.get("data-color")
        if z is None:
            continue
        tag = el.tag.split("}")[-1]
        bbox = None
        if tag == "rect":
            try:
                bbox = (int(el.get("x", 0)), int(el.get("y", 0)),
                        int(el.get("x", 0)) + int(el.get("width", 0)),
                        int(el.get("y", 0)) + int(el.get("height", 0)))
            except Exception:
                bbox = None
        out.append({
            "tag": tag, "z": int(z), "color": color,
            "label": el.get("data-label", ""),
            "conf": int(el.get("data-conf", 0)) if el.get("data-conf") else None,
            "bbox": bbox,
        })
    return out


def depth_color_summary(svg_text: str) -> dict[str, Any]:
    """A quick self-description of the primitive: depths present, elements per depth,
    unique color values — the stack at a glance."""
    items = load_depth_color_svg(svg_text)
    depths = sorted({it["z"] for it in items})
    per_depth = {z: sum(1 for it in items if it["z"] == z) for z in depths}
    colors = sorted({it["color"] for it in items if it and it["color"] != "raster"})
    return {"type": DOC_TYPE, "depths": depths, "elements_per_depth": per_depth,
            "unique_color_values": len(colors), "total_elements": len(items)}