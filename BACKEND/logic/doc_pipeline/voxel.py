"""Voxel mapping + background removal + raster-as-texture — from values we already have.

We hold BOTH the pixel colors (L0 page raster) AND the structure (L3 bbox / label /
confidence / page). A flat 2D pipeline can't combine them; we can:

  1. BACKGROUND REMoval — the L3 bboxes say which pixels ARE content. Their complement
     is background. A mask = coverage of content bboxes; the shader multiplies the
     raster by it → background gone in one pass, no ML.
  2. VOXEL MAPPING — `page` becomes the z-axis. A multi-page doc is a 3D volume; an L3
     record is a 3D box (x, y, page-z, w, h, depth). A field that recurs across pages
     is a VOXEL COLUMN you can slice through.
  3. IMAGE AS TEXTURE SHADER VALUE — the rasters are a texture array (one slice per
     page); the L3 boxes are instanced 3D quads carrying label-color + confidence-
     opacity. The fragment shader samples texture(pageArray, vec3(uv, z)) * mask *
     labelColor * opacity — the pixels are the texture, the structure is the uniforms.

Pure-Python proof (no numpy/PIL needed): masks, voxel scene, cross-page field columns.
The GPU realization is doc_voxel.wgsl (well-formed; not compiled in this dep-free env).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

try:
    from svg_emit import _hue
except ImportError:
    from .svg_emit import _hue  # type: ignore

OKLCH_LIGHT = 0.78


def _oklch(label: str, conf: int, light: float = OKLCH_LIGHT) -> str:
    c = 0.04 + (conf / 255.0) * 0.13
    return f"oklch({light:.2f} {c:.3f} {_hue(label)})"


# ── 1. background removal via the bbox mask ──────────────────────────────────
def mask_from_records(records: list[dict], w: int, h: int, page: int,
                       page_w: int = 1000, page_h: int = 1414) -> list[list[int]]:
    """A w×h coverage mask: 1 inside any content ELEM bbox on `page`, 0 elsewhere.
    The bbox [0,1000) space is scaled to the mask resolution. This is the alpha the
    shader multiplies the raster by to remove background."""
    mask = [[0] * w for _ in range(h)]
    sx, sy = w / page_w, h / page_h
    for r in records:
        if r.get("page") != page or r["kind"] != "ELEM" or r["variant"] in ("page",):
            continue
        l, t, rgt, b = r["bbox"]
        if rgt <= l or b <= t:
            continue
        x0, y0 = int(l * sx), int(t * sy)
        x1, y1 = min(w, int(rgt * sx)), min(h, int(b * sy))
        for y in range(max(0, y0), y1):
            row = mask[y]
            for x in range(max(0, x0), x1):
                row[x] = 1
    return mask


def coverage(mask: list[list[int]]) -> float:
    flat = [c for row in mask for c in row]
    return sum(flat) / len(flat) if flat else 0.0


def write_ppm(path: str, mask: list[list[int]], label: str = "mask"):
    """Write a viewable PGM (background=black, content=white). No PIL needed."""
    h, w = len(mask), len(mask[0]) if mask else 0
    with open(path, "w") as f:
        f.write(f"P2\n{w} {h}\n255\n")
        for row in mask:
            f.write(" ".join("255" if c else "0" for c in row) + "\n")


def synthetic_raster(w: int, h: int) -> list[list[int]]:
    """A fake page raster (a gradient + a content block) for the proof, since we have
    no real L0 pixels in the test env. In production this is the OvisOCR2 input scan."""
    r = [[0] * w for _ in range(h)]
    for y in range(h):
        for x in range(w):
            r[y][x] = (x * 255 // max(1, w - 1) + y * 255 // max(1, h - 1)) // 2
    return r


def apply_mask(raster: list[list[int]], mask: list[list[int]]) -> list[list[int]]:
    """The background-removal op: raster × mask. Background pixels → 0. This is what
    the fragment shader does in one pass (texture * maskCoverage)."""
    return [[raster[y][x] * mask[y][x] for x in range(len(raster[0]))] for y in range(len(raster))]


def raster_bg_removed_ratio(raster: list[list[int]]) -> float:
    """Fraction of pixels zeroed = background removed."""
    flat = [c for row in raster for c in row]
    return sum(1 for v in flat if v == 0) / len(flat) if flat else 0.0


# ── 2. voxel mapping — page is the z-axis ────────────────────────────────────
@dataclass
class VoxelBox:
    label: str
    page: int
    box3d: tuple[float, float, float, float, float, float]  # x, y, z, w, h, d
    color: str          # oklch(label)
    opacity: float      # confidence / 255
    record_id: str


def voxel_scene(records: list[dict], page_z_step: float = 1.0,
                page_cids: dict | None = None) -> dict[str, Any]:
    """Stack the pages into a 3D volume. Each content ELEM → a 3D box at z = page*step.
    The page rasters become a texture-array manifest (one slice per page)."""
    instances: list[VoxelBox] = []
    pages = sorted({r.get("page", 0) for r in records})
    for r in records:
        if r["kind"] != "ELEM" or r["variant"] in ("page",):
            continue
        l, t, rgt, b = r["bbox"]
        if rgt <= l or b <= t:
            continue
        instances.append(VoxelBox(
            label=r["variant"], page=r["page"],
            box3d=(float(l), float(t), float(r["page"] * page_z_step),
                   float(rgt - l), float(b - t), page_z_step),
            color=_oklch(r["variant"], r["confidence"]),
            opacity=r["confidence"] / 255.0,
            record_id=r["id"].hex(),
        ))
    return {
        "pages": pages, "page_count": len(pages), "page_z_step": page_z_step,
        "texture_array": [{"page": p, "cid": (page_cids or {}).get(p)} for p in pages],
        "instances": [v.__dict__ for v in instances],
        "instance_count": len(instances),
        "bounds": (0.0, 0.0, 0.0, 1000.0, 1414.0, (max(pages) + 1) * page_z_step if pages else 0.0),
    }


# ── 3. field columns — a label across pages is a voxel column ────────────────
def field_columns(records: list[dict]) -> list[dict]:
    """Group content ELEMs by label across pages. A label on >1 page → a voxel column
    (an anchor x,y spanning a z-range). This is the 'map voxel' payoff: a field that
    recurs through the archive is a 3D structure you can slice, not 50 separate marks."""
    groups: dict[str, list[dict]] = {}
    for r in records:
        if r["kind"] != "ELEM" or r["variant"] in ("page",):
            continue
        groups.setdefault(r["variant"], []).append(r)
    cols = []
    for label, recs in groups.items():
        pages = sorted({r["page"] for r in recs})
        cxs = [(r["bbox"][0] + r["bbox"][2]) / 2 for r in recs]
        cys = [(r["bbox"][1] + r["bbox"][3]) / 2 for r in recs]
        anchor = (sum(cxs) / len(cxs), sum(cys) / len(cys))
        cols.append({
            "label": label, "pages": pages, "page_count": len(pages),
            "anchor": anchor, "z_range": (min(pages), max(pages)),
            "is_column": len(pages) > 1,   # recurs across pages → a voxel column
            "color": _oklch(label, max(r["confidence"] for r in recs)),
        })
    cols.sort(key=lambda c: (-c["page_count"], c["label"]))
    return cols


# ── the GPU realization (texture × mask × labelColor × opacity) ──────────────
# See doc_voxel.wgsl for the fragment shader that does background removal + 3D
# instanced textured voxels in one pass. Pure data here; the shader is the render.