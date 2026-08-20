#!/usr/bin/env python3
"""_decompose_mesh_runner.py — stable-fast-3d mesh producer for bin/decompose (S016).

Invoked by bin/decompose via the /tmp/sf3d-venv interpreter so the heavy
torch + sf3d stack stays out of the parent decompose process. Reads an RGBA
input (composed by the caller from source + mask) and emits a textured GLB.
Prints a one-line JSON result on stdout.

Stdout protocol (single line, no extra prints):
  {"status":"ok","out_path":...,"gpu_sec":...,"vertices":N,"faces":N,
   "device":...,"cuda":bool,"size":...}
or {"status":"failed","error":"..."}.
"""
from __future__ import annotations
import json, os, sys, time, traceback
from contextlib import nullcontext, redirect_stdout, redirect_stderr

MODEL_DIR = "/home/tom/models/stable-fast-3d"
SF3D_SRC = "/tmp/sf3d-src"


def main() -> int:
    if len(sys.argv) != 3:
        print(json.dumps({"status": "failed",
                          "error": "usage: _decompose_mesh_runner.py <rgba_png> <out_glb>"}))
        return 2
    rgba_path, out_glb = sys.argv[1], sys.argv[2]

    # silence sf3d/transformers stdout (model loaders chat a lot)
    devnull = open(os.devnull, "w")
    try:
        sys.path.insert(0, os.path.join(SF3D_SRC, "texture_baker"))
        sys.path.insert(0, os.path.join(SF3D_SRC, "uv_unwrapper"))
        sys.path.insert(0, SF3D_SRC)
        with redirect_stdout(devnull), redirect_stderr(devnull):
            import torch
            import numpy as np
            from PIL import Image
            import rembg
            from sf3d.system import SF3D
            from sf3d.utils import resize_foreground, remove_background

            cuda = torch.cuda.is_available()
            _env_dev = os.environ.get("SF3D_DEVICE")
            if _env_dev:
                device = _env_dev
            else:
                device = "cuda:1" if cuda and torch.cuda.device_count() > 1 else (
                "cuda" if cuda else "cpu")

            # Load RGBA. If the alpha channel is degenerate (max < 32 — e.g. the
            # CorridorKey mask collapsed for this source), fall back to rembg on
            # the RGB so sf3d still gets a clean foreground.
            image = Image.open(rgba_path).convert("RGBA")
            alpha_max = int(np.asarray(image)[..., 3].max())
            if alpha_max < 32:
                rgb = image.convert("RGB")
                rembg_session = rembg.new_session()
                image = remove_background(rgb.convert("RGBA"), rembg_session)
            image = resize_foreground(image, 0.85)

            t0 = time.time()
            model = SF3D.from_pretrained(
                MODEL_DIR, config_name="config.yaml", weight_name="model.safetensors")
            model.to(device)
            model.eval()

            with torch.no_grad():
                cm = (torch.autocast(device_type="cuda", dtype=torch.bfloat16)
                      if "cuda" in device else nullcontext())
                with cm:
                    mesh, _glob = model.run_image([image], bake_resolution=1024,
                                                  remesh="none", vertex_count=-1)
            if isinstance(mesh, list):
                mesh = mesh[0]

            os.makedirs(os.path.dirname(out_glb), exist_ok=True)
            mesh.export(out_glb, include_normals=True)
            gpu_sec = round(time.time() - t0, 3)

            _v = getattr(mesh, "vertices", None)
            _f = getattr(mesh, "faces", None)
            verts = int(len(_v)) if _v is not None else 0
            faces = int(len(_f)) if _f is not None else 0

        print(json.dumps({"status": "ok", "out_path": out_glb,
                          "gpu_sec": gpu_sec,
                          "vertices": verts, "faces": faces,
                          "device": device, "cuda": cuda,
                          "size": os.path.getsize(out_glb)}))
        return 0
    except Exception as e:
        print(json.dumps({"status": "failed",
                          "error": f"{type(e).__name__}: {e}",
                          "tb": traceback.format_exc()[-800:]}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
