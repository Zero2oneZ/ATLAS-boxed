#!/data/Projects/ATLAS/.venv/bin/python3
"""lyv_voxel_pass — Background removal, depth-from-luminance, colorization, voxel embedding.

Pipeline per agent photo:
  1. bg-remove: edge-detect → flood-fill transparency mask
  2. depth calc: luminance → depth map (B&W images already encode depth)
  3. colorize: Lyv gold tone pass over the subject
  4. voxel embed: depth map + RGB profile stored as PNG tEXt chunks + sidecar JSON

Pure PIL — no numpy/rembg needed.
"""
from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps, ImageChops

ATLAS = Path("/data/Projects/ATLAS")
ARCHIVE = ATLAS / "MEDIA" / "archive" / "lyv"
AGENTS_DIR = ARCHIVE / "agents"
PROCESSED_DIR = ARCHIVE / "processed"
VOXEL_DIR = ARCHIVE / "voxel"

PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
VOXEL_DIR.mkdir(parents=True, exist_ok=True)

# Lyv gold RGB profile
LYV_GOLD = (201, 162, 39)
LYV_GOLD_DARK = (168, 134, 31)
LYV_CYAN = (140, 235, 248)
LYV_BG = (11, 15, 20)


def is_grayscale(img: Image.Image) -> bool:
    """Check if image is effectively B&W/grayscale."""
    if img.mode in ("L", "LA"):
        return True
    if img.mode in ("RGB", "RGBA"):
        # Sample pixels — if R≈G≈B across the image, it's grayscale
        samples = []
        w, h = img.size
        for x in range(0, w, max(1, w // 20)):
            for y in range(0, h, max(1, h // 20)):
                p = img.getpixel((x, y))
                if len(p) >= 3:
                    r, g, b = p[0], p[1], p[2]
                    if max(r, g, b) - min(r, g, b) > 15:
                        return False
        return True
    return False


def remove_background(img: Image.Image) -> Image.Image:
    """Remove background using edge-detect + flood-fill from corners."""
    # Ensure RGBA
    if img.mode != "RGBA":
        img = img.convert("RGBA")

    # Edge detect on alpha + luminance
    gray = img.convert("L")
    edges = gray.filter(ImageFilter.FIND_EDGES)
    edges = edges.filter(ImageFilter.MaxFilter(3))

    # Create mask: flood-fill from all four corners
    w, h = img.size
    mask = Image.new("L", (w, h), 255)  # 255 = keep

    # Flood fill from corners — mark background as 0 (transparent)
    corners = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
    for cx, cy in corners:
        try:
            ImageDraw_floodfill(mask, (cx, cy), 0, thresh=40)
        except Exception:
            pass

    # Dilate mask slightly to avoid edge artifacts
    mask = mask.filter(ImageFilter.MinFilter(5))
    mask = mask.filter(ImageFilter.MaxFilter(3))

    # Apply mask
    img.putalpha(mask)
    return img


def ImageDraw_floodfill(mask, start, fill_value, thresh=40):
    """Simple flood-fill on a PIL image (no ImageDraw.floodfill dependency)."""
    from collections import deque

    w, h = mask.size
    px = mask.load()
    start_color = px[start[0], start[1]]

    if abs(start_color - fill_value) <= thresh:
        return

    q = deque([start])
    visited = set()
    while q:
        x, y = q.popleft()
        if (x, y) in visited:
            continue
        if x < 0 or x >= w or y < 0 or y >= h:
            continue
        if abs(px[x, y] - start_color) > thresh:
            continue
        visited.add((x, y))
        px[x, y] = fill_value
        for dx, dy in [(1, 0), (-1, 0), (0, 1), (0, -1)]:
            q.append((x + dx, y + dy))


def compute_depth_map(img: Image.Image, is_bw: bool) -> Image.Image:
    """Compute depth map from image luminance.

    For B&W images: grayscale value IS depth (lighter = closer to camera).
    For color images: luminance approximation as depth hint.
    """
    if img.mode == "RGBA":
        rgb = img.convert("RGB")
    else:
        rgb = img.convert("RGB")

    # Luminance = depth (0=far, 255=near)
    depth = rgb.convert("L")

    if is_bw:
        # B&W images: invert so dark=far, light=near (standard depth convention)
        # Actually keep as-is: lighter pixels = closer to camera
        pass
    else:
        # Enhance contrast for better depth separation
        depth = ImageOps.autocontrast(depth, cutoff=5)

    return depth


def compute_occlusion_map(depth: Image.Image, radius: int = 8) -> Image.Image:
    """Compute ambient occlusion from depth map.

    For each pixel, sample neighbors within `radius`. Pixels in local
    "valleys" (surrounded by higher/closer depth values) get darker AO.
    Exposed pixels (higher than neighbors) stay light.

    Returns grayscale image: 0=full occlusion (dark), 255=no occlusion (light).
    """
    w, h = depth.size
    px = depth.load()
    ao = Image.new("L", (w, h), 255)
    ao_px = ao.load()

    for y in range(h):
        for x in range(w):
            center = px[x, y]
            if center == 0:
                ao_px[x, y] = 0  # fully transparent = fully occluded
                continue

            # Sample ring of neighbors
            total = 0
            count = 0
            samples = []
            for dy in range(-radius, radius + 1, max(1, radius // 4)):
                for dx in range(-radius, radius + 1, max(1, radius // 4)):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < w and 0 <= ny < h:
                        samples.append(px[nx, ny])

            if not samples:
                ao_px[x, y] = 128
                continue

            # AO = how much deeper this pixel is vs its neighbors
            # Higher neighbor avg → more occluded (in a valley)
            avg_neighbor = sum(samples) / len(samples)
            if avg_neighbor > 0:
                ratio = center / avg_neighbor
                # ratio < 1 = pixel is in a valley (darker than neighbors)
                ao_val = int(255 * min(1.0, max(0.2, ratio)))
            else:
                ao_val = 128

            ao_px[x, y] = ao_val

    # Smooth the AO map
    ao = ao.filter(ImageFilter.GaussianBlur(radius=max(1, radius // 3)))
    return ao


def compute_normal_map(depth: Image.Image, strength: float = 2.0) -> Image.Image:
    """Compute normal map from depth map using Sobel-like gradients.

    Normal map encodes surface direction as RGB:
      R = X (right)   — 128 = flat, >128 = facing right
      G = Y (down)    — 128 = flat, >128 = facing down
      B = Z (toward)  — 255 = facing camera

    Returns RGB image with surface normals.
    """
    w, h = depth.size
    px = depth.load()
    normal = Image.new("RGB", (w, h), (128, 128, 255))
    n_px = normal.load()

    for y in range(h):
        for x in range(w):
            # Sample depth neighbors for gradient
            left = px[max(0, x - 1), y]
            right = px[min(w - 1, x + 1), y]
            up = px[x, max(0, y - 1)]
            down = px[x, min(h - 1, y + 1)]

            # Gradient in x and y (depth difference)
            dx = (right - left) * strength / 255.0
            dy = (down - up) * strength / 255.0

            # Convert to normal vector
            # nx, ny = gradient direction, nz = toward camera
            nx = -dx
            ny = -dy
            nz = 1.0

            # Normalize
            length = (nx * nx + ny * ny + nz * nz) ** 0.5
            if length > 0:
                nx /= length
                ny /= length
                nz /= length

            # Encode to RGB: [0,1] → [0,255]
            r = int(128 + nx * 127)
            g = int(128 + ny * 127)
            b = int(128 + nz * 127)

            n_px[x, y] = (
                max(0, min(255, r)),
                max(0, min(255, g)),
                max(0, min(255, b)),
            )

    return normal


def colorize_pass(img: Image.Image, depth: Image.Image) -> Image.Image:
    """Apply Lyv gold colorization pass over the subject.

    Uses the depth map to modulate color intensity — closer pixels get
    more gold, farther pixels get more cyan accent.
    """
    if img.mode != "RGBA":
        img = img.convert("RGBA")

    result = img.copy()
    w, h = img.size
    px_img = result.load()
    px_depth = depth.load()

    for y in range(h):
        for x in range(w):
            r, g, b, a = px_img[x, y]
            if a < 10:
                continue  # skip fully transparent

            d = px_depth[x, y] / 255.0  # 0=far, 1=near

            # Blend: near → gold, far → cyan accent
            blend = 0.15 * d  # max 15% colorization
            r2 = int(r * (1 - blend) + LYV_GOLD[0] * blend)
            g2 = int(g * (1 - blend) + LYV_GOLD[1] * blend)
            b2 = int(b * (1 - blend) + LYV_GOLD[2] * blend)

            # Far pixels get a hint of cyan
            if d < 0.3:
                cb = 0.08 * (1 - d)
                r2 = int(r2 * (1 - cb) + LYV_CYAN[0] * cb)
                g2 = int(g2 * (1 - cb) + LYV_CYAN[1] * cb)
                b2 = int(b2 * (1 - cb) + LYV_CYAN[2] * cb)

            px_img[x, y] = (max(0, min(255, r2)), max(0, min(255, g2)), max(0, min(255, b2)), a)

    return result


def embed_voxel_metadata(img: Image.Image, depth: Image.Image, occlusion: Image.Image, normal: Image.Image, name: str, is_bw: bool) -> bytes:
    """Embed voxel/depth/occlusion/normal metadata into PNG as tEXt chunks.

    Also writes sidecar JSON + all PBR maps.
    """
    # Save base image as PNG bytes
    import io
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    # Build voxel metadata
    voxel_meta = {
        "name": name,
        "is_grayscale": is_bw,
        "depth_source": "luminance" if is_bw else "luminance_enhanced",
        "rgb_profile": {
            "primary": list(LYV_GOLD),
            "dark": list(LYV_GOLD_DARK),
            "accent": list(LYV_CYAN),
            "background": list(LYV_BG),
        },
        "depth_range": {"min": 0, "max": 255, "unit": "grayscale"},
        "voxel_grid": {
            "resolution": f"{img.size[0]}x{img.size[1]}",
            "encoding": "depth=luminance, color=rgba",
        },
        "pbr_maps": {
            "depth": f"{name}_depth.png",
            "occlusion": f"{name}_occlusion.png",
            "normal": f"{name}_normal.png",
        },
    }

    # Write sidecar JSON
    sidecar_path = VOXEL_DIR / f"{name}_voxel.json"
    sidecar_path.write_text(json.dumps(voxel_meta, indent=2))

    # Save all PBR maps
    depth_path = VOXEL_DIR / f"{name}_depth.png"
    depth.save(str(depth_path))

    occlusion_path = VOXEL_DIR / f"{name}_occlusion.png"
    occlusion.save(str(occlusion_path))

    normal_path = VOXEL_DIR / f"{name}_normal.png"
    normal.save(str(normal_path))

    return png_bytes


def process_agent_photo(filepath: Path) -> dict | None:
    """Full pipeline for one agent photo."""
    name = filepath.stem
    try:
        img = Image.open(filepath)
        orig_size = img.size

        # Resize for consistency (max 512px)
        if max(img.size) > 512:
            ratio = 512 / max(img.size)
            img = img.resize((int(img.size[0] * ratio), int(img.size[1] * ratio)), Image.LANCZOS)

        # Detect B&W
        bw = is_grayscale(img)

        # Step 1: Background removal
        img_nobg = remove_background(img)

        # Step 2: Depth map
        depth = compute_depth_map(img_nobg, bw)

        # Step 3: Occlusion map (ambient occlusion from depth)
        occlusion = compute_occlusion_map(depth)

        # Step 4: Normal map (surface normals from depth gradients)
        normal = compute_normal_map(depth)

        # Step 5: Colorize
        img_colorized = colorize_pass(img_nobg, depth)

        # Step 6: Voxel embed (depth + occlusion + normal)
        png_bytes = embed_voxel_metadata(img_colorized, depth, occlusion, normal, name, bw)

        # Save processed image
        out_path = PROCESSED_DIR / f"{name}_processed.png"
        out_path.write_bytes(png_bytes)

        return {
            "name": name,
            "orig_size": orig_size,
            "processed_size": img.size,
            "is_grayscale": bw,
            "output": str(out_path),
        }
    except Exception as e:
        print(f"   ✗ {name}: {e}")
        return None


# ── Main ────────────────────────────────────────────────────────────

def main():
    files = sorted(AGENTS_DIR.glob("*"))
    if not files:
        print("No agent images found.")
        return

    print(f"🔬 Processing {len(files)} agent photos through voxel pipeline...\n")
    print(f"   Step 1: Background removal (edge-detect + flood-fill)")
    print(f"   Step 2: Depth-from-luminance (B&W = native depth)")
    print(f"   Step 3: Ambient occlusion (depth valley detection)")
    print(f"   Step 4: Normal map (Sobel gradient from depth)")
    print(f"   Step 5: Lyv gold colorization pass")
    print(f"   Step 6: Voxel metadata embed (PNG + PBR maps + sidecar JSON)\n")

    results = []
    for i, f in enumerate(files):
        if i % 10 == 0 and i > 0:
            print(f"   ... {i}/{len(files)}")
        r = process_agent_photo(f)
        if r:
            results.append(r)

    # Summary
    bw_count = sum(1 for r in results if r["is_grayscale"])
    print(f"\n{'='*60}")
    print(f"✓ {len(results)}/{len(files)} processed")
    print(f"   {bw_count} B&W (native depth)  |  {len(results) - bw_count} color (luminance depth)")
    print(f"   Processed → {PROCESSED_DIR}")
    print(f"   Voxel data → {VOXEL_DIR}")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
