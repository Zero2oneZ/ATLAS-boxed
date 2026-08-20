# meme-variant — Meme Variants

- **id:** `meme-variant` · **version:** 1.0.0 · **stage lane:** `commerce` — the social-viral path. Consumes a meme concept (text) and emits a 4-cell batch lottery of 1024x1024 meme-card images with caption-zone negative space baked in by prompt discipline. Sibling of `store-thumbnail` (listing cards, 1280x720) and `variations` (img2img near-twins of a liked output); this one is for socials_hub campaigns and store marketing that need volume + variety, not one hero render. When a classic template base or a liked cell needs remixing, `variations` takes over with this output as parent.
- **Normie name:** **Meme Variants**
- **One-liner:** "Describe the joke — get four takes of it, pick one, caption it, ship it."

## UI affordance
In socials_hub campaign composer (and on a store-hub product's marketing tab): **🂠 Meme it** button → prompt box prefilled from the campaign blurb or product description → **▶ Generate** → 4 cells land as one tiled card; pick a cell → caption post-pass (PIL/HTML composite, top/bottom bands) → enqueue to the campaign queue. AI-power-mouse verb on a campaign draft: `meme this…`. Output lands as 4 sibling root assets parented to the campaign/product id; the picked cell becomes parent of the captioned export.

## Pass chips (user-adjustable nodes)
| chip | node | fields | default |
|---|---|---|---|
| prompt | 4 CLIPTextEncode | text | — (**hero**) the meme concept; one bold subject, flat backdrop, ask for empty space top and bottom where captions will sit |
| negative | 5 CLIPTextEncode | text | empty — **dead on the schnell default (cfg 1.0)**, live after the dev swap; `text, watermark, cluttered background` is a good meme default (glyph soup where the caption goes is the classic failure) |
| canvas | 6 EmptyLatentImage | width x height, batch 1-4 | 1024x1024 IG-square; 1024x1280 IG 4:5 feed; 768x1344 story/reel cover; 1280x720 X card; multiples of 16; batch 4 = the variant lottery |
| sampler | 7 KSampler | seed / steps / cfg / euler / simple | 4 / 1.0 — after the dev swap: 20 / 3.5; denoise stays 1.0 (pure txt2img, no source latent) |
| model | 1 UNETLoader | schnell ↔ dev, fp8 toggle | schnell (volume work); dev = campaign-hero quality for the one that goes on the billboard |

Click a chip → only that node's settings → re-run downstream (loaders 1-3 and CLIP embeds cache across seed-only re-rolls). The batch deals fresh noise per cell off a single seed, so one seed re-roll = four new takes with the same settings.

## Inputs
- **prompt** (required): `__PROMPT__` (node 4) — the meme concept: subject, mood, backdrop, caption-zone negative space.
- **negative** (optional): `__NEGATIVE__` (node 5).
- **seed** (required): `__SEED__` (node 7) — random int 0..1e15; one seed feeds the whole batch, KSampler deals distinct noise per cell.
- **No image inputs.** Nothing is staged into the ComfyUI input dir — remixing an existing template base is the `variations` DAG's img2img leg, not this graph.

## Outputs
`batch_size` (default 4) PNGs via SaveImage prefix `nixflix/meme-variant` → `MEDIA/generated/{job_id}/`, returned in `result_json.files`, registered in MEDIA/pool with the campaign/product id as parent. The graph deliberately returns cells, not a baked grid image — tiling is GUI-side.

## How it works
The proven 9-node FLUX txt2img graph (byte-identical loader chain + sampler recipe to job-35d529bcca), geometry pinned to 1024x1024 (64x64 latents, /16-clean), batch_size 4 so one click deals four distinct takes. Default is flux-schnell 4-step because memes are volume work — the idea-to-post loop rewards ten fast lotteries over one slow hero. The model chip swaps node 1 to `flux-dev/flux1-dev.safetensors` with steps 20 / cfg 3.5 (the txt2img-hq recipe) for campaign-hero output. Meme legibility is a **prompting** concern, not a graph concern: prompt for one bold readable subject, a flat or clean backdrop, and explicit empty space in the top and bottom caption zones — then never ask FLUX to render the words.

## Execution
```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"meme-variant","payload":<dag/meme-variant.json with __ keys stripped and __PROMPT__/__NEGATIVE__/__SEED__ substituted>}'
```
→ comfyui_worker strips `__*` keys → ComfyUI `/prompt` → `/history` → file collect into `MEDIA/generated/{job_id}/`.

## Models (verified live on :8188, 2026-08-15)
- UNET `flux-schnell/flux1-schnell.safetensors` (default) · `flux-dev/flux1-dev.safetensors` (quality chip)
- DualCLIP `flux-dev/t5xxl_fp8_e4m3fn.safetensors` + `flux-dev/clip_l.safetensors`, type `flux`
- VAE `flux-schnell/ae.safetensors` — the ONLY VAELoader-visible FLUX autoencoder; flux-dev's own `ae.safetensors` sits under `unet/`. Never point node 3 at `flux-dev/ae.safetensors`.

## VRAM / time (RTX 3090 Ti 24 GB)
- schnell fp16, 4 steps, 1024x1024, batch 4: **~25-45 s** warm (sampling scales with batch); single cell ~8-12 s. First run adds ~20-30 s weight load.
- dev swap fp16, 20 steps, batch 4: **~2-4 min**, peak ~23 GB with partial offload — tight; never co-scheduled with the LTX 22B video model (gpu_pool serializes anyway). `weight_dtype: fp8_e4m3fn` halves UNet VRAM (~12 GB), roughly halves wall time, near-identical output.

## Failure modes
1. **Negative-prompt confusion** — on the schnell default cfg is 1.0 and the negative is ignored; a user tweaking the negative chip and seeing no change is expected behavior, not a bug. The chip note says so.
2. **Rendered-text temptation** — prompting "with the words DRAKE NO across the top" → FLUX glyph soup, unreliably spelled. Captions are the post-pass (see gaps); the prompt should ask for empty space, not words.
3. **cfg cranked on schnell** → oversaturated/halos; schnell wants cfg 1.0. Normie UI caps the slider at 5 with 1.0 marked.
4. **Busy composition** — multi-subject prompts read as noise at meme-glance distance; one subject, flat backdrop, high contrast. This is prompt discipline the campaign composer template should enforce.
5. **Odd canvas sizes** floor to /8 latents — keep the 16-step increments the chip enforces; platform crops that aren't /16-clean belong in a crop post-pass, not here.
6. **VRAM contention** with an LTX video job → offload thrash / OOM; gpu_pool must serialize GPU jobs (worker already claims serially).
7. **flux-dev VAE trap** → only `flux-schnell/ae.safetensors` is VAELoader-visible.

## Honest gaps
- **No caption/text node.** Core ComfyUI on this box has no text-render node and no typography custom pack is installed. The Impact-font top/bottom caption bands that make a meme a meme are a PIL/HTML composite post-pass in the socials_hub layer, onto the negative space the prompt was asked to leave. A `DrawText`-style pack is the v2 upgrade.
- **Single-panel only.** Multi-panel formats (drake 2-panel, expanding brain, galaxy brain N-panel) are batch cells + GUI-side layout composition, not an in-graph structure. Two coordinated cells with a shared subject want character-consistency tooling (`character-consistent-set`), which this graph deliberately does not carry.
- **No template library.** Classic meme template bases (the actual recognizable images) are not in-graph and carry their own copyright posture; remixing a staged template base is the `variations` img2img leg with the base as `__INPUT_IMAGE__`-style source — this DAG is the zero-source generation lane.
- **No upscale leg.** 1024x1024 is the social deliverable; `upscale_models/` is EMPTY — a 4x-UltraSharp/RealESRGAN download is required before any `upscale-4x` chain onto print or billboard crops.
- **No brand-safety or taste filter in-graph.** The 4-cell lottery is the filter — a human (or the `quality-score` util pass) picks the shippable cell. Automated brand-safety scoring is a post-pass, not a sampler concern.
- **No brand kit.** Logo, palette, and mascot lockups are not in-graph; consistent brand memes are prompt discipline + the caption post-pass. A per-brand LoRA (see `style-lora-train`) is the real fix.
