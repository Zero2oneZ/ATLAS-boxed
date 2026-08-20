#!/usr/bin/env python3
"""_decompose_mesh_trellis_runner.py — TRELLIS-style hero mesh producer (S016b).

Wraps TencentARC Pixal3D (Trellis.2 backbone) for single-image → GLB inference.
Invoked by bin/decompose via the Pixal3D venv interpreter at
/home/tom/models/Pixal3D/env/bin/python so the heavy trellis2 + torch stack
stays out of the parent decompose process. Mirrors the sf3d runner's stdout
JSON protocol exactly so the wrapper code reads identically.

Inputs:
  argv[1]: rgba_in_path — composite RGBA PNG (source + mask alpha)
  argv[2]: out_glb_path — output GLB

Stdout protocol (single line, no extra prints):
  {"status":"ok","out_path":...,"gpu_sec":...,"vertices":N,"faces":N,
   "device":...,"cuda":bool,"size":...}
or {"status":"failed","error":"...","tb":"..."}.

Mirrors app.py's generate_3d + extract_glb_api code path: MoGe camera-param
estimation → pipeline.run → decode_latent → to_glb. We skip envmap rendering
since we only want the mesh artifact.
"""
from __future__ import annotations
import json
import math
import os
import sys
import time
import traceback
from contextlib import redirect_stdout, redirect_stderr

# Pixal3D ships as a self-contained repo; we cd into it so relative imports +
# autotune cache + assets all resolve like in app.py.
PIXAL3D_ROOT = "/home/tom/models/Pixal3D"


def main() -> int:
    if len(sys.argv) != 3:
        print(json.dumps({"status": "failed",
                          "error": "usage: _decompose_mesh_trellis_runner.py <rgba_png> <out_glb>"}))
        return 2
    rgba_path, out_glb = sys.argv[1], sys.argv[2]

    # Pixal3D imports are noisy (BiRefNet, DinoV3, MoGe loaders); silence stdout
    # so our single-line JSON is the only thing on stdout. Stderr stays open
    # so the wrapper can capture real failures.
    devnull = open(os.devnull, "w")
    try:
        os.chdir(PIXAL3D_ROOT)
        sys.path.insert(0, PIXAL3D_ROOT)

        # Match app.py's env (autotune cache + alloc conf + attn backend).
        os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
        os.environ.setdefault("ATTN_BACKEND", "sdpa")  # flash_attn may be unbuilt; sdpa is universal
        os.environ.setdefault("FLEX_GEMM_AUTOTUNE_CACHE_PATH",
                              os.path.join(PIXAL3D_ROOT, "autotune_cache.json"))
        os.environ["OPENCV_IO_ENABLE_OPENEXR"] = "1"

        with redirect_stdout(devnull):
            import torch
            import numpy as np
            from PIL import Image
            from trellis2.pipelines import Pixal3DImageTo3DPipeline
            from trellis2.trainers.flow_matching.mixins.image_conditioned_proj import (
                DinoV3ProjFeatureExtractor,
            )
            import o_voxel

            cuda = torch.cuda.is_available()
            if not cuda:
                print(json.dumps({"status": "failed",
                                  "error": "CUDA unavailable — Pixal3D requires GPU"}))
                return 1

            # Governor policy: prefer cuda:1; if CUDA_VISIBLE_DEVICES is masked
            # to a single GPU we get cuda:0 instead. Honor an explicit override.
            env_dev = os.environ.get("TRELLIS_DEVICE")
            if env_dev:
                device = env_dev
            elif torch.cuda.device_count() > 1:
                device = "cuda:1"
            else:
                device = "cuda:0"

            # Load + preprocess input. Pixal3D auto-skips rembg when the input
            # already has a non-degenerate alpha channel, so the halo mask
            # carries through.
            image = Image.open(rgba_path).convert("RGBA")
            alpha_max = int(np.asarray(image)[..., 3].max())
            if alpha_max < 32:
                # alpha is degenerate; pipeline.preprocess_image will run
                # BiRefNet to remove background.
                image = image.convert("RGB")

            t0 = time.time()

            # Build pipeline (matches app.py init_models exactly).
            pipeline = Pixal3DImageTo3DPipeline.from_pretrained("TencentARC/Pixal3D-T")

            # ---- DinoV3 image-cond models (one per stage) ----
            cond_configs = {
                "ss": {"model_name": "camenduru/dinov3-vitl16-pretrain-lvd1689m",
                       "image_size": 512, "grid_resolution": 16},
                "shape_512": {"model_name": "camenduru/dinov3-vitl16-pretrain-lvd1689m",
                              "image_size": 512, "grid_resolution": 32,
                              "use_naf_upsample": True, "naf_target_size": 512},
                "shape_1024": {"model_name": "camenduru/dinov3-vitl16-pretrain-lvd1689m",
                               "image_size": 1024, "grid_resolution": 64,
                               "use_naf_upsample": True, "naf_target_size": 512},
                "tex_1024": {"model_name": "camenduru/dinov3-vitl16-pretrain-lvd1689m",
                             "image_size": 1024, "grid_resolution": 64,
                             "use_naf_upsample": True, "naf_target_size": 1024},
            }
            pipeline.image_cond_model_ss = DinoV3ProjFeatureExtractor(**cond_configs["ss"]).eval()
            pipeline.image_cond_model_shape_512 = DinoV3ProjFeatureExtractor(**cond_configs["shape_512"]).eval()
            pipeline.image_cond_model_shape_1024 = DinoV3ProjFeatureExtractor(**cond_configs["shape_1024"]).eval()
            pipeline.image_cond_model_tex_1024 = DinoV3ProjFeatureExtractor(**cond_configs["tex_1024"]).eval()

            # low_vram=True so we don't OOM trying to hold every stage on one GPU.
            pipeline.low_vram = True
            pipeline.to(device)

            # Pre-load NAF upsamplers (per app.py).
            for attr in ("image_cond_model_ss", "image_cond_model_shape_512",
                         "image_cond_model_shape_1024", "image_cond_model_tex_1024"):
                m = getattr(pipeline, attr, None)
                if m is not None and getattr(m, "use_naf_upsample", False):
                    m._load_naf()

            # ---- Preprocess image (rembg if needed, then center-crop) ----
            image_p = pipeline.preprocess_image(image)

            # ---- Camera estimation via MoGe-2 ----
            from moge.model.v2 import MoGeModel
            moge_model = MoGeModel.from_pretrained("Ruicheng/moge-2-vitl").to(device).eval()
            tmp_proc = "/tmp/_trellis_runner_preproc.png"
            image_p.save(tmp_proc)
            pil_for_moge = Image.open(tmp_proc).convert("RGB")
            w, h = pil_for_moge.size
            img_t = (torch.from_numpy(np.array(pil_for_moge).astype(np.float32) / 255.0)
                     .permute(2, 0, 1).to(device))
            with torch.no_grad():
                moge_out = moge_model.infer(img_t)
            intrinsics = moge_out["intrinsics"].squeeze().cpu().numpy()
            fx_norm = float(intrinsics[0, 0])
            fx = fx_norm * w
            camera_angle_x = 2 * math.atan(w / (2 * fx))
            # Solve distance via app.py's distance_from_fov inline.
            f_pixels = (16.0 / math.tan(camera_angle_x / 2.0)) * 512 / 32.0
            distance = f_pixels * (-0.5) / (-(512 - 1) / 2.0)
            camera_params = {"camera_angle_x": camera_angle_x,
                             "distance": float(distance),
                             "mesh_scale": 1.0}
            del moge_model
            torch.cuda.empty_cache()

            # ---- Run cascade (1024 — faster than 1536, still implicit-field hero quality) ----
            with torch.no_grad():
                mesh_list, (shape_slat, tex_slat, res) = pipeline.run(
                    image_p,
                    camera_params=camera_params,
                    seed=42,
                    preprocess_image=False,
                    return_latent=True,
                    pipeline_type="1024_cascade",
                    max_num_tokens=49152,
                )

            # ---- Decode + to_glb (per extract_glb_api) ----
            mesh = pipeline.decode_latent(shape_slat, tex_slat, res)[0]
            glb = o_voxel.postprocess.to_glb(
                vertices=mesh.vertices, faces=mesh.faces, attr_volume=mesh.attrs,
                coords=mesh.coords, attr_layout=pipeline.pbr_attr_layout,
                grid_size=res, aabb=[[-0.5, -0.5, -0.5], [0.5, 0.5, 0.5]],
                decimation_target=100000, texture_size=1024,
                remesh=True, remesh_band=1, remesh_project=0, use_tqdm=False,
            )
            # Same y-up rotation as app.py.
            rot = np.array([
                [-1, 0, 0, 0],
                [0, 0, -1, 0],
                [0, -1, 0, 0],
                [0, 0, 0, 1],
            ], dtype=np.float64)
            glb.apply_transform(rot)

            os.makedirs(os.path.dirname(out_glb), exist_ok=True)
            glb.export(out_glb, extension_webp=True)

            gpu_sec = round(time.time() - t0, 3)
            vram_gb = round(torch.cuda.max_memory_allocated(device) / (1024 ** 3), 2)

            verts = int(len(getattr(glb, "vertices", []) or []))
            faces = int(len(getattr(glb, "faces", []) or []))

        print(json.dumps({"status": "ok", "out_path": out_glb,
                          "gpu_sec": gpu_sec,
                          "vram_gb": vram_gb,
                          "vertices": verts, "faces": faces,
                          "device": device, "cuda": cuda,
                          "size": os.path.getsize(out_glb)}))
        return 0
    except Exception as e:
        print(json.dumps({"status": "failed",
                          "error": f"{type(e).__name__}: {e}",
                          "tb": traceback.format_exc()[-1200:]}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
