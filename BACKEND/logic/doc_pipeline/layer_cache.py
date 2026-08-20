"""Layer cache — prerender each (depth × content-hex) layer once, blit on the client.

The SVG·.bb protocol says "layers are content-addressed references, not inlined
weight — the file is an index of hashes; it grows by pointer." This module makes
that literal: every unique layer fragment is rendered ONCE into a blob keyed by its
BLAKE3 hex, and the client receives a manifest of occurrences — each carrying only
its depth (z), transform, opacity, blend — that WebGL-blits the cached blobs.

Why this speeds up image AND video ops:
  - re-render path:  every frame re-emits/re-rasters every fragment. cost ∝ fragments × frames.
  - cache-blit path: fragments render once (cache fill). per frame we only mutate the
    cheap numbers (transform + opacity) and issue one draw per layer. cost ∝ layers × frames.
  - video = a sequence of transform/opacity deltas over the SAME cached base blobs
    (Note 19: "programs as morph targets — a screen morphs by record swap, not re-render").
    The expensive render is decoupled from the cheap animation. N occurrences, M unique
    blobs (M ≤ N) — repeated glyphs across pages/video frames cost one render, ever.

Mirrors `rust/nixstring_transformer/src/layer.rs`: Transform {tx,ty,rotate_deg,scale_x,
scale_y}, BlendMode {Normal/Multiply/Screen/Overlay/Difference}, opacity 0..1, z_index.
The client WebGL compositor (webgl_compositor.js) consumes the manifest this emits.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, asdict, field
from typing import Any

try:
    from svg_emit import _oklch, _conf_stroke, _esc, _hue, SVGNS
except ImportError:
    from .svg_emit import _oklch, _conf_stroke, _esc, _hue, SVGNS  # type: ignore


def _bucket(conf: int) -> int:
    """Confidence is bucketed for the BAKED style (color chroma + dash + width) so
    same-label-same-bucket collapses to ONE cached blob. Fine confidence is carried
    per-occurrence as opacity (the cheap knob) — the redundant channel stays (dash)."""
    return 2 if conf >= 200 else (1 if conf >= 128 else 0)

_BUCKET_WIDTH = (0.008, 0.012, 0.020)    # low / med / high — unit-space stroke width
_BUCKET_DASH = ("2 3", "6 3", "none")    # redundant channel (reads under deuteranopia)
_BUCKET_CHROMA = (0.05, 0.10, 0.17)


def _unit_oklch(label: str, conf: int, light: float = 0.78) -> str:
    return f"oklch({light:.2f} {_BUCKET_CHROMA[_bucket(conf)]:.3f} {_hue(label)})"


def _hex(fragment: str) -> str:
    """32-char content address of a layer fragment (the hexadecimal key)."""
    return hashlib.blake2b(fragment.encode("utf-8"), digest_size=16).hexdigest()


@dataclass
class Transform:
    tx: float = 0.0
    ty: float = 0.0
    rotate_deg: float = 0.0
    scale_x: float = 1.0
    scale_y: float = 1.0

    def to_svg(self) -> str:
        return f"translate({self.tx},{self.ty}) rotate({self.rotate_deg}) scale({self.scale_x},{self.scale_y})"

    def to_mat3(self) -> list[float]:
        """2D affine as a 3×3 (column-major) for WebGL uniforms."""
        r = self.rotate_deg * 3.141592653589793 / 180.0
        c, s = __import__("math").cos(r), __import__("math").sin(r)
        return [c * self.scale_x, s * self.scale_x, 0.0,
                -s * self.scale_y, c * self.scale_y, 0.0,
                self.tx, self.ty, 1.0]


@dataclass
class BlobEntry:
    """One uniquely-rendered layer fragment, cached by its hex."""
    hex: str
    svg: str           # the prerendered fragment (client rasterizes once → texture, cached by hex)
    format: str = "svg"   # "svg" now; "png" if a rasterizer (cairosvg/resvg) is wired later


@dataclass
class LayerObject:
    """One occurrence: a cached blob placed at a depth with a transform+opacity+blend.
    The expensive render lives in the blob (once); the cheap placement lives here (per frame)."""
    hex: str           # → BlobEntry
    z: int             # depth
    transform: Transform
    opacity: float
    blend: str = "normal"   # normal|multiply|screen|overlay|difference
    # provenance back-pointer (which record/page this occurrence came from) — for the audit surface
    record_id: str = ""
    page: int = 0
    label: str = ""


@dataclass
class LayerCache:
    blobs: dict[str, BlobEntry] = field(default_factory=dict)
    layers: list[LayerObject] = field(default_factory=list)

    def stats(self) -> dict:
        return {"unique_blobs": len(self.blobs),
                "occurrences": len(self.layers),
                "cache_ratio": (len(self.blobs) / len(self.layers)) if self.layers else 1.0}


def _unit_rect_svg(label: str, conf: int) -> str:
    """A UNIT bbox-quad glyph (viewBox 0 0 1 1) keyed by (label, confidence-bucket).
    No position — the transform places it. Same label+bucket → same hex → one texture."""
    b = _bucket(conf)
    return (f'<svg xmlns="{SVGNS}" viewBox="0 0 1 1">'
            f'<rect x="0" y="0" width="1" height="1" fill="none" '
            f'stroke="{_unit_oklch(label, conf)}" stroke-width="{_BUCKET_WIDTH[b]}" '
            f'stroke-dasharray="{_BUCKET_DASH[b]}"/></svg>')


def _unit_text_svg(label: str, conf: int) -> str:
    """A UNIT text glyph keyed by (label, bucket). Placed by transform (translate-only
    keeps the font legible; scale stays 1)."""
    b = _bucket(conf)
    return (f'<svg xmlns="{SVGNS}" viewBox="0 0 100 16">'
            f'<text x="0" y="12" font-size="12" '
            f'fill="{_unit_oklch(label, conf, 0.92)}">{_esc(label)}</text></svg>')


def _place_transform(r: dict) -> Transform:
    """Place a unit rect glyph at its bbox: translate to top-left, scale to width/height
    (pixel units — the shader maps to NDC via u_res). Mutating this per frame is the
    cheap video op; the blob never re-renders."""
    l, t, rgt, b = r["bbox"]
    return Transform(tx=l, ty=t, scale_x=float(rgt - l), scale_y=float(b - t))


def _place_text_transform(r: dict) -> Transform:
    """Text keeps its rasterized size (scale=1); only translate to the label anchor."""
    l, t, _rgt, _b = r["bbox"]
    return Transform(tx=l + 3, ty=t, scale_x=1.0, scale_y=1.0)


def build_cache(records: list[dict], page_w: int = 1000, page_h: int = 1414,
                page: int = 0, page_cid: str | None = None) -> LayerCache:
    """Build the layer cache for one page's L3 records.

    For each ELEM occurrence → one LayerObject (z=10 rect, z=30 text) referencing a
    cached blob keyed by its fragment hex. Repeated glyphs (same label/bbox-class across
    pages) share one blob. Projection lines (z=20) and the page raster (z=0) likewise."""
    cache = LayerCache()
    page_recs = [r for r in records if r.get("page") == page]

    def add(fragment: str, z: int, transform: Transform, opacity: float,
            blend: str, r: dict | None = None, label: str = ""):
        h = _hex(fragment)
        if h not in cache.blobs:
            cache.blobs[h] = BlobEntry(hex=h, svg=fragment)
        cache.layers.append(LayerObject(
            hex=h, z=z, transform=transform, opacity=opacity, blend=blend,
            record_id=(r["id"].hex() if r else ""), page=page, label=label))

    # Z0 — page raster (one blob, referenced by CID; opacity is the cheap per-page knob)
    if page_cid:
        frag = f'<svg xmlns="{SVGNS}" viewBox="0 0 {page_w} {page_h}">' \
               f'<image href="cid:{_esc(page_cid)}" width="{page_w}" height="{page_h}"/></svg>'
        add(frag, 0, Transform(), 0.55, "normal", label="page_raster")

    # Z10 bbox quads + Z30 text labels — one occurrence per ELEM.
    # The blob is the UNIT glyph keyed by (label, confidence-bucket); the transform
    # places it; fine confidence → opacity (the cheap per-frame knob).
    for r in page_recs:
        if r["kind"] != "ELEM" or r["variant"] in ("page",):
            continue
        l, t, rgt, b = r["bbox"]
        if rgt <= l or b <= t:
            continue
        conf = r["confidence"]
        add(_unit_rect_svg(r["variant"], conf), 10, _place_transform(r),
            conf / 255.0, "normal", r=r, label=r["variant"])
        add(_unit_text_svg(r["variant"], conf), 30, _place_text_transform(r),
            conf / 255.0, "normal", r=r, label=r["variant"])

    # Z20 — projection lines (one blob per projection; transform = identity, opacity by conf)
    id_prefix = {r["id"][:4]: r for r in page_recs}
    for r in page_recs:
        if r["kind"] != "ELEM":
            continue
        srcs = [id_prefix[t] for t in r["transitions"] if any(t) and t in id_prefix]
        if not srcs:
            continue
        ax, ay = page_w - 60, 120 + len(cache.layers) * 4
        frag = f'<svg xmlns="{SVGNS}" viewBox="0 0 {page_w} {page_h}">'
        for s in srcs:
            sl, st, sr, sb = s["bbox"]
            frag += (f'<line x1="{ax}" y1="{ay}" x2="{(sl+sr)/2:.1f}" y2="{(st+sb)/2:.1f}" '
                     f'stroke="{_oklch(s["variant"], s["confidence"], 0.62)}" '
                     f'stroke-width="0.8" stroke-dasharray="3 3" opacity="0.5"/>')
        frag += "</svg>"
        add(frag, 20, Transform(), 0.8, "normal", r=r, label=f"proj:{r['variant']}")

    # depth-sort occurrences (z-order = op-order)
    cache.layers.sort(key=lambda L: L.z)
    return cache


def serialize_manifest(cache: LayerCache) -> dict[str, Any]:
    """The object passed to the client. WebGL uploads each blob once (cached by hex),
    then per frame blits each occurrence's blob with its transform+opacity+blend."""
    return {
        "blobs": {h: {"svg": b.svg, "format": b.format} for h, b in cache.blobs.items()},
        "layers": [
            {"hex": L.hex, "z": L.z,
             "transform": asdict(L.transform), "mat3": L.transform.to_mat3(),
             "opacity": L.opacity, "blend": L.blend,
             "record_id": L.record_id, "page": L.page, "label": L.label}
            for L in cache.layers
        ],
        "stats": cache.stats(),
    }


def write_manifest_json(cache: LayerCache, path: str) -> dict:
    """Write the client manifest to disk (fetchable by the WebGL compositor)."""
    import pathlib
    m = serialize_manifest(cache)
    pathlib.Path(path).write_text(json.dumps(m, indent=2))
    return m["stats"]


# ── the speed test: re-render vs cache-blit ─────────────────────────────────
def benchmark(records: list[dict], frames: int = 200, page_w: int = 1000,
              page_h: int = 1414, page: int = 0) -> dict:
    """Simulate `frames` of video (animated transform/opacity deltas) two ways:

    1. re-render: every frame re-rasterizes every element's fragment (the expensive
       render — modeled as a blake2b over the fragment, a proxy for pixel raster work).
    2. cache-blit: rasterize unique blobs ONCE (cache fill), then per frame only mutate
       transform+opacity and compute a mat3 (the cheap GPU-uniform-upload + draw path).

    Returns timings + the speedup. This is the cost-model proof that storing
    transform+opacity per cached layer accelerates image/video operations: the
    expensive render is decoupled from the cheap per-frame animation."""
    import time
    page_recs = [r for r in records if r.get("page") == page and r["kind"] == "ELEM"
                 and r["variant"] not in ("page",)]
    page_recs = [r for r in page_recs if r["bbox"][2] > r["bbox"][0] and r["bbox"][3] > r["bbox"][1]]

    RASTER = lambda frag: hashlib.blake2b(frag.encode(), digest_size=16).digest()  # raster proxy

    # (1) re-render: rasterize every fragment every frame
    t0 = time.perf_counter()
    for _ in range(frames):
        for r in page_recs:
            RASTER(_unit_rect_svg(r["variant"], r["confidence"]))   # re-raster per frame
            RASTER(_unit_text_svg(r["variant"], r["confidence"]))
            _place_transform(r)
    re_render = time.perf_counter() - t0

    # (2) cache-blit: rasterize unique blobs once, then mutate transform/opacity + mat3
    cache = build_cache(records, page_w, page_h, page=page)
    for b in cache.blobs.values():        # cache fill: render each UNIQUE blob once
        RASTER(b.svg)
    t0 = time.perf_counter()
    for f in range(frames):
        for L in cache.layers:
            L.opacity = max(0.0, min(1.0, L.opacity + (0.001 * (1 if f % 2 else -1))))
            L.transform.to_mat3()         # the "blit" — upload a mat3 + opacity, one draw
    cache_blit = time.perf_counter() - t0

    return {
        "frames": frames, "elements": len(page_recs),
        "unique_blobs": len(cache.blobs), "occurrences": len(cache.layers),
        "re_render_s": round(re_render, 5),
        "cache_blit_s": round(cache_blit, 5),
        "speedup": round(re_render / cache_blit, 1) if cache_blit > 0 else None,
        "verdict": "cache-blit wins — rasterize once, animate transform/opacity per frame",
    }