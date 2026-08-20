# upscale-4x — NIxFlix workflow spec

- **ID:** `upscale-4x` · **Stage lane position:** `image` (2nd slot — sits directly on top of any image output: txt2img, img2img, character-sheet cell)
- **DAG:** `WORKFLOWS/nixflix/dag/upscale-4x.json` (ComfyUI API format, posts verbatim via `POST :7830/api/jobs/render {job_type:"comfyui", model_id:"flux-schnell", payload}`)

## Normie-facing

**Name:** "Make it 4x sharper" — one-line: *Takes any image in your chain and rebuilds it at 4x resolution with fresh detail, without changing what it looks like.*

## UI affordance

A `⬆ 4x` button on every image asset card in the stage lane. One click = one job. Output lands as a **child asset** (`parent_id` = source image) in the same lane slot; the 2x intermediate is kept as a hidden intermediate, not shown.

## Pass chips (user-adjustable nodes)

| Chip | Node | Defaults | What tweaking does |
|------|------|----------|--------------------|
| `scale A` | 11 ImageScaleBy | lanczos, 2.0 | resample method for first doubling (bicubic = softer) |
| `refine A` | 13 KSampler | denoise 0.35, 8 steps | how much NEW detail the model paints at 2x (higher = more hallucination) |
| `scale B` | 21 ImageScaleBy | lanczos, 2.0 | second doubling |
| `refine B` | 23 KSampler | denoise 0.28, 8 steps | detail pass at 4x; keep below 0.35 or faces drift |
| `detail prompt` | 4 CLIPTextEncode | generic sharpness prompt | steer invented texture (e.g. "skin pores", "brick texture") |

Clicking a chip re-runs only downstream nodes — ComfyUI caches VAEEncode of the source and both CLIP encodes.

## Inputs / Outputs

- **Input:** one image asset (kind `image`, any size ≤1536² recommended); optional text override for the detail prompt.
- **Output:** one image at exactly 4x source dimensions (kind `image`, lineage `parent_id` set), via `SaveImage` → `MEDIA/generated/{job_id}/` → `result_json.files`.

## VRAM / time (3090 Ti 24GB)

- 1024² source → 2048² pass A: ~12GB peak, 15-25s
- 2048² → 4096² pass B: ~20-23GB peak, 60-120s (attention scales quadratically)
- **Total ≈ 1.5-2.5 min** for a 1024² → 4096² run. Source >1536² risks OOM at pass B.

## Failure modes

1. **OOM at pass B** (source too big): retry with `weight_dtype:"fp8"` on node 1, or clamp pass B `scale_by` to 1.5 (3x total).
2. **Detail drift / waxy skin** (denoise too high): drop refine B to 0.20-0.25.
3. **Over-sharpening halos**: switch chips to `upscale_method:"bicubic"`.
4. **`__PARENT_IMAGE__` not staged**: LoadImage only reads ComfyUI's `input/` dir — the worker must copy the parent file there and patch node 10 before POST.
5. **ComfyUI rejects `__`-keys**: worker must strip the four metadata keys (they are for the lane UI, not the graph).

## Caveat — no real upscale model installed

`upscale_models/` is empty on :8188; the LTX x2 spatial upscaler is video-latent-only. This graph is the honest fallback (upscale+resample). Drop `4x-UltraSharp.safetensors` (~64MB) or `RealESRGAN_x4plus.pth` into `upscale_models/` for a 10-second one-pass alternative; the spec stays valid as the quality tier above it.
