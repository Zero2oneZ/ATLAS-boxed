# NIxFlix — `variations` (stage: image)

**Normie name:** "Remix this one" — hover any image output, get a 2x2 grid of near-twins and fresh takes; pick one to keep the lane moving.

## Stage-lane position
`idea →` **image** `→ character sheet → lipsync → 3D/video scene`.
This is the second click in the lane: the idea stage's txt2img produced a liked output, and variations fans it out before the user commits to a character sheet. Lineage: every grid cell records `parent_id` = the liked asset's id, so the chosen cell becomes the parent of the character-sheet stage.

## UI affordance
- A **✦ Variations** chip on every image output card (next to the pass chips).
- Click → runs this DAG with defaults (batch 4, denoise 0.55), grid lands as one output card holding N cells.
- The card's pass chips (below) expose the knobs; tweak + click again re-runs. ComfyUI caches model loads between runs, so the second click is much faster.

## Pass chips exposed (user-adjustable nodes)
| Chip | Node | What it does |
|---|---|---|
| **strength** | `9.denoise` | 0.35–0.6 = close variants; **1.0 = pure seed variations** (source image ignored, prompt-only batch) |
| **grid** | `8.amount` | grid size: 2 / 4 / 9 (max 64, but 9 is the sane 3090 Ti ceiling) |
| **seed** | `9.seed` | lock to reproduce a grid, shuffle for a new deal |
| **steps** | `9.steps` | 4 default (schnell recipe); bump to 8 if cells look soft |
| **prompt** | `4.text` | carried from the liked output; small edits steer the whole grid |
| **source** | `6.image` | swap which asset is being remixed |

Loaders (`1`,`2`,`3`) are locked — model identity is not a normie decision.

## Inputs
- **image** (required): the liked output, staged into `MEDIA/comfyui_inputs/` by the job layer; node 6 placeholder `__SOURCE_IMAGE_IN_COMFYUI_INPUTS__` is patched before submit.
- **text** (required): the liked output's positive prompt, patched into node 4.
- **text** (optional): negative prompt, node 5 (schnell at cfg 1.0 largely ignores it).

## Outputs
- N images via one SaveImage batch; worker collects them into `MEDIA/generated/{job_id}/`, `result_json.files` length = N. The GUI tiles them into the grid card — the graph deliberately returns cells, not a baked grid image.

## Estimated cost (3090 Ti, 24 GB)
- VRAM peak ~20–22 GB — fits **only** via ComfyUI weight offloading (bf16 schnell UNET is ~24 GB on disk; t5xxl-fp8 + clip_l + VAE add ~5.5 GB). Proven by txt2img job-35d529bcca.
- Time: ~60–120 s for batch 4 at 4 steps (first run loads weights; warm re-runs ~30–60 s). Batch 9 roughly doubles sample+decode time.
- Do not co-schedule with an LTX video job on the same GPU.

## Failure modes
- **Source image not staged** → LoadImage "image not found"; the job layer must copy the asset into the ComfyUI input dir first.
- **Denoise < ~0.3** → cells are near-identical to the source; looks like a no-op.
- **Denoise 1.0 at 4 steps on busy prompts** → under-cooked detail (schnell recipe limit); the steps chip at 8 is the fix.
- **Prompt not carried over** → grid drifts from the liked image's intent; node 4 patch is mandatory.
- **VRAM contention** (LTX job, second ComfyUI tenant) → CUDA OOM; worker must serialize.
- **Batch ≥ 9 at 1024²** → decode memory spike + slow; warn in UI.

## Caveats
- All model names verified live against ComfyUI :8188 (`/models/diffusion_models|vae|text_encoders`, 2026-08-14) and all node classes confirmed in `/object_info`.
- Grid *composition* is GUI-side; stock ComfyUI has no image-grid node in this install.
- Style/identity-locked variations (IPAdapter/PuLID) are **not** used here — those packs aren't symlinked into this install; character consistency belongs to the character-sheet stage.
