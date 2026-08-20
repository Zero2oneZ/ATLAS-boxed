# archviz-staging — Virtual Staging

- **id:** `archviz-staging` · **version:** 1.0.0 · **stage lane:** `commerce` (archviz side-lane) — a realtor phone photo of an empty or dated room goes in, an MLS-ready virtually staged still comes out. Consumes a staged upload (`MEDIA/comfyui_inputs` → ComfyUI `input/`); emits a child asset parented to the room photo and the listing id. The staged still is exactly the archviz-still shape `video-walkthrough` consumes as its `__INPUT_IMAGE__` — this is the leg that feeds the camera-path clip. Sibling of `floorplan-render` (text/plan → 2D floorplan, to be authored); the generic parent graph is `img2img`, of which this is a staging-pinned preset.
- **Normie name:** **Virtual Staging**
- **One-liner:** "Photograph the empty room, pick a style — the listing photo shows up furnished."

## UI affordance
On a room photo in the lyv/homerender3d listing flow (and on any image asset in the lane): **🛋 Stage this room** button → style presets (modern neutral / scandi / farmhouse / luxe) + free-text direction → **▶ Stage it** → denoise slider labelled *how far*. AI-power-mouse verb on a room photo: `stage this room…`. Batch mode: the listing pipeline fans one room photo × N style presets into N child assets, realtor picks one per room. Output feeds the listing card, social-pack crops, and the `🚶 Walkthrough` button (`video-walkthrough`).

## Pass chips (user-adjustable nodes)
| chip | node | fields | default |
|---|---|---|---|
| staging direction | 4 CLIPTextEncode | text | — (**hero** with denoise) style + furniture tier + light; do NOT re-describe walls/windows/floor — architecture comes from the photo and re-describing it invites drift |
| negative | 5 CLIPTextEncode | text | empty — **dead on the schnell default (cfg 1.0)**, live after the dev swap; `clutter, wires, stains, warped furniture, extra doors` is a good staging default |
| resolution | 11 ImageScaleToTotalPixels | megapixels 0.5–2.0 | 1.0 (listing-card quality); 1.5 for the cover shot; never bypass — a 4K phone photo OOMs without it |
| staging strength | 7 KSampler | denoise 0.35–0.75 (**hero**), seed, steps, cfg, euler/simple | 0.55 — 0.35–0.5 refreshes a dated-but-furnished room, 0.5–0.65 stages an empty room, >0.7 and walls/windows migrate |
| model | 1 UNETLoader | schnell ↔ dev, fp8 toggle | schnell (volume: every room of every listing); dev + steps 20 / cfg 3.5 = listing-cover hero quality |

Click a chip → only that node's settings → re-run downstream (loaders 1–3, encode 6, and CLIP embeds cache across seed-only re-rolls).

## Inputs
- **image** (required): `__INPUT_IMAGE__` (node 10) — room photo staged into ComfyUI `input/` via `MEDIA/comfyui_inputs`; straightened and exposure-fixed upstream (phone shots from the lyv intake flow).
- **prompt** (required): `__PROMPT__` (node 4) — staging direction.
- **negative** (optional): `__NEGATIVE__` (node 5).
- **seed** int `__SEED__` (node 7), **denoise** float `__DENOISE__` 0.35–0.75 (node 7, default 0.55).

## Outputs
One PNG via SaveImage prefix `nixflix/archviz-staging` → `MEDIA/generated/{job_id}/`, returned in `result_json.files`, registered in MEDIA/pool with the room photo as `parent_id` and the listing id as secondary parent.

## How it works
The proven img2img graph — itself the live-proven txt2img loader chain (job-35d529bcca) plus LoadImage → aspect-safe cap → VAEEncode — with tokens and defaults pinned to staging. Architecture preservation is **denoise discipline, nothing else**: at 0.55 the room's latent structure (wall lines, window positions, perspective) survives while furniture and decor are repainted around it. There is no ControlNet/depth lock on this box (see gaps). Default is flux-schnell 8-step because staging is volume work; the model chip swaps node 1 to `flux-dev/flux1-dev.safetensors` with steps 20 / cfg 3.5 for the cover shot — at cfg 3.5 the negative prompt goes live.

## Execution
```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"archviz-staging","payload":<dag/archviz-staging.json with __ keys stripped and __INPUT_IMAGE__/__PROMPT__/__NEGATIVE__/__SEED__/__DENOISE__ substituted>}'
```
→ comfyui_worker strips `__*` keys → ComfyUI `/prompt` → `/history` → file collect into `MEDIA/generated/{job_id}/`.

## Models (verified live on :8188, 2026-08-15)
- UNET `flux-schnell/flux1-schnell.safetensors` (default) · `flux-dev/flux1-dev.safetensors` (quality chip)
- DualCLIP `flux-dev/t5xxl_fp8_e4m3fn.safetensors` + `flux-dev/clip_l.safetensors`, type `flux`
- VAE `flux-schnell/ae.safetensors` — the ONLY VAELoader-visible FLUX autoencoder; flux-dev's own `ae.safetensors` sits under `unet/`. Never point node 3 at `flux-dev/ae.safetensors`.

## VRAM / time (RTX 3090 Ti 24 GB)
- schnell bf16, 8 steps, ≤1 MP: **~5–10 s** warm; peak ~20–22 GB (same envelope as the proven txt2img job). First run adds ~30–60 s cold model load.
- dev swap fp16, 20 steps: **~40–80 s**, peak ~23 GB with partial offload — tight; never co-scheduled with the LTX 22B video model (gpu_pool serializes anyway). `weight_dtype: fp8_e4m3fn` halves UNet VRAM (~12 GB), ~25–45 s, near-identical output.

## Failure modes
1. **denoise > 0.7** → walls shift, windows migrate, door count changes — archviz death, and an MLS liability on top of a visual one. The chip caps at 0.75; the UI slider is marked at 0.65.
2. **denoise < 0.3** → output ≈ input ("nothing happened" complaint); 0.35 is the floor for a visible refresh.
3. **Prompt re-describing the architecture** ("large living room with two windows and oak floor") → the model takes it as permission to redraw them. Describe only what is being ADDED.
4. **Occupied/dated room photos** — existing furniture is RESTYLED, not removed; declutter of a lived-in room (personal items, wires, clutter) is an inpaint-chain job, not this graph (see gaps).
5. **Negative-prompt confusion** — on the schnell default cfg is 1.0 and the negative is ignored; tweaking the negative chip and seeing no change is expected behavior, not a bug.
6. **Placeholder not substituted / photo not staged** → LoadImage hard-error; job fails fast.
7. **Oversized source (4K+ phone shot)** → OOM without node 11; do not bypass the cap.
8. **Non-image drop** (pdf/svg) → LoadImage rejects; GUI must MIME-gate the drop-zone.
9. **VRAM contention** with an LTX video job (a walkthrough rendering off the previous room's still) → offload thrash/OOM; gpu_pool must serialize GPU jobs.
10. **flux-dev VAE trap** → only `flux-schnell/ae.safetensors` is VAELoader-visible.

## Honest gaps
- **No geometry lock.** ControlNet (depth/canny) is NOT installed on this box — the denoise slider is the only thing keeping walls where they are. A FLUX-depth ControlNet + `controlnet_aux` preprocessors is the v2 upgrade that turns "usually holds" into "locked".
- **No declutter / furniture removal.** Whole-room repaint at denoise<1 restyles what is there; removing a dated sofa entirely or clearing a lived-in room needs the inpaint chain (`inpaint` dag + mask) as a pre-pass. Occupied-home staging is a two-job pipeline today.
- **No upscale leg.** 1 MP is listing-card size; print/highlight-reel sizes need `upscale-4x`, and `upscale_models/` is EMPTY — a 4x-UltraSharp/RealESRGAN download is required before that chain exists.
- **Style consistency across rooms** of one listing is prompt discipline + saved presets, not a mechanism — a per-brokerage staging LoRA (see `style-lora-train`) is the real fix.
- **MLS disclosure is not in-graph.** Virtually staged photos must be disclosed on the listing; that is a listing-copy-layer duty (lyv listing flow), enforceable by policy, not by this DAG.
- **Graph shape is byte-identical to `img2img`** (nodes 1–11) — only tokens, defaults, and chips are pinned to staging. All class_types are core nodes verified present on :8188.
