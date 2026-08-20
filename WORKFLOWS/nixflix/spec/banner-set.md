# banner-set — Banner Set

- **id:** `banner-set` · **version:** 1.0.0 · **stage lane:** `commerce` — consumes a brand/asset direction from the lane (after `logo-gen`, alongside `social-pack` and `store-thumbnail`) and emits the wide-strip banner formats a storefront/social presence needs. Lineage: `parent_id` = originating brand asset when launched from a lane card.
- **Normie name:** **Banner Set**
- **One-liner:** "Describe your brand's look once — get the YouTube, X, Twitch, Discord, Etsy, LinkedIn and storefront-hero banners in one run, all the same artwork, all pixel-exact sizes."

## UI affordance
On a brand card / storefront settings surface: **▭ Banner Set** button → one prompt box ("wide banner artwork for…") pre-seeded with the central-band composition phrasing + **▶ Make the set**. Result lands as one set card with 7 child artifacts (one per platform), each downloadable and each routable to the platform's publish slot. AI-power-mouse verb on a brand asset: `banner-set this…`. Batch mode: the storefront pipeline fans N brand presets into N sets.

## Pass chips (user-adjustable nodes)
| chip | node | fields | default |
|---|---|---|---|
| prompt | 4 CLIPTextEncode | text | — (**hero**) keep the central-band composition phrasing |
| re-roll | 7 KSampler | seed | dice — new master, all six derives follow |
| sampler | 7 KSampler | steps / euler / simple | 4 |
| model | 1 UNETLoader | schnell ↔ dev | schnell; **HQ mode:** dev swap → steps=20 + FluxGuidance (3.5) between node 4 and node 7 positive |
| precision | 1 UNETLoader | default ↔ fp8_e4m3fn | fp8 halves UNet VRAM (~12 GB) — the batch-friendly mode |
| master canvas | 6 EmptyLatentImage | width × height (/16) | 2560×1440 — changing it changes every derive's crop math |
| platforms | 10–15 ImageScale | width × height per pair | the set itself is the chip — clone a leg to add a platform |

Click a chip → only that node's settings → re-run downstream. Loaders 1–3 and the CLIP encodes cache across re-rolls; the six derive legs are pure pixel ops and cost nothing on a cache hit.

## Inputs
- **prompt** (required): `__PROMPT__` → node 4. Banner art description; the default phrasing anchors the subject to the central horizontal band (see *How it works* — that phrasing is load-bearing).
- **negative** (optional): `__NEGATIVE__` → node 5. Dormant at schnell cfg 1.0; live in dev HQ mode.
- **seed** (required): `__SEED__` → node 7.

No image input — this is a pure txt2img set. (A branded photo → banner variant is `product-mockup`'s masked-repaint job, not this DAG's.)

## Outputs
Seven PNGs → `MEDIA/generated/{job_id}/`, returned in `result_json.files`:

| platform | node | dims | note |
|---|---|---|---|
| YouTube channel banner | 9 (master, direct) | 2560×1440 | native YouTube size — no derive |
| X/Twitter header | 16 | 1504×496 | 1500×500 spec snapped to the 16px latent grid |
| nixstring storefront hero | 17 | 1920×640 | the platform's own hero slot |
| Twitch profile banner | 18 | 1920×480 | |
| Etsy shop banner | 19 | 1200×304 | 1200×300 spec snapped to grid |
| Discord server banner | 20 | 960×544 | 960×540 spec snapped to grid |
| LinkedIn banner | 21 | 1584×400 | 1584×396 spec snapped to grid |

## How it works (one render, six crops)
One FLUX-schnell pass renders the master at 2560×1440 (nodes 1–9, byte-shape sibling of the proven txt2img job-35d529bcca). Each platform leg is a core `ImageScale` with `crop:"center"` — scale-to-cover preserving aspect, then a center crop to the exact target box (signature verified live against :8188 `/object_info` 2026-08-18).

**The safe band is the contract.** The most extreme strips are Twitch (1920×480) and Etsy (1200×304): cover-scaling the 2560×1440 master to those aspects keeps only the **central ~44% horizontal band** — everything above and below is cropped away. The prompt must hold the key subject in that band ("centered composition, key subject in the middle horizontal band, quiet edges"). Bumping the master canvas chip changes every derive's math — the set is coherent because all seven outputs are literally the same pixels.

## Consumer
```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{
        "job_type": "comfyui",
        "model_id": "banner-set",
        "payload": { ...contents of dag/banner-set.json,
                     "__PROMPT__": "wide storefront banner artwork for a hand-poured candle brand, warm amber gradient, centered horizontal composition, key subject in the middle band, clean negative space at top and bottom edges, no text",
                     "__NEGATIVE__": "text, watermark, logo, signature, off-center subject, cluttered edges",
                     "__SEED__": 1234567 }
      }'
```
comfyui_worker strips top-level `__*` keys (mandatory — ComfyUI 500s on them), POSTs the rest verbatim to `/prompt`, collects from `/history`.

## VRAM / time (RTX 3090 Ti 24 GB)
- Schnell bf16 default: UNet ~23.8 GB → partial offload; 4 steps @2560×1440 warm **~25–50 s**; cold adds ~30–60 s model load. The six derives are pixel ops — seconds total.
- fp8 precision chip: UNet ~12 GB, no offload, **~15–25 s** warm — the batch mode when fanning out brand presets.
- Dev HQ mode: schnell→dev + 20 steps + FluxGuidance ≈ txt2img-hq cost at this canvas (**~2–4 min**, tight at 23 GB).
- **Never co-scheduled with the LTX 22B video model** — pool worker must serialize/unload.

## Failure modes
1. **Central-band violation** — prompt drops the composition phrasing and the subject drifts high/low → strips crop it in half. Fix upstream: the UI pre-seeds and should not strip the phrasing.
2. **Text baked into the art** — FLUX text is unreliable for exact brand words; the negative covers it, but the honest path is an HTML/SVG overlay downstream. This DAG ships art, not type.
3. **Master canvas chip changed casually** → all derives' cover-crop math shifts; the 44% band figure no longer holds. Treat node 6 as fixed unless re-deriving the whole set's geometry.
4. **Platform spec drift** — platforms change banner specs; dims live in nodes 10–15 as plain ints, and the ~4px grid snap (e.g. 1504 vs 1500) is within every platform's own crop tolerance.
5. **OOM on shared VRAM** (LTX resident) → fp8 chip or serialize via gpu_pool.
6. **`flux-dev/ae.safetensors` VAE trap** — only `flux-schnell/ae.safetensors` is VAELoader-visible (verified live 2026-08-18); node 3 must not be repointed.
7. **Unstripped `__` keys** → ComfyUI /prompt 500s; worker strips as of 2026-08-15.

## Honest gaps
- **Crops, not recomposition.** Per-platform outputs share one composition; a truly recomposed per-aspect set means running this DAG once per platform with node 6 at native dims (multi-pass mode — 7× cost, not wired today).
- **No overlay/compositor leg.** Brand text, logo lockup and platform safe-area guides are a downstream HTML/SVG step (storefront compositor), deliberately not diffused.
- **Logo fidelity** is `logo-gen` + pixel paste-back territory (`product-mockup` pattern); banner-set does not protect a staged logo because it takes no image input.
