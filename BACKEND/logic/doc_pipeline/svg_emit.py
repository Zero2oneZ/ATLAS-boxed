"""Emit L3 doc records as a typed-layer SVG·.bb document for `web/svgbb_runtime.js`.

The SVG·.bb algorithm (from docs/SVG_BB_CAPABILITY_PROTOCOL_2026-07-22.md +
web/svgbb_runtime.js + rust/nixstring_transformer/src/layer.rs):

  A document = a stack of <atlas:layer type="render|style|op|state" z="N"> elements.
  z-order IS op-order. assemble() sorts by z, folds style→CSS, resolves {op.X}
  bindings against the store, and paints render layers (each = color[opacity+blend]
  + transform[translate/rotate/scale]) into one <g>. Layers are content-addressed
  references, not inlined weight.

This emitter turns unpacked L3 records (from bb_record.read_blob / unpack_record)
into that stack so the doc canvas paints client-side with stacked color/depth/
transform — reusing svgbb_runtime.js, no new renderer:

  Z0  render  page raster (referenced by CID)
  Z10 render  bbox quads  — one <rect> per ELEM (color=OKLCH(label), dash/width=confidence)
  Z20 render  projection graph — <line> from each projection node to its source bboxes
  Z30 render  text labels (SVG ≠ WebGL, so text-in-SVG honors the "no text in WebGL" rule)
  Z40 style   chrome CSS

The bbox [0,1000) space maps to the viewBox with one scale (the layer transform).
Run: see test_svg_emit.py.
"""
from __future__ import annotations

import hashlib

SVGNS = "http://www.w3.org/2000/svg"
ATLASNS = "https://nixstring/atlas"

# label → stable OKLCH hue (the color encoding; plug nixstring's palette here).
# chroma tracks confidence as a SECOND channel, but confidence also gets a redundant
# dash/width channel so it reads under deuteranopia and in a screenshot — never color alone.
_LABEL_HUES = {
    "pol_num": 250, "named_in": 145, "eff_date": 95, "carrier": 200,
    "limit": 30, "endorse": 320, "table": 160, "formula": 270,
    "para": 220, "img_reg": 60, "page": 0, "renewal": 12,
}


def _hue(label: str) -> float:
    if label in _LABEL_HUES:
        return _LABEL_HUES[label]
    return int.from_bytes(hashlib.blake2b(label.encode(), digest_size=2).digest(), "big") % 360


def _oklch(label: str, conf: int, light: float = 0.78) -> str:
    """label→hue, confidence→chroma. Low confidence desaturates toward grey."""
    h = _hue(label)
    c = 0.04 + (conf / 255.0) * 0.13      # 0.04..0.17
    return f"oklch({light:.2f} {c:.3f} {h})"


def _conf_stroke(conf: int) -> tuple[str, float]:
    """redundant channel: dash pattern + width from confidence."""
    if conf >= 200:
        return "none", 1.8                       # solid, thick — high confidence
    if conf >= 128:
        return "6 3", 1.2                        # medium
    return "2 3", 0.7                            # dashed, thin — low confidence


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _cx(r: dict) -> float:
    l, t, rgt, b = r["bbox"]
    return (l + rgt) / 2.0


def _cy(r: dict) -> float:
    l, t, rgt, b = r["bbox"]
    return (t + b) / 2.0


def emit_svgbb(records: list[dict], page_w: int = 1000, page_h: int = 1414,
               page: int = 0, page_cid: str | None = None) -> str:
    """Emit one page's L3 records as a typed-layer SVG·.bb document string.

    `records` = unpacked record dicts (from bb_record.unpack_record / read_blob),
    filtered to the requested page. `page_cid` references the L0 raster by CID
    (never inlined) — matches the protocol's "raster referenced by CID" rule.
    """
    page_recs = [r for r in records if r.get("page") == page]
    elems = [r for r in page_recs if r["kind"] == "ELEM" and r["variant"] not in ("page",)]
    # projection nodes are ELEM with transitions pointing at sources (L4→L3 edges)
    # identify them: their transitions match some other record's id prefix
    id_prefix = {}
    for r in page_recs:
        id_prefix[r["id"][:4]] = r
    projections = []
    for r in elems:
        srcs = [id_prefix[t] for t in r["transitions"] if any(t) and t in id_prefix]
        if srcs:
            projections.append((r, srcs))

    layers = []

    # Z0 — page raster, referenced by CID (inert weight stays out of the file)
    if page_cid:
        layers.append((0, "render",
            f'<image href="cid:{_esc(page_cid)}" x="0" y="0" width="{page_w}" '
            f'height="{page_h}" opacity="0.55" style="mix-blend-mode:normal"/>'))

    # Z10 — bbox quads: one <rect> per ELEM. color=OKLCH(label), dash/width=confidence.
    rects = []
    for r in elems:
        l, t, rgt, b = r["bbox"]
        if rgt <= l or b <= t:
            continue
        dash, width = _conf_stroke(r["confidence"])
        stroke = _oklch(r["variant"], r["confidence"])
        rects.append(
            f'<rect x="{l}" y="{t}" width="{rgt-l}" height="{b-t}" fill="none" '
            f'stroke="{stroke}" stroke-width="{width}" '
            f'stroke-dasharray="{dash}" data-do="select {page}" '
            f'data-label="{_esc(r["variant"])}" data-conf="{r["confidence"]}" '
            f'data-state="{_esc(r["state"])}"/>'
        )
    if rects:
        layers.append((10, "render", "\n    ".join(rects)))

    # Z20 — projection graph: lines from a projection anchor to each source bbox.
    # This is the Z2 audit surface — click an L4 output, see every source it was pulled from.
    lines = []
    for i, (proj, srcs) in enumerate(projections):
        ax = page_w - 60
        ay = 120 + i * 70
        label = proj["variant"]
        lines.append(
            f'<circle cx="{ax}" cy="{ay}" r="5" fill="{_oklch(label, proj["confidence"])}"/>'
            f'<text x="{ax+10}" y="{ay+4}" font-size="14" fill="{_oklch(label, proj["confidence"], 0.9)}">'
            f'{_esc(label)}</text>')
        for s in srcs:
            sx, sy = _cx(s), _cy(s)
            lines.append(
                f'<line x1="{ax}" y1="{ay}" x2="{sx:.1f}" y2="{sy:.1f}" '
                f'stroke="{_oklch(s["variant"], s["confidence"], 0.62)}" '
                f'stroke-width="0.8" stroke-dasharray="3 3" opacity="0.5"/>')
    if lines:
        layers.append((20, "render", "\n    ".join(lines)))

    # Z30 — text labels (SVG, not WebGL — the "no editable text in WebGL" rule holds)
    texts = []
    for r in elems:
        l, t, rgt, b = r["bbox"]
        if rgt <= l or b <= t or r["variant"] in ("page",):
            continue
        texts.append(
            f'<text x="{l+3}" y="{t+13}" font-size="11" '
            f'fill="{_oklch(r["variant"], r["confidence"], 0.92)}">'
            f'{_esc(r["variant"])}</text>')
    if texts:
        layers.append((30, "render", "\n    ".join(texts)))

    # Z40 — chrome CSS (style layer)
    css = (
        "rect:hover { stroke-width: 3.0; } "
        "text { font-family: 'SF Mono', Consolas, monospace; pointer-events: none; } "
        "line { pointer-events: none; } "
        ".chrome { backdrop-filter: blur(6px); }"
    )
    layers.append((40, "style", css))

    # sort by z (depth) — z-order IS op-order
    layers.sort(key=lambda L: L[0])

    body = "\n  ".join(
        f'<atlas:layer type="{typ}" z="{z}">{frag}</atlas:layer>'
        if typ != "style" else
        f'<atlas:layer type="style" z="{z}"><![CDATA[{frag}]]></atlas:layer>'
        for z, typ, frag in layers
    )
    return (
        f'<svg xmlns="{SVGNS}" xmlns:atlas="{ATLASNS}" '
        f'width="{page_w}" height="{page_h}" viewBox="0 0 {page_w} {page_h}">\n  '
        f'{body}\n</svg>'
    )


def emit_svgbb_multi(records: list[dict], page_w: int = 1000, page_h: int = 1414,
                     page_cids: dict | None = None) -> list[str]:
    """Emit one SVG·.bb doc per page. Each is independently mountable (the plug:
    `<img>` = inert, inline = live)."""
    cids = page_cids or {}
    pages = sorted({r.get("page", 0) for r in records})
    return [emit_svgbb(records, page_w, page_h, page=p, page_cid=cids.get(p)) for p in pages]


def compose_svgbb(typed_doc: str) -> str:
    """Flatten a typed-layer SVG·.bb doc into a plain, directly-viewable SVG.

    This is the LayerCompositor (`rust/nixstring_transformer/src/layer.rs`)
    `LayerStack::compose()` equivalent in Python: drop the <atlas:layer> wrappers,
    keep the z-ordered passes — style → <style>, render → unwrapped into one <g> —
    so a browser opening the file paints it immediately (no svgbb_runtime mount
    needed). The typed-layer doc is the live/mountable form; this is the
    inert/pre-composed form. Same algorithm, two mount modes (the plug)."""
    import re
    # pull viewBox/width/height off the root
    vb = re.search(r'viewBox="([^"]+)"', typed_doc)
    w = re.search(r'width="(\d+)"', typed_doc)
    h = re.search(r'height="(\d+)"', typed_doc)
    # extract layers in document order (emit_svgbb already z-sorts them)
    layers = re.findall(
        r'<atlas:layer type="(\w+)" z="(-?\d+)">(.*?)</atlas:layer>',
        typed_doc, flags=re.DOTALL)
    style_css = ""
    paint = []
    for typ, z, frag in layers:
        if typ == "style":
            # strip the CDATA wrapper if present
            style_css += re.sub(r'^<!\[CDATA\[(.*)\]\]>$', r'\1', frag.strip(), flags=re.DOTALL)
        elif typ == "render":
            paint.append(frag.strip())
    head = (
        f'<svg xmlns="{SVGNS}" '
        f'width="{w.group(1) if w else 1000}" height="{h.group(1) if h else 1414}" '
        f'viewBox="{vb.group(1) if vb else "0 0 1000 1414"}">'
    )
    style = f'<style>{style_css}</style>' if style_css else ""
    body = "\n  ".join(paint)
    return f'{head}\n  {style}\n  <g>\n  {body}\n  </g>\n</svg>'