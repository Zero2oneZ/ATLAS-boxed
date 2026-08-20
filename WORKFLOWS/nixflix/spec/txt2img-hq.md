# txt2img-hq — FLUX-dev High-Quality Text-to-Image

**Stage lane:** `idea → image` (the deep pass) · sibling of `txt2img-fast` (schnell, 4 steps)
**Normie name:** **Make it beautiful** — one-line: *"Same idea, rendered properly. 24 steps of FLUX-dev instead of the 4-step sketch."*

## UI affordance
A **"✨ Go deeper"** button on any fast-pass output (and the default mode of the Image
stage's render button when quality > speed). Output lands as a child asset
(`parent_id` = the schnell sketch when clicked from one) so lineage survives into the
character-sheet / lipsync / 3D stages downstream.

## Pass chips (user-adjustable nodes)
| Chip | Node | Exposes | Default |
|---|---|---|---|
| Prompt | 4 CLIPTextEncode | `text` | (from idea) |
| Negative | 5 CLIPTextEncode | `text` | empty — *live here; schnell ignores it (cfg 1.0)* |
| Canvas | 6 EmptyLatentImage | `width` × `height` (multiple of 16) | 1024×1024 |
| Sampler | 7 KSampler | `seed`, `steps` 20–28, `cfg` 3.5 (1–7), sampler, scheduler | 24 / 3.5 / euler / simple |
| Precision | 1 UNETLoader | `weight_dtype`: `default` ↔ `fp8_e4m3fn` | default (bf16, max quality) |

Click chip → only that node's settings → re-run downstream. ComfyUI caches CLIP
embeds and latents by input hash, so a seed-only tweak skips prompt encoding.

## I/O
- **In:** text prompt (idea stage or free text); optional negative; optional seed lock.
- **Out:** one PNG via SaveImage (`nixflix/hq_*`), collected by comfyui_worker into
  `MEDIA/generated/{job_id}/`, returned in `result_json.files`, registered in MEDIA/pool.

## Execution
`POST :7830/api/jobs/render {job_type:"comfyui", model_id:"txt2img-hq", payload: dag/txt2img-hq.json}`
→ comfyui_worker strips `__*` keys → ComfyUI `/prompt` → `/history` → file collect.
Graph is byte-identical in shape to the proven schnell job-35d529bcca (same 9 nodes,
same loader names); only the checkpoint, steps, and cfg change.

## Models (verified live on :8188, 2026-08-15)
- UNET `flux-dev/flux1-dev.safetensors` (bf16, → /data/Projects/FLUX.1-dev/)
- DualCLIP `flux-dev/t5xxl_fp8_e4m3fn.safetensors` + `flux-dev/clip_l.safetensors`, type `flux`
- VAE `flux-schnell/ae.safetensors` — the shared FLUX autoencoder; flux-dev's own
  `ae.safetensors` sits under `unet/` where VAELoader cannot see it. Same file family.

## VRAM / time (3090 Ti 24GB)
- bf16 path: UNet 23.8GB + T5-fp8 4.9GB > VRAM → ComfyUI partial-offloads ~6-8GB to
  system RAM. Peak VRAM ~23GB. **~90–150s** for 24 steps @1024².
- fp8 chip: UNet ~12GB, fits alongside CLIP+VAE. **~40–70s**, visually near-identical.
- First run after boot adds ~20s weight load; warm repeats are faster.

## Failure modes
- **VRAM contention** with an LTX video job → offload thrash / OOM. gpu_pool must
  serialize one GPU job at a time (worker already claims serially).
- **Typo in model name** → instant 400 from /prompt; names above are verbatim from the API.
- **cfg cranked >5** → oversaturated/halos; normie UI caps the slider at 7 with 3.5 marked.
- **Empty prompt** → valid but generic; UI should require text before enabling render.
- **Odd canvas sizes** are floored to /8 latents — keep the 16-step increments the chip enforces.
- **Worker pre-2026-08-15** did not strip `__` metadata keys → would 400; patched in
  comfyui_worker.py this pass.
