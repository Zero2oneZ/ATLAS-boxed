"""nixflix.dag_runner — load workflow DAGs from WORKFLOWS/nixflix/dag/,
apply patch points, stage input images, and submit to the gpu_pool queue.

Conventions honored (expedition agents, 2026-08-15/16):
  - token substitution inside node inputs: __PROMPT__ __NEGATIVE__ __SEED__
    __DENOISE__ __INPUT_IMAGE__ (and {{INPUT_IMAGE}} {{JOB_ID}} variants)
  - __-prefixed metadata keys (``__comment``, ``__stage`` …) are stripped here
    AND again by comfyui_worker at submit — belt and suspenders
  - LoadImage reads ONLY ComfyUI's input dir; source assets are staged there
    (MEDIA/generated/… paths, /generated/… URLs, or absolute paths)
"""
from __future__ import annotations

import json
import os
import random
import shutil
import time
import urllib.request
from pathlib import Path

ATLAS = Path(__file__).resolve().parents[3]
DAG_DIR = ATLAS / "WORKFLOWS" / "nixflix" / "dag"
COMFY_INPUT = Path(os.environ.get(
    "COMFYUI_INPUT_DIR", "/home/tom/models/LTX2.3-Studio/comfyui/input"))
POOL_API = os.environ.get("POOL_API", "http://127.0.0.1:7830")

# verb → dag file (the registration token_gate VERBS points at)
VERB_DAGS = {
    "media.rerender": "txt2img-hq",
    "media.variations": "variations",
    "media.upscale": "upscale-4x",
    "media.img2img": "img2img",
    "media.make_sheet": "character-sheet",
    "media.background_remove": "background-remove",
    "media.img2video": "img2video-ltx",
    "media.txt2video": "txt2video-ltx",
    "media.lipsync": "lipsync-map",
    "media.inpaint": "inpaint",
    # ── Commerce shelf (last-19 expedition, 2026-08-18) ──
    # Store-tab material: thumbnails, banners, logos, memes, mockups, packs.
    "media.thumbnail": "store-thumbnail",
    "media.banner": "banner-set",
    "media.logo": "logo-gen",
    "media.meme": "meme-variant",
    "media.mockup": "gui-mockup",
    "media.social_pack": "social-pack",
    # Input-image driven: staging, outpaint-extend, 3D turn.
    "media.stage_room": "archviz-staging",
    "media.extend": "scene-extend",
    "media.to_3d": "image-to-3d",
    # Late arrivals from the same run (harvest 2026-08-18).
    "media.pfp": "avatar-pfp",
    "media.floorplan": "floorplan-render",
    "media.detail": "face-detailer",
}


def _resolve_input_image(ref: str) -> str | None:
    """Resolve a source image reference to a file in ComfyUI's input dir.

    Accepts ATLAS-relative (MEDIA/generated/x.png), app URL (/generated/…),
    absolute paths, or an already-staged input filename. Returns the staged
    filename (what LoadImage expects) or None.
    """
    if not ref:
        return None
    ref = str(ref).split("?")[0]
    src = None
    if ref.startswith("/generated/"):
        src = ATLAS / "MEDIA" / "generated" / ref[len("/generated/"):]
    elif ref.startswith("generated/"):
        src = ATLAS / "MEDIA" / ref
    elif ref.startswith("MEDIA/"):
        src = ATLAS / ref
    else:
        p = Path(ref)
        if p.is_absolute() and p.exists():
            src = p
        elif (COMFY_INPUT / ref).exists():
            return ref  # already staged
    if not src or not src.exists():
        return None
    dst = COMFY_INPUT / f"nixflix_{int(time.time())}_{src.name}"
    try:
        COMFY_INPUT.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return dst.name
    except OSError:
        return None


def _patch_value(v, fields, img_name, seed):
    """Recursively substitute patch tokens in a workflow value."""
    if isinstance(v, dict):
        return {k: _patch_value(x, fields, img_name, seed) for k, x in v.items()}
    if isinstance(v, list):
        return [_patch_value(x, fields, img_name, seed) for x in v]
    if not isinstance(v, str):
        return v
    out = v
    repl = {
        "__PROMPT__": fields.get("prompt") or "",
        "__NEGATIVE__": fields.get("negative") or "",
        "__INPUT_IMAGE__": img_name or "",
        "{{INPUT_IMAGE}}": img_name or "",
        "{{PROMPT}}": fields.get("prompt") or "",
        "{{JOB_ID}}": fields.get("job_hint") or f"nfx{int(time.time())}",
    }
    for tok, val in repl.items():
        if tok in out:
            out = out.replace(tok, val)
    if out == "__SEED__":
        return seed
    if out == "__DENOISE__":
        try:
            return float(fields.get("denoise", 1.0))
        except (TypeError, ValueError):
            return 1.0
    return out


def run(verb_or_dag: str, fields: dict) -> dict:
    """Load a dag by verb or file name, patch it, stage inputs, submit the job."""
    dag_name = VERB_DAGS.get(verb_or_dag, verb_or_dag)
    path = DAG_DIR / f"{dag_name}.json"
    if not path.exists():
        return {"ok": False, "error": f"workflow '{dag_name}' not in the library (WORKFLOWS/nixflix/dag)"}
    try:
        wf = json.loads(path.read_text())
    except ValueError as e:
        return {"ok": False, "error": f"invalid dag json: {e}"}

    img_name = _resolve_input_image(fields.get("input_image")) if fields.get("input_image") else None
    if fields.get("input_image") and not img_name:
        return {"ok": False, "error": f"could not stage input image: {fields['input_image']}"}

    seed = fields.get("seed")
    if seed is None:
        seed = random.randint(0, 2**40)
    wf = _patch_value(wf, fields, img_name, seed)
    wf = {k: v for k, v in wf.items() if not str(k).startswith("__")}

    # If a source image was staged, aim every LoadImage node at it (the dags
    # ship a default/placeholder filename).
    if img_name:
        for node in wf.values():
            if isinstance(node, dict) and node.get("class_type") == "LoadImage":
                node.setdefault("inputs", {})["image"] = img_name

    body = json.dumps({"job_type": "comfyui", "model_id": dag_name, "payload": wf}).encode()
    req = urllib.request.Request(POOL_API + "/api/jobs/render", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            j = json.loads(r.read().decode())
    except Exception as e:
        return {"ok": False, "error": f"pool submit failed: {e}"}
    if not j.get("ok"):
        return {"ok": False, "error": j.get("error", "submit failed")}
    return {"ok": True, "job_id": j.get("job_id"), "dag": dag_name,
            "poll": f"/api/jobs/{j.get('job_id')}",
            "image_staged": img_name, "seed": seed}
