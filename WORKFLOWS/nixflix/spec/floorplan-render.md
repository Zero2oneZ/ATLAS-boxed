# floorplan-render — Floorplan Render

- **id:** `floorplan-render` · **version:** 1.0.0 · **stage lane:** `commerce` (archviz side-lane) — the plan-in/render-out path. Consumes a 2D floorplan (builder CAD export, MLS plan scan, hand sketch — raster) and emits a furnished, styled 3D-look floorplan visualization sized for listing cards (~1.0 MP, aspect preserved). Sibling of `video-walkthrough` (LTX camera move through the staged space) and `archviz-staging` (room-photo staging); the generic parent shape is `img2img` — this DAG pins the denoise band, the geometry cap, and the realty prompting for the plan lane. When no plan exists at all, `txt2img-hq`/`store-thumbnail` hallucinate one — that is a different job and never this DAG.
- **Normie name:** **Floorplan Render**
- **One-liner:** "Drop the builder's plan — get the furnished 3D-look floorplan buyers actually read."

## UI affordance
On a Lyv/realtor listing with a plan attached: **▢ Render plan** button → style-direction box prefilled (`top-down 3D floorplan render, warm oak floors, modern neutral furniture, soft daylight`) → **▶ Generate** → denoise slider is the hero control under the output. AI-power-mouse verb on a plan asset: `render this plan…`. Output lands parented to the source plan asset with the listing id recorded; batch > 1 lands as style-variant siblings under one job.

## Pass chips (user-adjustable nodes)
| chip | node | fields | default |
|---|---|---|---|
| prompt | 4 CLIPTextEncode | text | — (**hero** with denoise) style direction; ALWAYS restate "top-down 3D floorplan render" so the model keeps the plan camera instead of drifting to an interior photo |
| negative | 5 CLIPTextEncode | text | empty — **dead on the schnell default (cfg 1.0)**, live after the dev swap; `people, cars, clutter, text, watermark, distorted walls` is a good realty default (plans often carry architect title blocks) |
| source plan | 10 LoadImage | image | the 2D floorplan — **raster only**; rasterize PDF/SVG before staging |
| resolution | 11 ImageScaleToTotalPixels | megapixels 0.25–2.0 | 1.0 (listing-card size); raise toward 2.0 for print flyers, watch VRAM |
| sampler | 7 KSampler | seed / steps / cfg / euler / simple / **denoise** | 8 / 1.0 / **0.55** — denoise band 0.35–0.8: 0.45–0.55 keeps wall geometry, 0.6–0.7 re-styles harder, >0.75 walls drift. After the dev swap: steps 20–24 / cfg 3.5 |
| model | 1 UNETLoader | schnell ↔ dev, fp8 toggle | schnell (volume listing work, ~5–10 s); dev = hero listing / print quality — never co-scheduled with the LTX 22B video-walkthrough |

Click a chip → only that node's settings → re-run downstream (loaders 1–3, CLIP embeds, and the plan's VAE encode cache across seed/style re-rolls).

## Inputs
- **image** (required): `__INPUT_IMAGE__` (node 10) — staged into ComfyUI `input/`; GUI drop-zone → `MEDIA/comfyui_inputs`, or upstream asset via `parent_id`. **Raster only** — PDF/SVG plans must be rasterized (pdftoppm / CAD export) before staging; skewed phone photos of plans should be deskewed first.
- **prompt** (required): `__PROMPT__` (node 4) — style/furnishing direction over the plan.
- **negative** (optional): `__NEGATIVE__` (node 5).
- **seed** (required): `__SEED__` (node 7) — random int 0..1e15.
- **denoise** (required): `__DENOISE__` (node 7) — float 0.35–0.8, default 0.55. The geometry/fidelity dial this DAG exists for.

## Outputs
`batch_size` PNGs via SaveImage prefix `nixflix/floorplan-render` → `MEDIA/generated/{job_id}/`, returned in `result_json.files`, registered in MEDIA/pool with `parent_id` = source plan asset and the listing id recorded.

## How it works
The proven img2img reference shape: LoadImage (10) → aspect-safe total-pixel cap (11, keeps portrait/landscape plan geometry, kills 4K OOM) → VAEEncode (6) → KSampler (7) at denoise < 1 → VAEDecode (8) → SaveImage (9). Loader chain (nodes 1–3) and sampler recipe (euler/simple) are byte-identical to the proven txt2img reference (job-35d529bcca). Default is flux-schnell 8-step because realtors batch plans; the model chip swaps node 1 to `flux-dev/flux1-dev.safetensors` with steps 20–24 / cfg 3.5 for hero listings and print. The single load-bearing discipline is the **denoise band**: low enough that walls, doors, and room adjacency survive the VAE round-trip, high enough that flat CAD lines become furnished rooms.

## Execution
```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"floorplan-render","payload":<dag/floorplan-render.json with __ keys stripped and __INPUT_IMAGE__/__PROMPT__/__NEGATIVE__/__SEED__/__DENOISE__ substituted>}'
```
→ comfyui_worker strips `__*` keys → ComfyUI `/prompt` → `/history` → file collect into `MEDIA/generated/{job_id}/`.

## Models
Same loader set as the proven txt2img/img2img references (job-35d529bcca, verified live on :8188, 2026-08-15):
- UNET `flux-schnell/flux1-schnell.safetensors` (default) · `flux-dev/flux1-dev.safetensors` (quality chip)
- DualCLIP `flux-dev/t5xxl_fp8_e4m3fn.safetensors` + `flux-dev/clip_l.safetensors`, type `flux`
- VAE `flux-schnell/ae.safetensors` — the ONLY VAELoader-visible FLUX autoencoder; never point node 3 at `flux-dev/ae.safetensors`.

This DAG itself has not yet been run as a job — first-run verification on a real plan is the acceptance step.

## VRAM / time (RTX 3090 Ti 24 GB)
- Same envelope as img2img: schnell bf16 + T5-fp8 + clip_l + VAE, peak ~20–22 GB. First run adds ~30–60 s cold weight load.
- schnell, 8 steps, ≤1 MP: **~5–10 s**. dev swap, 20–24 steps: ~40–80 s fp16 (peak ~23 GB, tight), ~25–45 s at `weight_dtype: fp8_e4m3fn` (~12 GB UNet, near-identical output).
- **Never co-scheduled with the LTX 22B video model** (`video-walkthrough`) — offload thrash / OOM; gpu_pool serializes GPU jobs anyway.

## Failure modes
1. **Placeholder not substituted / plan not staged** → LoadImage hard-error; job fails fast.
2. **PDF/SVG dropped raw** → LoadImage rejects; the Lyv upload path must rasterize before staging (MIME-gate the drop-zone).
3. **denoise < 0.35** → output ≈ input ("nothing happened" complaint — the plan is already a render to the user).
4. **denoise > 0.75–0.8** → walls move, doors relocate, rooms merge. For realty that is a **misrepresentation risk**, not an aesthetic bug — the chip caps at 0.8 and the UI should flag anything above 0.75.
5. **Low-res scan (<512 px long side)** → mushy walls after the VAE round-trip; request a better export — there is no in-graph upscale leg (see gaps).
6. **Skewed phone-photo plans** → the skew survives into the render and reads as drunk walls; a deskew/perspective pre-pass (ImageMagick) belongs before staging.
7. **Prompt without the plan camera** → model drifts to an interior photo at moderate denoise; the prompt chip note exists for this.
8. **cfg cranked on schnell** → oversaturated/halos; schnell wants cfg 1.0.
9. **flux-dev VAE trap** → only `flux-schnell/ae.safetensors` is loadable.

## Honest gaps
- **No geometry lock.** There is no ControlNet (lineart/depth) pass in this graph — wall fidelity at higher denoise is denoise-band discipline, not a guarantee. A ControlNet-locked variant (controlnet_aux preprocessors) is the v2 upgrade and is NOT installed on this box.
- **Marketing visualization, not a measured drawing.** Even inside the band, FLUX can nudge a wall or drop a closet. Listing copy must not present the render as to-scale; the source plan remains the document of record.
- **No text/dimension overlay.** Core ComfyUI here has no text-render node and FLUX renders glyphs unreliably — room labels, dimensions, and compass are a post-pass composite (PIL/HTML) in the listing layer.
- **No upscale leg.** `upscale_models/` is EMPTY — 4x-UltraSharp/RealESRGAN must be downloaded before chaining `upscale-4x` onto print-flyer output; until then 2.0 MP on node 11 is the ceiling.
- **Multi-floor plans** are one image per job — fire one job per floor under the same listing parent.
- **Walkthrough continuity.** The `video-walkthrough` sibling consumes this render as its still-frame parent, but there is no shared seed/identity lock between them — style drift between the still and the video is expected until the LTX side gains an identity anchor.
