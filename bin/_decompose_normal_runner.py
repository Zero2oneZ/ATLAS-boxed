#!/usr/bin/env python3
"""_decompose_normal_runner.py — prs-eth Marigold-Normals producer for bin/decompose (S017).

Invoked by bin/decompose via the /tmp/marigold-venv interpreter so the heavy
torch + diffusers stack stays out of the parent decompose process. Reads a
single source image, runs MarigoldNormalsPipeline, encodes the per-pixel XYZ
normal vectors (range -1..1) into an RGB uint8 PNG (range 0..255) and writes
a sidecar .meta.json. Prints a one-line JSON result on stdout.

Stdout protocol (single line, no extra prints):
  {"status":"ok","out_path":...,"gpu_sec":...,
   "device":...,"cuda":bool,"size":...}
or {"status":"failed","error":"..."}.
"""
from __future__ import annotations
import json, os, sys, time, traceback

WEIGHTS = "/home/tom/models/prs-eth_marigold-normals-v0-1"


def main() -> int:
    if len(sys.argv) != 3:
        print(json.dumps({"status": "failed",
                          "error": "usage: _decompose_normal_runner.py <src_image> <out_png>"}))
        return 2
    src, out_png = sys.argv[1], sys.argv[2]
    try:
        import numpy as np
        from PIL import Image
        import torch
        from diffusers import MarigoldNormalsPipeline

        cuda = torch.cuda.is_available()
        # GPU governor policy: prefer cuda:1 (leave GPU 0 for other diffusion).
        if cuda and torch.cuda.device_count() > 1:
            device = torch.device("cuda:1")
        elif cuda:
            device = torch.device("cuda")
        else:
            device = torch.device("cpu")

        dtype = torch.float16 if cuda else torch.float32

        t0 = time.time()
        pipe = MarigoldNormalsPipeline.from_pretrained(WEIGHTS, torch_dtype=dtype)
        pipe = pipe.to(device)
        try:
            pipe.set_progress_bar_config(disable=True)
        except Exception:
            pass

        image = Image.open(src).convert("RGB")
        W, H = image.size

        with torch.no_grad():
            out = pipe(image)
        # MarigoldNormalsPipeline returns dataclass with .prediction
        # shape (N, H, W, 3) numpy or tensor, range -1..1 (XYZ camera-space)
        pred = out.prediction
        if hasattr(pred, "detach"):
            pred = pred.detach().float().cpu().numpy()
        pred = np.asarray(pred)
        # squeeze batch if present
        if pred.ndim == 4:
            pred = pred[0]
        # accept (3,H,W) or (H,W,3)
        if pred.shape[0] == 3 and pred.ndim == 3:
            pred = pred.transpose(1, 2, 0)
        # encode -1..1 → 0..255 uint8 RGB
        pred = np.clip(pred, -1.0, 1.0)
        rgb = ((pred + 1.0) * 0.5 * 255.0 + 0.5).astype(np.uint8)
        img_out = Image.fromarray(rgb, mode="RGB")
        # resize back to source if pipeline rescaled (Marigold default 768)
        if img_out.size != (W, H):
            img_out = img_out.resize((W, H), Image.BILINEAR)
        img_out.save(out_png, "PNG", optimize=True)
        gpu_sec = round(time.time() - t0, 3)

        meta = {
            "format": "rgb_uint8",
            "encoding": "xyz_camera_space",
            "range_source": [-1.0, 1.0],
            "range_encoded": [0, 255],
            "shape": list(rgb.shape),
            "producer": "prs-eth_marigold-normals-v0-1",
            "weights": os.path.basename(WEIGHTS),
            "device": str(device), "cuda": cuda,
        }
        with open(out_png + ".meta.json", "w") as f:
            json.dump(meta, f, indent=2)

        print(json.dumps({"status": "ok", "out_path": out_png,
                          "gpu_sec": gpu_sec,
                          "device": str(device), "cuda": cuda,
                          "size": os.path.getsize(out_png)}))
        return 0
    except Exception as e:
        print(json.dumps({"status": "failed",
                          "error": f"{type(e).__name__}: {e}",
                          "tb": traceback.format_exc()[-800:]}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
