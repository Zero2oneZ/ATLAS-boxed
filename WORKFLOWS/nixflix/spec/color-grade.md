# color-grade — NIxFlix workflow spec

- **Stage lane:** `image` — a *pass chip* under any image output (idea → **image** → character sheet → lipsync → 3D/video). Output re-enters the lane with `parent_id` = input asset. This is the canonical "color pass" example for the pass-chip UX.
- **Normie name:** **Color Pass** — "Give it the movie look."
- **UI affordance:** `🎞 Color Pass` chip under every image asset; opens the grade tray (intensity slider, look prompt, tint swatches). Re-running a chip re-executes only downstream — ComfyUI caches VAEEncode/conditioning intermediates.
- **DAG:** `WORKFLOWS/nixflix/dag/color-grade.json` — strip `__*` top-level keys before submit (ComfyUI `/prompt` 500s on them, verified); per-node `_meta` is fine. All nodes + models re-verified live on :8188 2026-08-17.

## What it does

Two-tier linear pipe. **Tier 1 — deterministic filmic grade** (pixel space, no drift): exposure → filmic contrast → teal shadow wash (#0E4D54, soft_light) → amber highlight wash (#E8963C, overlay); washes auto-size via GetImageSize. **Tier 2 — optional FLUX-schnell polish**: low-denoise img2img steered by the look prompt. denoise 0.25 at 4 steps = 1 effective step — polishes without moving content; denoise 0.0 = pure deterministic grade.

## Inputs

| input | kind | lands on |
|---|---|---|
| `image` | parent image asset | node `1` — GUI stages into ComfyUI `input/` (comfyui_inputs contract), substitutes `__INPUT_IMAGE__` |
| `grade_prompt` | text / preset | node `13` (`__GRADE_PROMPT__`) |
| `negative` | text | node `14` (parity only — ignored at cfg 1.0) |
| `seed` | int | node `15` (`__SEED__`) |
| `denoise` | float 0.0–0.5 | node `15` (`__DENOISE__`), default 0.25 |

## Pass chips (user-adjustable nodes)

| chip | node.field | range | default |
|---|---|---|---|
| **intensity** (hero) | `15.denoise` | 0.0–0.5 | 0.25 |
| look prompt | `13.text` | free text / presets | cinematic teal-amber 35mm |
| exposure | `3.factor` | 0.8–1.2 | 0.97 |
| contrast | `4.factor` | 0.8–1.5 | 1.12 |
| shadow tint | `6.blend_factor` + swatch → `5.color` | 0.0–0.3 | 0.10 teal |
| highlight tint | `8.blend_factor` + swatch → `7.color` | 0.0–0.3 | 0.07 amber |
| model | `11.unet_name` | schnell ↔ dev | schnell (dev ⇒ steps ≥ 20) |
| sampler | `15.steps/sampler_name/scheduler` | advanced popover | 4 / euler / simple |

Tier-1 tweaks are sub-second pixel ops (<1s warm); intensity/prompt tweaks re-run the sampler leg only (~5–10s warm).

## Outputs

One graded PNG (`SaveImage` prefix `nixflix/color-grade` → worker collects to `MEDIA/generated/{job_id}/`, `result_json.files[0]`). GUI records lineage `parent_id` = input asset; feeds the next lane slot.

## VRAM / time (3090 Ti, 24GB)

- Tier 1 only (denoise 0.0): ~0.4GB (VAE round-trip), <2s warm.
- Full pipe: schnell 12GB + T5-fp8 4.9GB + clip_l 0.25GB + VAE 0.35GB → peak ≈ 17GB; encoders offload after conditioning. Keep clear of a resident LTX 22B.
- Cold ~30–45s (model load), warm ~6–12s at 1024²/4 steps/denoise 0.25.

## Failure modes

1. **LoadImage 400** — parent asset not staged into ComfyUI `input/` first.
2. **Submit-time 500** — `__*` keys not stripped before `/prompt`.
3. **Content drift** — denoise >0.5 turns it into img2img; slider clamps at 0.5.
4. **Tint banding on smooth gradients** — keep wash factors ≤0.3 (chip clamp).
5. **Flat result at intensity 0** — correct behavior (deterministic-only); raise intensity for AI polish.
6. **OOM on dev preset** — dev bf16 ≈24GB; model chip on dev must raise steps and warn.

## Honest note

No LUT support on this install (`/models/luts` absent, no LUT node loaded) — the look is built from blends + prompt steering, not a real .cube LUT. v2 path: `ColorMatchV2` (already live) to grade from a reference still, or drop `.cube` files + a LUT-loader pack.
