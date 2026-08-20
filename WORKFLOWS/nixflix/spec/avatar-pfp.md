# avatar-pfp — Identity-Locked Profile Picture

- **id:** `avatar-pfp` · **stage:** `image` (commerce lane) · **dag:** `WORKFLOWS/nixflix/dag/avatar-pfp.json`
- **lane position:** selfie/upload → **avatar-pfp** (1024 sq master + 256 platform tile) → store profile / social-pack / account identity surfaces
- **siblings:** `txt2img-hq` (text-only portrait, no identity lock) · `character-sheet` (same PuLID leg, multi-view sheet instead of one pfp)
- **verified 2026-08-18:** all 16 node classes probed OK against live `:8188 /object_info` (incl. `ImageScale` w/h/crop signature); all 6 model files on disk under the LTX2.3-Studio ComfyUI install.

## Normie-facing
**Avatar Maker** — *"Drop in one selfie, say the vibe ('lilac cyberpunk', 'watercolor bard', 'clean corporate'), get a profile picture that still looks like you — full-size plus the small tile platforms actually serve."*

## UI affordance
On any face photo asset (and in the store/settings identity flow): **🪪 Avatar** button → style-prompt box + identity-strength slider + **▶ Make my avatar**. Result lands as two child assets (`parent_id` = the selfie): the 1024 master and the 256 tile. AI-power-mouse verb on a selfie: `avatar this…`.

## Pass chips (user-adjustable nodes)
| chip | node | fields | default |
|---|---|---|---|
| selfie | 40 LoadImage | image | — (required; the identity source) |
| style prompt | 4 CLIPTextEncode | text | — (**hero**) the avatar direction; lane UI wraps it in the portrait scaffold below |
| identity lock | 13 ApplyPulidFlux (+11) | weight 0–5, start/end window; provider CPU↔CUDA | 1.0, full window, CPU (~1 GB VRAM headroom, ~1 s slower) |
| guidance | 14 FluxGuidance | 1.5–6.0 | 3.5 |
| sampler | 7 KSampler | seed (dice), steps | 20 steps euler/simple, denoise 1.0 fixed |
| engine | 1 UNETLoader | dev fp8 ↔ bf16 ↔ schnell | fp8; schnell swap → steps=4, ~15 s, weaker identity |
| canvas | 6 EmptyLatentImage | 1024×1024 | fixed square — node 15 assumes 1:1 |
| platform tile | 15 ImageScale | 256² lanczos | the size Discord/Mastodon/store avatars actually serve |

Re-rolling the dice (seed) re-runs only 7→8→9/15→16 — ComfyUI caches loaders, both CLIP encodes, and the PuLID face analysis.

## Prompt scaffold (what the lane UI composes into `__PROMPT__`)
The graph takes the final text verbatim; the UI should wrap the user's style phrase:
> `stylized avatar portrait of the person in the reference photo, <USER STYLE>, head and shoulders, centered composition, face fills ~60% of frame, clean gradient studio backdrop, crisp edges, high detail, profile picture`

Recommended negative slot: `blurry, deformed, watermark, text, logo, cropped face, off-center, full body, busy background, frame, border` — mostly inert at cfg 1.0 + FluxGuidance, kept for parity.

## Inputs
- **image** (required): one selfie with a clear, roughly frontal face ≥64 px — `__INPUT_IMAGE__` (node 40), staged via MEDIA/comfyui_inputs → ComfyUI `input/`, or an upstream asset by `parent_id`.
- **prompt** (required): final scaffolded style text — `__PROMPT__` (node 4).
- **negative** (optional): `__NEGATIVE__` (node 5). **seed** int — `__SEED__` (node 7).

## Outputs
Two PNGs → `MEDIA/generated/{job_id}/`, returned in `result_json.files`:
- `pfp_1024_*.png` — 1024×1024 master (primary; store profiles, social-pack source).
- `pfp_256_*.png` — 256×256 platform tile (the size social avatars are served at).

## Consumer example
```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"avatar-pfp","payload":<dag json, __* keys stripped, tokens substituted>}'
```
Via the runner instead: `dag_runner.run("avatar-pfp", {"input_image": "MEDIA/comfyui_inputs/me.png", "prompt": "<scaffolded prompt>", "seed": 1234})` — it strips `__*` keys, stages the selfie into ComfyUI `input/`, substitutes the four tokens, and posts.

## Models (verified on disk 2026-08-18)
- UNET `flux-dev/flux1-dev.safetensors` (fp8_e4m3fn default; `default` = bf16 quality mode)
- DualCLIP `flux-dev/t5xxl_fp8_e4m3fn.safetensors` + `flux-dev/clip_l.safetensors`, type `flux`
- VAE `flux-schnell/ae.safetensors` — the ONLY loadable VAE; `flux-dev/ae.safetensors` sits under `unet/` where VAELoader cannot see it
- PuLID `pulid_flux_v0.9.1.safetensors` + insightface (antelopev2) + EVA02 clip

## VRAM / time (RTX 3090 Ti 24 GB)
fp8-dev (~11.7 GB) + T5-fp8/CLIP-L (~5.2 GB) + VAE + PuLID stack (~2.6 GB) ≈ **20 GB peak** — same envelope as the verified character-sheet graph. **Cold ~2–2.5 min** (model loads), **warm ~30–50 s** (20 steps @1024²). Schnell fast mode: ~15 s warm. NEVER co-schedule with an LTX-22B video job — gpu_pool must serialize.

## Failure modes
1. **No input image staged** → LoadImage hard-errors on node 40; job fails fast. This graph REQUIRES a selfie — text-only avatars are `txt2img-hq`'s job.
2. **No face detected / multiple faces** → PuLID errors or locks the wrong (largest) face; UI should face-check on drop.
3. **Identity too strong, style flattened** → lower node 13 weight toward 0.7 or pull `end_at` in.
4. **Identity too weak** → raise weight toward 1.5–2; past ~3 likeness gains flatten and artifacts creep in.
5. **OOM on shared VRAM** → schnell swap (steps=4) or wait out the resident LTX model.
6. **`__`-key crash** → submit path MUST strip top-level `__*` keys before POST /prompt (probed 2026-08-15: ComfyUI 500s; comfyui_worker strips them). Per-node `_meta` keys are safe.
7. T5-fp8 truncates very long prompts — keep the scaffolded prompt under ~200 words.

## Honest gaps
- **Not a batch/grid tool** — one selfie → one avatar per run. A 4-style contact sheet is N jobs fanned out by the caller (batch-grid is its own util DAG).
- **Non-square canvases untested** — node 15 runs `crop: disabled` because node 6 is fixed 1024²; a non-square canvas chip would need `crop: center` semantics re-checked.
- **No expression/pose control** beyond the prompt — the selfie contributes identity, not pose. Pose-locked avatars need a ControlNet-style leg that is not installed.
- **The 256 tile is a plain lanczos downscale**, not a re-render — correct for platform avatars; a dedicated small-size detail pass is unnecessary at 256².
