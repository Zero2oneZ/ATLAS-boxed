# logo-gen — Logo Maker

- **id:** `logo-gen` · **version:** 1.0.0 · **stage lane:** `commerce` — the brand-identity head of the commerce art pipeline. Consumes a brand name + mark concept (text) and emits a 1024x1024 flat vector-style logo on a solid white field. The output is the **root brand asset** of a storefront: `banner-set`, `avatar-pfp`, `social-pack`, `gui-mockup` and `store-thumbnail` all inherit its mark and palette downstream; `background-remove` cuts the alpha for compositing.
- **Normie name:** **Logo Maker**
- **One-liner:** "Name the brand, describe the mark — get four logo drafts, pick one, re-render it final."

## UI affordance
In store-hub's brand-kit panel (and on any idea-stage asset): **⬢ Logo** button → prompt box ("what's the mark?") → **▶ Generate** with the batch chip at 4 — the draft lottery. Pick a winner → its seed locks → the model chip swaps to flux-dev and re-renders the same seed as the final mark. AI-power-mouse verb on a brand draft: `logo this…`. Output lands as a root image asset parented to the storefront id; batch variants land as siblings under one job.

## Pass chips (user-adjustable nodes)
| chip | node | fields | default |
|---|---|---|---|
| prompt | 4 CLIPTextEncode | text | — (**hero**) brand name + mark idea only; the flat-vector / white-background style suffix is baked into the node after the token — do not duplicate style words in the prompt |
| negative | 5 CLIPTextEncode | text | empty — **dead on the schnell default (cfg 1.0)**, live after the dev swap; `gradient, 3d bevel, drop shadow, photorealistic, busy background, watermark, texture` is a good logo default |
| canvas | 6 EmptyLatentImage | width x height, batch 1-4 | 1024x1024 square (the logo native size — keep square so the mark stays centered); batch 4 = the draft lottery |
| sampler | 7 KSampler | seed / steps / cfg / euler / simple | 4 / 1.0 — after the dev swap: 20 / 3.5; **lock the seed** to carry a chosen draft from schnell onto dev |
| model | 1 UNETLoader | schnell ↔ dev, fp8 toggle | schnell (draft lottery, ~8-12 s/variant); dev = the final mark — wordmarks and fine line detail want dev |

Click a chip → only that node's settings → re-run downstream (loaders 1-3 and CLIP embeds cache across seed-only re-rolls).

## Inputs
- **prompt** (required): `__PROMPT__` (node 4) — brand name + mark concept, e.g. `a geometric fox head` or `interlocking letters NXI`. Spliced **in front of** the baked logo-style suffix (texture-gen `{MATERIAL}` pattern), so a bare mark idea still comes out logo-shaped.
- **negative** (optional): `__NEGATIVE__` (node 5).
- **seed** (required): `__SEED__` (node 7) — random int 0..1e15; the draft-lottery → seed-lock → dev re-render workflow depends on this being stable per variant.
- **No image inputs.** Nothing is staged into the ComfyUI input dir.

## Outputs
`batch_size` PNGs via SaveImage prefix `nixflix/logo-gen/logo` → `MEDIA/generated/{job_id}/`, returned in `result_json.files`, registered in MEDIA/pool with the storefront id as parent. The chosen mark's asset id becomes the palette/mark parent for `banner-set`, `avatar-pfp`, and `social-pack` runs.

## How it works
The proven 9-node FLUX txt2img graph (byte-identical loader chain + sampler recipe to job-35d529bcca), geometry pinned to 1024x1024 (64x64 latents, /16-clean). The logo look is enforced **in-graph by the suffix on node 4**, not by prompt discipline: *flat vector mark, solid pure white background, crisp edges, 2-3 flat colors, generous negative space*. The white field is load-bearing twice: it keeps FLUX away from scenic backdrops, and it is what makes the `background-remove` sibling's white-threshold keying cheap when the mark needs alpha for storefront compositing. Default is flux-schnell 4-step because logo design is a draft lottery — volume first, then the model chip swaps node 1 to `flux-dev/flux1-dev.safetensors` with steps 20 / cfg 3.5 (the txt2img-hq recipe) at the locked seed for the final mark.

## Execution
```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"logo-gen","payload":<dag/logo-gen.json with __ keys stripped and __PROMPT__/__NEGATIVE__/__SEED__ substituted>}'
```
→ comfyui_worker strips `__*` keys → ComfyUI `/prompt` → `/history` → file collect into `MEDIA/generated/{job_id}/`.

## Models (verified live on :8188, 2026-08-15)
- UNET `flux-schnell/flux1-schnell.safetensors` (default) · `flux-dev/flux1-dev.safetensors` (quality chip)
- DualCLIP `flux-dev/t5xxl_fp8_e4m3fn.safetensors` + `flux-dev/clip_l.safetensors`, type `flux`
- VAE `flux-schnell/ae.safetensors` — the ONLY VAELoader-visible FLUX autoencoder; flux-dev's own `ae.safetensors` sits under `unet/`. Never point node 3 at `flux-dev/ae.safetensors`.

## VRAM / time (RTX 3090 Ti 24 GB)
- schnell fp16, 4 steps, 1024x1024 (1 MP): **~8-12 s** warm; the batch-4 lottery ≈ 4x. First run adds ~20-30 s weight load.
- dev swap fp16, 20 steps: **~40-80 s**, peak ~23 GB with partial offload — tight; never co-scheduled with the LTX 22B video model (gpu_pool serializes anyway). `weight_dtype: fp8_e4m3fn` halves UNet VRAM (~12 GB), ~25-45 s, near-identical output.

## Failure modes
1. **Style words in the prompt** — the suffix is baked in; a caller sending "minimal flat vector logo of a fox" doubles the style weight and crowds the mark idea. Send only the mark. The worker note says so.
2. **Negative-prompt confusion** — on the schnell default cfg is 1.0 and the negative is ignored; a user tweaking the negative chip and seeing no change is expected behavior, not a bug. The chip note says so.
3. **cfg cranked on schnell** → oversaturated/halos; schnell wants cfg 1.0. Normie UI caps the slider at 5 with 1.0 marked.
4. **Wordmark text garbling** — schnell 4-step mangles glyphs; FLUX-dev at 20 steps renders short quoted text ("NXI") acceptably but long wordmarks still drift. Keep wordmarks ≤3 words, use the dev swap, and expect to re-roll.
5. **Non-square canvas chip** → the centered-emblem composition skews; square is the logo native size. Platform crops (avatar circle, banner strip) belong to the derivative DAGs, not here.
6. **VRAM contention** with an LTX video job → offload thrash / OOM; gpu_pool must serialize GPU jobs (worker already claims serially).
7. **flux-dev VAE trap** → only `flux-schnell/ae.safetensors` is VAELoader-visible.

## Honest gaps
- **No alpha channel.** FLUX emits RGB on the white field; transparency is a chain onto the `background-remove` dag (in the library), which keys the white cleanly *because* node 4's suffix demanded it. Do not composite the raw output onto colored storefronts without that pass.
- **No SVG / true vector output.** No trace node exists in this ComfyUI install and no vectorizer pack is installed; the deliverable is a 1024² raster. Potrace / vectorizer.ai is an external post-pass — a trace step is the v2 upgrade for real scalability.
- **No upscale leg.** 1024² is the mark's native size and covers favicon→storefront→social uses; print and billboard sizes chain onto `upscale-4x`, but `upscale_models/` is EMPTY — a 4x-UltraSharp/RealESRGAN download is required before that chain runs.
- **No trademark collision check.** Generation does not search existing marks; a generated logo that resembles a registered trademark is a legal risk the storefront owner carries. Human review (or an external similarity search) before the mark ships is a process requirement, not a graph feature.
- **No palette lockup record.** The 2-3 color palette lives only in the pixels; derivative DAGs inherit it via img2img/IPAdapter from the chosen asset, not from a stored brand-kit token. A palette-extraction post-pass (histogram → brand_kit row) is the real fix.
