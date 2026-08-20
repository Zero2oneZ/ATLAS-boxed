# social-pack — Social Identity Pack

- **id:** `social-pack` · **stage lane:** `image` (commerce lane) — the one-click bundle sibling of `banner-set` / `avatar-pfp` / `store-thumbnail`. One prompt + one seed fans out into every platform size in a single ComfyUI prompt. Consumes a brand/subject description; emits six storefront/socials-ready PNGs. Lineage: all six outputs are children of the job, siblings of each other.
- **Normie name:** **Social Pack**
- **One-liner:** "Describe the brand once — get the profile picture, the thumbnail, the headers, and the story cover in one go, all looking like they came from the same shoot."

## UI affordance
On any brand asset, storefront, or freshly-minted zNix card: **📣 Social Pack** button → one prompt box ("what is this brand/channel about?") + **▶ Make the pack**. Six results land as a child asset group. AI-power-mouse verb on a brand asset: `pack this…`. Re-roll per-slot: each leg's sampler chip re-runs only that leg (loaders 1–3 and the other legs' latents cache across re-rolls).

## Pass chips (user-adjustable nodes)
| chip | node | fields | default |
|---|---|---|---|
| engine | 1 UNETLoader | unet_name | flux-schnell; dev swap → steps=20 on all four samplers, negative goes live — never co-schedule with LTX video |
| square prompt | 10 CLIPTextEncode | text | `__PROMPT__` + icon-safe suffix (**hero**) |
| wide prompt | 20 CLIPTextEncode | text | `__PROMPT__` + thumbnail suffix (title space on right third) |
| banner prompt | 30 CLIPTextEncode | text | `__PROMPT__` + 3:1 panorama suffix (wordmark runway) |
| story prompt | 40 CLIPTextEncode | text | `__PROMPT__` + 9:16 suffix (caption room at bottom) |
| negative | 4 CLIPTextEncode | text | shared by all four samplers; inert at cfg 1.0 |
| square sampler | 12 KSampler | seed, steps | re-roll the pfp+IG pair only |
| wide sampler | 22 KSampler | seed, steps | re-roll the thumbnail only |
| banner sampler | 32 KSampler | seed, steps | re-roll X+LinkedIn headers only |
| story sampler | 42 KSampler | seed, steps | re-roll the story cover only |
| square canvas | 11 EmptyLatentImage | 1024×1024 | keep multiples of 16 |
| wide canvas | 21 EmptyLatentImage | 1280×720 | YouTube thumb / OG card |
| banner canvas | 31 EmptyLatentImage | 1536×512 | native 3:1 — crops 34/36 assume this size |
| story canvas | 41 EmptyLatentImage | 1080×1920 | heaviest leg (~2MP); 720×1280 for drafts |
| X header crop | 34 ImageCrop | x, y | 1500×500 window at 18,6 — drag to reframe |
| LinkedIn crop | 36 ImageCrop | y | 1536×384 (4:1) window at y=64, then lanczos → 1584×396 |

## Inputs
- **prompt** (required): `__PROMPT__` — brand/subject description, substituted into nodes 10/20/30/40 ahead of each leg's hardcoded composition suffix. The suffixes do the per-aspect framing; the caller only describes the subject.
- **negative** (optional): `__NEGATIVE__` → node 4, shared by all four samplers. Inert at schnell cfg 1.0; live after the dev swap.
- **seed** (required): `__SEED__` → all four samplers (12/22/32/42). Same seed across different aspect ratios yields related-but-not-identical compositions — that family cohesion is the point. Diverge per-leg via the sampler chips.

## Outputs
Six PNGs via SaveImage prefix `nixflix/social-pack/` → `MEDIA/generated/{job_id}/`, returned in `result_json.files`:

| file | size | platform slot |
|---|---|---|
| `pfp_1024` | 1024×1024 | profile picture, all platforms |
| `ig_post_1080` | 1080×1080 | Instagram square post (lanczos +5% from the square render, no model) |
| `thumb_1280x720` | 1280×720 | YouTube thumbnail / OG link card / Twitter card |
| `x_header_1500x500` | 1500×500 | X/Twitter header (lossless crop from the 3:1 render) |
| `linkedin_1584x396` | 1584×396 | LinkedIn banner (4:1 crop + lanczos +3%) |
| `story_1080x1920` | 1080×1920 | story / reel / TikTok cover |

## Execution
```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"social-pack","payload":<dag/social-pack.json with __PROMPT__/__NEGATIVE__/__SEED__ substituted>}'
```
comfyui_worker strips `__*` keys → ComfyUI `/prompt` → `/history` → file collect. The four sampler legs run sequentially inside one prompt against one model load — the pack costs one load + ~5MP of 4-step diffusion instead of five separate jobs.

## Models (verified on this box)
- UNET `flux-schnell/flux1-schnell.safetensors` (default) · swap chip: `flux-dev/flux1-dev.safetensors`
- DualCLIP `flux-dev/t5xxl_fp8_e4m3fn.safetensors` + `flux-dev/clip_l.safetensors`, type `flux`
- VAE `flux-schnell/ae.safetensors` — the ONLY VAELoader-visible ae; never point node 3 at `flux-dev/ae.safetensors`
- Loader chain (1–3) is byte-identical in shape to the live-proven txt2img reference (job-35d529bcca). All graph nodes are core classes (`EmptyLatentImage`, `KSampler`, `VAEDecode`, `ImageScale`, `ImageCrop`, `SaveImage`) — no custom packs required.

## VRAM / time (RTX 3090 Ti 24 GB)
- schnell default: one model load + four 4-step passes ≈ **35–55 s** total warm; first run adds ~20 s weight load. The 1080×1920 story leg is the heaviest single pass (~2MP, ~25–35 s of it).
- dev swap: four 20-step passes ≈ **3–6 min**; fp8 chip on node 1 halves UNET VRAM (~12 GB). **Never co-schedule the dev swap with an LTX-22B video job** (VRAM).

## Failure modes
1. **Unsubstituted tokens** → `__SEED__` reaches KSampler as a string and /prompt 400s. The submitter patches tokens before POST; the worker does not.
2. **Odd canvas sizes** are floored to /8 latents — keep the 16-step increments the canvas chips enforce, and remember crops 34/36 assume the 1536×512 banner canvas; shrink the canvas and the crops clip.
3. **Title text baked into pixels** — FLUX still renders garbled text when prompted for it. The suffixes steer *space* for text ("no text" on banner/story); overlay the actual wordmark downstream (storefront/theme layer), never in-graph.
4. **Family drift on per-leg re-roll** — re-rolling one sampler with a new seed breaks cohesion with the other five outputs. That is a feature (chips are per-leg on purpose); re-roll all four with one shared seed to re-cohere.
5. **VRAM contention** with an LTX video job → offload thrash / OOM. gpu_pool serializes GPU jobs; the story leg at 1080×1920 is the first to OOM if contention slips through — drop it to 720×1280 for draft passes.
6. **Worker pre-2026-08-15** did not strip `__` keys → would 400; patched in comfyui_worker.py.

## Honest gaps
- **No true 2560×1440 YouTube banner in-graph.** Native FLUX at that size is VRAM-heavy and the honest route is render-then-upscale — but `upscale_models/` is EMPTY on this box, so the `upscale-4x` dag (and any 4K social variant) stays stubbed until 4x-UltraSharp/RealESRGAN is downloaded. Today: use `x_header_1500x500` as the YouTube banner placeholder; YouTube's safe-area crop accepts it.
- **No text rendering.** Wordmarks/handles are composed downstream; the graph only reserves clean space for them.
- **lanczos, not a model, covers the +3%/+5% size bumps** (1024→1080, 1536×384→1584×396). At those ratios it is indistinguishable; anything larger routes through `upscale-4x` (see gap 1).
- **No face identity lock.** If the brand is a person, run `avatar-pfp` (PuLID) for the pfp slot instead and take the remaining five outputs from this pack.
