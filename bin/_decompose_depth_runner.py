#!/usr/bin/env python3
"""_decompose_depth_runner.py — apple_DepthPro depth producer for bin/decompose (S015).

Invoked by bin/decompose via the /tmp/depthpro-venv interpreter so the heavy
torch + depth_pro stack stays out of the parent decompose process. Reads a
single source image, runs DepthPro, writes a uint16 metric-depth PNG and a
sidecar .meta.json. Prints a one-line JSON result on stdout.

Stdout protocol (single line, no extra prints):
  {"status":"ok","out_path":...,"gpu_sec":...,"depth_min":...,"depth_max":...,
   "device":...,"cuda":bool,"focallength_px":...}
or {"status":"failed","error":"..."}.
"""
from __future__ import annotations
import json, os, sys, time, traceback

WEIGHTS = "/home/tom/models/apple_DepthPro/depth_pro.pt"


def main() -> int:
    if len(sys.argv) != 3:
        print(json.dumps({"status": "failed",
                          "error": "usage: _decompose_depth_runner.py <src_image> <out_png>"}))
        return 2
    src, out_png = sys.argv[1], sys.argv[2]
    try:
        import numpy as np
        from PIL import Image
        import torch
        import depth_pro
        from depth_pro.depth_pro import DepthProConfig

        cuda = torch.cuda.is_available()
        device = torch.device("cuda:1" if cuda and torch.cuda.device_count() > 1
                              else ("cuda" if cuda else "cpu"))
        cfg = DepthProConfig(
            patch_encoder_preset="dinov2l16_384",
            image_encoder_preset="dinov2l16_384",
            decoder_features=256,
            checkpoint_uri=WEIGHTS,
            fov_encoder_preset="dinov2l16_384",
            use_fov_head=True,
        )
        t0 = time.time()
        model, transform = depth_pro.create_model_and_transforms(
            config=cfg, device=device, precision=torch.float16 if cuda else torch.float32)
        model.eval()
        image, _, f_px = depth_pro.load_rgb(src)
        x = transform(image)
        with torch.no_grad():
            pred = model.infer(x, f_px=f_px)
        depth_m = pred["depth"].detach().float().cpu().numpy()
        focal_px = float(pred.get("focallength_px", 0.0))
        gpu_sec = round(time.time() - t0, 3)

        # depth_m is HxW metric depth in metres. Clamp non-finite, derive range,
        # encode uint16 over [dmin, dmax]. fused_depth.py reads back via meta JSON.
        finite = np.isfinite(depth_m)
        if not finite.any():
            print(json.dumps({"status": "failed", "error": "all-NaN depth"}))
            return 1
        depth_m = np.where(finite, depth_m, 0.0).astype(np.float32)
        dmin = float(np.percentile(depth_m[finite], 0.1))
        dmax = float(np.percentile(depth_m[finite], 99.9))
        if dmax <= dmin:
            dmax = dmin + 1.0
        scaled = np.clip((depth_m - dmin) / (dmax - dmin), 0.0, 1.0)
        u16 = (scaled * 65535.0 + 0.5).astype(np.uint16)
        Image.fromarray(u16, mode="I;16").save(out_png, "PNG", optimize=True)

        meta = {
            "format": "uint16", "units": "metres",
            "depth_min": dmin, "depth_max": dmax,
            "focallength_px": focal_px,
            "shape": list(depth_m.shape),
            "producer": "apple_DepthPro",
            "weights": os.path.basename(WEIGHTS),
            "device": str(device), "cuda": cuda,
        }
        with open(out_png + ".meta.json", "w") as f:
            json.dump(meta, f, indent=2)

        print(json.dumps({"status": "ok", "out_path": out_png,
                          "gpu_sec": gpu_sec, "depth_min": dmin, "depth_max": dmax,
                          "device": str(device), "cuda": cuda,
                          "focallength_px": focal_px,
                          "size": os.path.getsize(out_png)}))
        return 0
    except Exception as e:
        print(json.dumps({"status": "failed",
                          "error": f"{type(e).__name__}: {e}",
                          "tb": traceback.format_exc()[-800:]}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
