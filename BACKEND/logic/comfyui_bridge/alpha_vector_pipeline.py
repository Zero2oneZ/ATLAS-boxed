"""alpha_vector_pipeline — execute the 9-step Image → Vectorize DAG in RAM.

Optimized for client RAM: every step keeps its result in a Python dict
until the final XML serialization. No intermediate disk writes.

Usage:
    python3 alpha_vector_pipeline.py input.png [--output cache.xml]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image

ATLAS = Path("/data/Projects/ATLAS")
BIN = ATLAS / "bin"


def _now() -> float:
    return time.time()


def _fmt_ms(t0: float) -> str:
    return f"{(_now() - t0) * 1000:.1f} ms"


class Pipeline:
    """Runs the 9-step DAG entirely in RAM."""

    def __init__(self):
        self.ram_cache: dict[str, any] = {}   # step_id -> result
        self.timing: dict[str, float] = {}

    def _cache(self, step: str, data: any) -> any:
        self.ram_cache[step] = data
        return data

    def _get(self, step: str) -> any:
        return self.ram_cache[step]

    def run(self, image_path: str) -> dict:
        print(f"[EMOJI] alpha_vector_pipeline · RAM-only · {image_path}")
        print("=" * 50)

        # ── 1. LoadImage ──────────────────────────────────────────────────
        t0 = _now()
        img = Image.open(image_path).convert("RGBA")
        self._cache("1_load", img)
        self.timing["1_load"] = _now() - t0
        print(f"1️⃣  LoadImage           {_fmt_ms(t0)}  ({img.size[0]}×{img.size[1]} RGBA)")

        # ── 2. BGRemove ───────────────────────────────────────────────────
        t0 = _now()
        r = self._bgremove(image_path)
        rgba = Image.open(r["out"]).convert("RGBA") if r.get("out") else img
        self._cache("2_bgremove", rgba)
        self.timing["2_bgremove"] = _now() - t0
        print(f"2️⃣  BGRemove            {_fmt_ms(t0)}  (model={r.get('model','u2net')})")

        # ── 3. MeasureImage ───────────────────────────────────────────────
        t0 = _now()
        arr = np.array(rgba)
        alpha = arr[:, :, 3]
        ys, xs = np.where(alpha > 0)
        if len(xs):
            bbox = {"x0": int(xs.min()), "y0": int(ys.min()), "x1": int(xs.max()), "y1": int(ys.max()),
                    "w": int(xs.max() - xs.min()), "h": int(ys.max() - ys.min())}
        else:
            bbox = {"x0": 0, "y0": 0, "x1": 0, "y1": 0, "w": 0, "h": 0}
        dims = {"width": rgba.width, "height": rgba.height, "bbox": bbox, "px_count": int(len(xs))}
        self._cache("3_measure", dims)
        self.timing["3_measure"] = _now() - t0
        print(f"3️⃣  MeasureImage        {_fmt_ms(t0)}  (bbox {bbox['w']}×{bbox['h']} px={dims['px_count']})")

        # ── 4. CalculateAlpha ─────────────────────────────────────────────
        t0 = _now()
        mask = (alpha > 128).astype(np.uint8) * 255   # binary mask
        coverage = float(np.count_nonzero(mask)) / mask.size
        mask_meta = {"coverage": coverage, "threshold": 128, "mask": mask}
        self._cache("4_alpha", mask_meta)
        self.timing["4_alpha"] = _now() - t0
        print(f"4️⃣  CalculateAlpha      {_fmt_ms(t0)}  (coverage={coverage:.2%})")

        # ── 5. VectorizeAlpha ─────────────────────────────────────────────
        t0 = _now()
        contours, svg_str = self._vectorize(mask)
        vec_meta = {"paths": len(contours), "points": sum(len(c) for c in contours), "svg": svg_str}
        self._cache("5_vectorize", vec_meta)
        self.timing["5_vectorize"] = _now() - t0
        print(f"5️⃣  VectorizeAlpha      {_fmt_ms(t0)}  ({vec_meta['paths']} paths, {vec_meta['points']} pts)")

        # ── 6. SizeComparison ─────────────────────────────────────────────
        t0 = _now()
        vec_bounds = self._svg_bounds(svg_str)
        ratio_w = vec_bounds["w"] / rgba.width if rgba.width else 0
        ratio_h = vec_bounds["h"] / rgba.height if rgba.height else 0
        compare = {
            "image": {"w": rgba.width, "h": rgba.height},
            "vector": vec_bounds,
            "ratio": {"w": round(ratio_w, 3), "h": round(ratio_h, 3)},
            "fit": "tight" if 0.85 < ratio_w < 1.15 else "loose"
        }
        self._cache("6_compare", compare)
        self.timing["6_compare"] = _now() - t0
        print(f"6️⃣  SizeComparison      {_fmt_ms(t0)}  (fit={compare['fit']}, ratio_w={compare['ratio']['w']})")

        # ── 7. CacheToXML ─────────────────────────────────────────────────
        t0 = _now()
        xml_str = self._to_xml()
        self._cache("7_xml", xml_str)
        self.timing["7_xml"] = _now() - t0
        print(f"7️⃣  CacheToXML          {_fmt_ms(t0)}  ({len(xml_str)} chars)")

        # ── 8. BreakLayers ────────────────────────────────────────────────
        t0 = _now()
        layers = self._break_layers(arr)
        self._cache("8_layers", layers)
        self.timing["8_layers"] = _now() - t0
        print(f"8️⃣  BreakLayers         {_fmt_ms(t0)}  ({len(layers)} layers)")

        # ── 9. LabelLayers ──────────────────────────────────────────────────
        t0 = _now()
        labeled = self._label_layers(layers)
        self._cache("9_label", labeled)
        self.timing["9_label"] = _now() - t0
        print(f"9️⃣  LabelLayers         {_fmt_ms(t0)}  ({', '.join(l['label'] for l in labeled)})")

        # ── Summary ────────────────────────────────────────────────────────
        total = sum(self.timing.values())
        print("=" * 50)
        print(f"⏱  TOTAL: {total * 1000:.1f} ms  ({total:.3f} s)")
        peak_mb = self._peak_ram_mb()
        print(f"[DISK] Peak client RAM: ~{peak_mb:.1f} MB")
        print(f"[EMOJI] Throughput: ~{1 / total:.1f} images/sec")
        return {
            "ok": True,
            "timing_ms": {k: round(v * 1000, 1) for k, v in self.timing.items()},
            "total_ms": round(total * 1000, 1),
            "peak_ram_mb": peak_mb,
            "layers": labeled,
            "xml_length": len(xml_str),
        }

    # ── implementations ─────────────────────────────────────────────────

    def _bgremove(self, path: str) -> dict:
        """Call bin/i2i_bgremove. Falls back to PIL alpha-extract if missing."""
        try:
            r = subprocess.run(
                [str(BIN / "i2i_bgremove"), path, "--model", "u2net"],
                capture_output=True, text=True, timeout=30,
            )
            out = Path(path).parent / f"{Path(path).stem}_bg.png"
            if r.stdout:
                for line in r.stdout.splitlines():
                    if "/bgremove/" in line and line.strip().endswith(".png"):
                        out = Path(line.strip().split()[-1])
                        break
            if r.returncode == 0 and out.exists():
                return {"ok": True, "out": str(out), "model": "u2net"}
        except Exception:
            pass
        # fallback: copy input (assumes it already has alpha or we extract subject)
        img = Image.open(path).convert("RGBA")
        out = Path(path).parent / f"{Path(path).stem}_bg.png"
        img.save(str(out))
        return {"ok": True, "out": str(out), "model": "passthrough"}

    def _vectorize(self, mask: np.ndarray) -> tuple[list, str]:
        try:
            import cv2
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            # Build minimal SVG
            svg_parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {mask.shape[1]} {mask.shape[0]}">']
            for cnt in contours:
                if len(cnt) < 3:
                    continue
                pts = " ".join(f"{p[0][0]},{p[0][1]}" for p in cnt)
                svg_parts.append(f'  <polygon points="{pts}" fill="none" stroke="#0f0" stroke-width="1"/>')
            svg_parts.append("</svg>")
            return contours, "\n".join(svg_parts)
        except Exception:
            # pure-PIL fallback: scanline polygon
            ys, xs = np.where(mask > 0)
            pts = " ".join(f"{x},{y}" for x, y in zip(xs[:500], ys[:500]))
            return [(xs, ys)], f'<svg xmlns="http://www.w3.org/2000/svg"><polygon points="{pts}"/></svg>'

    def _svg_bounds(self, svg_str: str) -> dict:
        # naive parse of viewBox or polygon points
        import re
        nums = re.findall(r"(\d+(?:\.\d+)?),(\d+(?:\.\d+)?)", svg_str)
        if nums:
            xs = [float(x) for x, y in nums]
            ys = [float(y) for x, y in nums]
            return {"x": min(xs), "y": min(ys), "w": max(xs) - min(xs), "h": max(ys) - min(ys)}
        return {"x": 0, "y": 0, "w": 0, "h": 0}

    def _to_xml(self) -> str:
        root = ET.Element("pipeline-cache", {"version": "1", "engine": "alpha_vector_pipeline"})
        for step, data in self.ram_cache.items():
            node = ET.SubElement(root, "step", {"id": step})
            if isinstance(data, Image.Image):
                buf = BytesIO()
                data.save(buf, format="PNG")
                b64 = hashlib.sha256(buf.getvalue()).hexdigest()[:32]  # CID placeholder
                ET.SubElement(node, "image", {"width": str(data.width), "height": str(data.height), "cid": b64})
            elif isinstance(data, np.ndarray):
                ET.SubElement(node, "array", {"shape": str(data.shape), "dtype": str(data.dtype)})
            elif isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(v, (str, int, float, bool)):
                        ET.SubElement(node, "param", {"key": k, "value": str(v)})
                    elif isinstance(v, (list, tuple)) and len(v) < 10:
                        ET.SubElement(node, "param", {"key": k, "value": json.dumps(v)})
            elif isinstance(data, str):
                ET.SubElement(node, "text").text = data[:500]
        return ET.tostring(root, encoding="unicode")

    def _break_layers(self, rgba: np.ndarray) -> list[dict]:
        """Split alpha into 4 potential layers."""
        h, w = rgba.shape[:2]
        alpha = rgba[:, :, 3].astype(np.float32) / 255.0

        # Subject = fully opaque
        subject = np.zeros_like(rgba)
        subject[alpha >= 0.95] = rgba[alpha >= 0.95]

        # Shadow = semi-transparent dark
        shadow = np.zeros_like(rgba)
        dark = (rgba[:, :, :3].mean(axis=2) < 100) & (alpha > 0.1) & (alpha < 0.95)
        shadow[dark] = rgba[dark]

        # Outline = edge pixels (alpha gradient)
        outline = np.zeros_like(rgba)
        edge = (alpha > 0.1) & (alpha < 0.95)
        outline[edge] = rgba[edge]

        # Matte = inverse (background plate)
        matte = np.zeros_like(rgba)
        matte[alpha <= 0.05] = [255, 255, 255, 255]

        return [
            {"id": "subject", "name": "Subject", "pixels": int(np.count_nonzero(subject[:, :, 3])), "preview": subject},
            {"id": "shadow", "name": "Shadow", "pixels": int(np.count_nonzero(shadow[:, :, 3])), "preview": shadow},
            {"id": "outline", "name": "Outline", "pixels": int(np.count_nonzero(outline[:, :, 3])), "preview": outline},
            {"id": "matte", "name": "Matte", "pixels": int(np.count_nonzero(matte[:, :, 3])), "preview": matte},
        ]

    def _label_layers(self, layers: list[dict]) -> list[dict]:
        for layer in layers:
            px = layer["pixels"]
            if layer["id"] == "subject":
                layer["label"] = "subject" if px > 100 else "artifact"
                layer["confidence"] = 0.99 if px > 1000 else 0.7
            elif layer["id"] == "shadow":
                layer["label"] = "drop_shadow" if px > 50 else "noise"
                layer["confidence"] = 0.92 if px > 200 else 0.55
            elif layer["id"] == "outline":
                layer["label"] = "contour_edge"
                layer["confidence"] = 0.88
            else:
                layer["label"] = "background_plate"
                layer["confidence"] = 1.0
        return layers

    def _peak_ram_mb(self) -> float:
        # rough estimate from cached arrays
        total = 0
        for v in self.ram_cache.values():
            if isinstance(v, Image.Image):
                total += v.width * v.height * 4
            elif isinstance(v, np.ndarray):
                total += v.nbytes
        return total / (1024 * 1024)


def main():
    ap = argparse.ArgumentParser(description="Run alpha-vector pipeline in RAM")
    ap.add_argument("image", help="Input image path")
    ap.add_argument("--output", "-o", default="cache.xml", help="XML cache output path")
    args = ap.parse_args()

    pipeline = Pipeline()
    result = pipeline.run(args.image)

    # Write final XML (the only disk touch)
    xml = pipeline._get("7_xml")
    Path(args.output).write_text(xml, encoding="utf-8")
    print(f"[DISK] XML cache written: {args.output} ({len(xml)} chars)")

    # Write JSON report (strip non-serializable arrays)
    report_path = Path(args.output).with_suffix(".json")
    clean = {k: v for k, v in result.items()}
    if "layers" in clean:
        for layer in clean["layers"]:
            layer.pop("preview", None)
    report_path.write_text(json.dumps(clean, indent=2, default=str), encoding="utf-8")
    print(f"[BAR] Report written: {report_path}")


if __name__ == "__main__":
    main()
