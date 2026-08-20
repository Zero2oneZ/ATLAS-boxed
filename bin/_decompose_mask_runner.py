#!/usr/bin/env python3
"""_decompose_mask_runner.py — BiRefNet matte producer for bin/decompose (S014b).

Invoked by bin/decompose via the /tmp/birefnet-venv interpreter so the heavy
torch + transformers stack stays out of the parent decompose process. Reads a
single source image, runs ZhengPeng7/BiRefNet (AutoModelForImageSegmentation),
sigmoid-activates the alpha logits, resizes back to source resolution, and
writes a SINGLE-CHANNEL GRAYSCALE PNG (mode 'L') — the alpha matte alone.

The grayscale PNG renders as visible white-on-black silhouette and routes to
by-pass/mask/ via the "_mask_" filename token (bin/assets PASS_TOKENS).

Why grayscale (not RGBA)? S014's CorridorKey emitted RGBA composites which
silently failed visual review because the alpha channel is invisible in a
naive viewer. A grayscale single-channel mask is unambiguous.

GPU governor policy: prefer cuda:1 (leave GPU 0 for diffusion / other heavy
loads). Mirrors the Marigold-normals + depthpro runners.

Stdout protocol (single line, no extra prints):
  {"status":"ok","out_path":...,"gpu_sec":...,
   "device":...,"cuda":bool,"size":...,
   "fg_ratio":<float, share of pixels with mask>64/255>}
or {"status":"failed","error":"..."}.
"""
from __future__ import annotations
import json
import os
import sys
import time
import traceback

WEIGHTS = "/home/tom/models/ZhengPeng7_BiRefNet"


def main() -> int:
    if len(sys.argv) != 3:
        print(json.dumps({"status": "failed",
                          "error": "usage: _decompose_mask_runner.py <src_image> <out_png>"}))
        return 2
    src, out_png = sys.argv[1], sys.argv[2]
    try:
        import numpy as np
        from PIL import Image
        import torch
        from torchvision import transforms
        from transformers import AutoModelForImageSegmentation

        cuda = torch.cuda.is_available()
        # GPU governor policy: prefer cuda:1 (leave GPU 0 for diffusion).
        if cuda and torch.cuda.device_count() > 1:
            device = torch.device("cuda:1")
        elif cuda:
            device = torch.device("cuda")
        else:
            device = torch.device("cpu")

        # BiRefNet ships its own custom modeling code; trust_remote_code=True
        # is required (the local snapshot has birefnet.py + BiRefNet_config.py).
        t0 = time.time()
        model = AutoModelForImageSegmentation.from_pretrained(
            WEIGHTS, trust_remote_code=True)
        model.eval()
        model.to(device)
        if cuda:
            model.half()

        image = Image.open(src).convert("RGB")
        W, H = image.size

        # BiRefNet was trained at 1024×1024 with ImageNet normalization.
        tf = transforms.Compose([
            transforms.Resize((1024, 1024)),
            transforms.ToTensor(),
            transforms.Normalize([0.485, 0.456, 0.406],
                                 [0.229, 0.224, 0.225]),
        ])
        x = tf(image).unsqueeze(0).to(device)
        if cuda:
            x = x.half()

        with torch.no_grad():
            preds = model(x)
        # BiRefNet returns a list of multi-scale logits; the LAST entry is the
        # final 1024×1024 prediction. Shape: (B,1,1024,1024) logits.
        if isinstance(preds, (list, tuple)):
            pred = preds[-1]
        else:
            pred = preds
        # sigmoid → [0,1] alpha probability map
        alpha = torch.sigmoid(pred[0, 0]).float().cpu().numpy()
        alpha = np.clip(alpha, 0.0, 1.0)
        a8 = (alpha * 255.0 + 0.5).astype(np.uint8)
        a_img = Image.fromarray(a8, mode="L")
        # back to source resolution
        if a_img.size != (W, H):
            a_img = a_img.resize((W, H), Image.BILINEAR)
        a_img.save(out_png, "PNG", optimize=True)
        gpu_sec = round(time.time() - t0, 3)

        # foreground ratio: share of pixels brighter than 64/255 (the C014b
        # verifier requires >5% for a non-degenerate mask).
        a_arr = np.asarray(a_img, dtype=np.uint8)
        fg_ratio = round(float((a_arr > 64).mean()), 6)

        meta = {
            "format": "grayscale_uint8",
            "encoding": "alpha_probability",
            "range": [0, 255],
            "shape": list(a_arr.shape),
            "producer": "ZhengPeng7_BiRefNet",
            "weights": os.path.basename(WEIGHTS),
            "device": str(device), "cuda": cuda,
            "fg_ratio": fg_ratio,
        }
        with open(out_png + ".meta.json", "w") as f:
            json.dump(meta, f, indent=2)

        print(json.dumps({"status": "ok", "out_path": out_png,
                          "gpu_sec": gpu_sec,
                          "device": str(device), "cuda": cuda,
                          "size": os.path.getsize(out_png),
                          "fg_ratio": fg_ratio}))
        return 0
    except Exception as e:
        print(json.dumps({"status": "failed",
                          "error": f"{type(e).__name__}: {e}",
                          "tb": traceback.format_exc()[-800:]}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
