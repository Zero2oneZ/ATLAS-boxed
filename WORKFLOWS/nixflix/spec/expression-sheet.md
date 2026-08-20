# expression-sheet — NIxFlix workflow spec

- **id:** `expression-sheet` · **stage lane position:** idea → image → **character** → lipsync → 3D/video scene
- **kind:** `comfyui.expression_sheet` · **dag:** `WORKFLOWS/nixflix/dag/expression-sheet.json`
- **verified 2026-08-17 (second independent pass):** all 14 class_types against live `/object_info` (incl. PuLID-Flux-Enhanced signatures: ApplyPulidFlux weight/start_at/end_at/fusion/use_gray, loader input names); all 5 model filenames against `/models/*` + on disk (`flux-dev/flux1-dev.safetensors`, T5-fp8 + CLIP-L, `flux-schnell/ae.safetensors` VAE, `pulid_flux_v0.9.1.safetensors`, EVA02 clip_vision, antelopev2 insightface pack); FluxGuidance / ImageGrid (columns/cell_width/cell_height/padding) / ImageBatch confirmed in core; patch-token contract confirmed line-by-line against `BACKEND/logic/nixflix/dag_runner.py`.
- **sibling of `character-sheet`:** that one is the multi-view single-canvas sheet; THIS one is the per-expression deep pass — six independent branches so every expression is its own chip.

## Normie-facing
**Expression Sheet** — "One face photo, one sentence: get the same person six ways — neutral, happy, sad, angry, surprised, disgusted — plus a 3×2 contact sheet. Each expression is separately re-runnable."

## UI affordance
On stage card **② Character**, below the character-sheet output: **▶ Expression Sheet** button + reference drop slot + subject box. Output renders as one grid card (primary) with 6 tile children; every tile is an asset with `parent_id` = job id, pickable as lipsync-stage input (mouth shapes) or 3D-stage blendshape reference.

## Pass chips (user-adjustable nodes)
| chip | node(s) | what the user tweaks |
|---|---|---|
| reference | 4 | swap face photo (runner stages + patches filename) |
| subject | 10–15 (`__PROMPT__` slot) | one-line description, injected into all six prompts |
| identity lock | 8 (+6) | PuLID weight 1.0 (raise ~1.2 if drift, lower ~0.8 if expressions look pasted-on); detector CPU↔CUDA |
| **expression ×6** | **10 / 11 / 12 / 13 / 14 / 15** | **one prompt chip per expression — re-run only that tile** |
| guidance ×6 | 20–25 | 3.5 default; ~4.5 if an expression reads too subtle |
| sampler ×6 | 30–35 | seed is `__SEED__` injected once — identical across branches by design; steps 20 dev / 4 schnell |
| engine | 1 + 30–35 + 20–25 | dev fp8 quality ↔ schnell fast mode (unet→`flux-schnell/flux1-schnell.safetensors`, steps=4, guidance=1.0) |
| negative | 9 | base negative hardcoded; user text appended via `__NEGATIVE__` |
| tile size | 16 | 1024×1024 (768 for VRAM squeeze) |

Re-running expression chip N re-executes only branch N (sampler+decode+save) — ComfyUI caches the PuLID'd model (node 8), text encodes, and the other five branches.

## Inputs
- **image** (required): one clear, roughly frontal face ≥64px. Passed as `fields.input_image` (MEDIA/comfyui_inputs drop, `MEDIA/generated/…` path, `/generated/…` URL, or absolute path) → dag_runner stages into ComfyUI input dir and force-patches node 4. Job fails without it.
- **text** (required): subject description → `__PROMPT__` in nodes 10–15.
- **text** (optional): `negative` → appended to node 9 via `__NEGATIVE__`. **int** (optional): `seed` override → all six branches.

## Outputs
`MEDIA/generated/{job_id}/`: `_grid_*.png` (3×2 contact sheet, 3088×2056, primary) + `01_neutral … 06_disgusted` tiles (1024×1024). Tiles carry lineage for lipsync (happy/surprised = mouth-open shapes) and the 3D/video stage (expression morph targets).

## Cost (3090 Ti, 24 GB)
FLUX-dev fp8 (~11.7 GB) + T5-fp8/CLIP-L (~5.2 GB) + VAE + PuLID stack (~2.6 GB) ≈ **20–21 GB peak** — face detector on CPU for headroom; will not fit alongside a resident LTX-22B. **Cold ~3–4 min** (loads + 6 T5 encodes), **warm ~1.5–2.5 min** (6 × 20 steps @1024², ~15–20 s each). Schnell fast mode: warm ~45–70 s.

## Failure modes
1. **No face detected** in reference → PuLID raises, job fails. UI guard: face-check on drop.
2. **Multiple faces** → largest wins, possibly the wrong person.
3. **Identity drift between tiles** (same seed mitigates pose/lighting, PuLID locks face) → raise node 8 weight; still drifting → lower guidance on the worst tile.
4. **Expression too subtle** on dev (guidance-distilled softening) → raise that branch's guidance to ~4.5 or strengthen the descriptor in its prompt chip.
5. **Expression too stiff/face pasted-on** → PuLID weight too high; drop to ~0.8.
6. **Shared-seed tradeoff** — re-rolling seed changes ALL six tiles (coherence is the feature); to redo one tile, keep seed, edit only its prompt chip.
7. **OOM** if LTX 22B resident → pool worker serializes/unloads; or tile size 768 / schnell mode.
8. **`__`-key crash** — dag_runner AND comfyui_worker both strip top-level `__*` keys before POST /prompt (verified in source). `_meta` per node is safe.
9. T5-fp8 truncates long prompts — subject under ~200 words.
10. **No token_gate VERB registered yet** — VERB_DAGS has no `media.expression_sheet` entry; invoke by name: `dag_runner.run("expression-sheet", {prompt, input_image, seed?})`.
