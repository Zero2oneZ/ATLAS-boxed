# store-thumbnail — Listing Thumbnail

- **id:** `store-thumbnail` · **version:** 1.0.0 · **stage lane:** `commerce` — the zero-photo path. Consumes listing copy (text) and emits a 1280x720 storefront card image. Sibling of `product-mockup` (which requires a staged product photo + mask and repaints around pixel-exact product pixels); this one is for listings that have no supplier shot yet — drafts, placeholders, idea-stage storefront art. When a real photo lands, `product-mockup` takes over the listing and this output stays as the draft lineage parent.
- **Normie name:** **Listing Thumbnail**
- **One-liner:** "Type what the product is — get a storefront card image before you ever photograph the thing."

## UI affordance
On a listing draft in store-hub (and in the Shopify import flow): **🖼 Thumbnail** button → prompt box prefilled from the listing title + description → **▶ Generate** → batch chip at 4 gives a variant lottery, pick one as the card. AI-power-mouse verb on a listing draft: `thumbnail this…`. Output lands as a root image asset parented to the listing id; batch variants land as siblings under one job.

## Pass chips (user-adjustable nodes)
| chip | node | fields | default |
|---|---|---|---|
| prompt | 4 CLIPTextEncode | text | — (**hero**) listing copy; ask for bold negative space where the title text will sit |
| negative | 5 CLIPTextEncode | text | empty — **dead on the schnell default (cfg 1.0)**, live after the dev swap; `watermark, text, cluttered background` is a good commerce default |
| canvas | 6 EmptyLatentImage | width x height, batch 1-4 | 1280x720 (store/YouTube card); 1024x1024 for square marketplace listings; multiples of 16 |
| sampler | 7 KSampler | seed / steps / cfg / euler / simple | 4 / 1.0 — after the dev swap: 20 / 3.5 |
| model | 1 UNETLoader | schnell ↔ dev, fp8 toggle | schnell (volume work, ~8-12 s); dev = hero/featured-listing quality |

Click a chip → only that node's settings → re-run downstream (loaders 1-3 and CLIP embeds cache across seed-only re-rolls).

## Inputs
- **prompt** (required): `__PROMPT__` (node 4) — listing title + description or free text.
- **negative** (optional): `__NEGATIVE__` (node 5).
- **seed** (required): `__SEED__` (node 7) — random int 0..1e15.
- **No image inputs.** Nothing is staged into the ComfyUI input dir — that is the whole point of this lane position.

## Outputs
`batch_size` PNGs via SaveImage prefix `nixflix/store-thumbnail` → `MEDIA/generated/{job_id}/`, returned in `result_json.files`, registered in MEDIA/pool with the listing id as parent.

## How it works
The proven 9-node FLUX txt2img graph (byte-identical loader chain + sampler recipe to job-35d529bcca), geometry pinned to 1280x720 — both dims are /16-clean (80x45 latents). Default is flux-schnell 4-step because thumbnails are volume work; the model chip swaps node 1 to `flux-dev/flux1-dev.safetensors` with steps 20 / cfg 3.5 (the txt2img-hq recipe) for featured listings. Thumbnail legibility is a **prompting** concern, not a graph concern: prompt for a single bold subject, clean backdrop, and negative space in the title zone.

## Execution
```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"store-thumbnail","payload":<dag/store-thumbnail.json with __ keys stripped and __PROMPT__/__NEGATIVE__/__SEED__ substituted>}'
```
→ comfyui_worker strips `__*` keys → ComfyUI `/prompt` → `/history` → file collect into `MEDIA/generated/{job_id}/`.

## Models (verified live on :8188, 2026-08-15)
- UNET `flux-schnell/flux1-schnell.safetensors` (default) · `flux-dev/flux1-dev.safetensors` (quality chip)
- DualCLIP `flux-dev/t5xxl_fp8_e4m3fn.safetensors` + `flux-dev/clip_l.safetensors`, type `flux`
- VAE `flux-schnell/ae.safetensors` — the ONLY VAELoader-visible FLUX autoencoder; flux-dev's own `ae.safetensors` sits under `unet/`. Never point node 3 at `flux-dev/ae.safetensors`.

## VRAM / time (RTX 3090 Ti 24 GB)
- schnell fp16, 4 steps, 1280x720 (~0.92 MP): **~8-12 s** warm; batch 4 ≈ 4x. First run adds ~20-30 s weight load.
- dev swap fp16, 20 steps: **~40-80 s**, peak ~23 GB with partial offload — tight; never co-scheduled with the LTX 22B video model (gpu_pool serializes anyway). `weight_dtype: fp8_e4m3fn` halves UNet VRAM (~12 GB), ~25-45 s, near-identical output.

## Failure modes
1. **Negative-prompt confusion** — on the schnell default cfg is 1.0 and the negative is ignored; a user tweaking the negative chip and seeing no change is expected behavior, not a bug. The chip note says so.
2. **cfg cranked on schnell** → oversaturated/halos; schnell wants cfg 1.0. Normie UI caps the slider at 5 with 1.0 marked.
3. **Odd canvas sizes** floor to /8 latents — keep the 16-step increments the chip enforces; platform crops that aren't /16-clean belong in a crop post-pass, not here.
4. **Text in the prompt** ("with the words ACME across the top") → FLUX renders glyphs unreliably and commerce needs crisp type. Do not prompt for title text — see gaps below.
5. **VRAM contention** with an LTX video job → offload thrash / OOM; gpu_pool must serialize GPU jobs (worker already claims serially).
6. **flux-dev VAE trap** → only `flux-schnell/ae.safetensors` is VAELoader-visible.

## Honest gaps
- **No text/title overlay node.** Core ComfyUI on this box has no text-render node and no typography custom pack is installed. Title/price text is a post-pass (PIL/HTML composite in the storefront layer) onto the negative space the prompt was asked to leave. A `DrawText`-style pack is the v2 upgrade.
- **No upscale leg.** 1280x720 is the card size and schnell at 720p is the deliverable; `upscale_models/` is EMPTY — a 4x-UltraSharp/RealESRGAN download is required before any `upscale-4x` chain onto hero banners.
- **No brand kit.** Logo, palette, and font lockups are not in-graph; consistent branding across a store's thumbnails is currently prompt discipline + the post-pass composite. A LoRA per store (see `style-lora-train`) is the real fix.
- **Platform crop variants** (Etsy 2000px, Shopify 2048 sq, YouTube 1280x720) are separate runs via the canvas chip or a crop post-pass — this DAG emits one geometry per job.
