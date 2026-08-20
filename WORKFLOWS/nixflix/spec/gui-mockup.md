# gui-mockup — Text-to-GUI-Mockup Fast Lane

- **id:** `gui-mockup` · **stage:** `image` · **kind:** `txt2img` · **dag:** `WORKFLOWS/nixflix/dag/gui-mockup.json`
- **Lane position:** design/commerce lane — `idea → gui-mockup (fast visual draft) → gui_behavior board / design_loop HTML iteration → storefront screenshot, rail surface, or pitch-deck visual`
- **Sibling:** `txt2img-hq` — the same 9-node graph on FLUX-dev; when a mockup wins the variant round, re-render it there (or via the engine chip) for the final pixels.
- **Normie name:** **Mock up an app** — *"Describe the screen, get four looks at it in ten seconds. Pick one, then make it real in the design loop."*

## UI affordance
In the design/commerce lane and on any `idea`-stage card: a prompt box ("a dark dashboard with a left icon rail and a kanban canvas…"), an orientation toggle (desktop / mobile), a variant count (1–4), and **▶ Mock it up**. Each output lands as a child asset; the winner carries `parent_id` lineage into the `design_loop` (HTML iteration) or `gui_behavior` (behavior board) stages. AI-power-mouse verb on any surface description: `mock this up…`.

## Pass chips (user-adjustable nodes)
| chip | node | fields | default |
|---|---|---|---|
| prompt | 4 CLIPTextEncode | text | — (**hero**) layout vocabulary, not art style |
| negative | 5 CLIPTextEncode | text | loaded but **inert at cfg 1.0** — live only after the dev swap |
| canvas | 6 EmptyLatentImage | width / height (mult. of 16) | 1344×768 desktop · 768×1344 mobile · 1024² icon/widget |
| variants | 6 EmptyLatentImage | batch_size 1–4 | 1 — 4 = the design-loop fan-out |
| sampler | 7 KSampler | seed / steps / cfg / sampler / scheduler / denoise | schnell recipe: 4 / 1.0 / euler / simple / 1.0 |
| engine | 1 UNETLoader | schnell ↔ dev, weight_dtype | schnell ~8–12 s; dev swap → set node 7 steps=20, cfg=3.5, ~40–80 s |
| precision | 1 UNETLoader | `default` ↔ `fp8_e4m3fn` | fp8 halves UNet VRAM (~12 GB), near-identical output |

Click a chip → only that node's settings → re-run downstream. ComfyUI caches CLIP embeds by input hash, so a seed-only re-roll skips prompt encoding.

## Inputs
- **prompt** (required): `__PROMPT__` → node 4. Layout-first wording wins ("left rail, top command bar, card grid") — FLUX builds UI structure from layout nouns.
- **negative** (optional): `__NEGATIVE__` → node 5. Ignored on the schnell default; pre-loaded for the dev pass.
- **seed** (optional): `__SEED__` → node 7. **denoise** (optional): `__DENOISE__` → node 7, keep at 1.0 — this is a pure txt2img graph.
- No image input. If the job is "restyle an existing screenshot", that is `img2img`/`style-transfer` territory — do not bend this DAG.

## Outputs
1–4 PNGs via SaveImage prefix `nixflix/gui-mockup` → `MEDIA/generated/{job_id}/`, returned in `result_json.files`, registered in MEDIA/pool with lineage to the idea/parent asset.

## Execution
```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"gui-mockup",
       "payload": <dag/gui-mockup.json with __PROMPT__/__SEED__ patched>}'
```
→ comfyui_worker strips `__*` top-level keys (patched 2026-08-15) → ComfyUI `/prompt` → `/history` → file collect. Graph is byte-identical in shape to the proven job-35d529bcca 9-node reference (same loaders, same sampler wiring).

## Models (all present on this box)
- UNET `flux-schnell/flux1-schnell.safetensors` (default) · `flux-dev/flux1-dev.safetensors` (chip swap)
- DualCLIP `flux-dev/t5xxl_fp8_e4m3fn.safetensors` + `flux-dev/clip_l.safetensors`, type `flux`
- VAE `flux-schnell/ae.safetensors` — the only VAELoader-visible FLUX autoencoder; never point node 3 at `flux-dev/ae.safetensors` (it sits under `unet/`).

## VRAM / time (RTX 3090 Ti, 24 GB)
- Schnell bf16, 4 steps @1344×768: **~8–12 s** warm; UNet ~23 GB peak — never co-schedule with the LTX 22B video model resident; gpu_pool serializes.
- fp8 chip: UNet ~12 GB, batch-of-4 variants stays comfortable.
- Dev swap (20 steps, cfg 3.5): **~40–80 s**, storefront-final quality.
- First run after boot adds ~20–60 s weight load.

## Failure modes
1. **Gibberish UI text** — FLUX renders small interface labels semi-legibly at best, and the schnell 4-step pass is worse. Treat text as placeholder texture; the real labels come from the design_loop HTML iteration. Dev swap + 20 steps improves legibility, never guarantees it.
2. **Art-style prompting** ("beautiful, stunning, 4k") → generic poster, not a UI. The hero chip hint exists because layout vocabulary is what produces interface structure.
3. **Negative-prompt confusion** — at cfg 1.0 (schnell) the negative is inert; users expecting it to bite must do the dev swap. The chip says so; do not "fix" it by raising cfg on schnell (quality collapses).
4. **Odd canvas sizes** floor to /8 latents — keep the 16-step increments the chip enforces.
5. **Batch > 2 at bf16 + dev swap** → OOM territory on a shared GPU; variants fan-out is a schnell-lane feature.
6. **Worker pre-2026-08-15** did not strip `__` keys → /prompt 400; patched in comfyui_worker.py.
7. **This is pixels, not a product.** The mockup is a look — interactivity, real data, and shippable surfaces belong to `design_loop` (HTML) and `gui_behavior` (behavior boards). The lane hands off; it does not build.

## Honest gaps
- No ControlNet/screenshot-guidance leg yet: "mock up a variant of THIS existing screen" is not wired here — route through `img2img`/`style-transfer` and expect drift.
- Output tops out at 1344×768 in-graph; `upscale_models/` is EMPTY on this box (4x-UltraSharp/RealESRGAN need downloading) — 1344×768 is presentation-sized, not print-sized.
- No per-platform preset fan-out (that's `banner-set`/`social-pack`); gui-mockup renders ONE surface shape per run.
