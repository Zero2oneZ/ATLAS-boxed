# character-sheet — NIxFlix workflow spec

- **id:** `character-sheet` · **stage lane position:** idea → image → **character** → lipsync → 3D/video scene
- **kind:** `comfyui.character_sheet` · **dag:** `WORKFLOWS/nixflix/dag/character-sheet.json`
- **verified 2026-08-16:** all node classes + PuLID signatures + model names checked against live `/object_info`; full graph passed a `/prompt` structural probe (only the staged image filename is patched at submit time).
- **independently re-verified 2026-08-17:** ImageCrop/FluxGuidance inputs, `fp8_e4m3fn` weight_dtype option, DualCLIP clip ordering vs `web/app.jsx` reference graph, all 5 model names vs live `/models/*`.
- **third pass 2026-08-17 (character-stage fleet agent):** FluxGuidance/ImageCrop/UNETLoader required inputs, ApplyPulidFlux numeric ranges + defaults, insightface provider enum, all 5 model files — re-checked against live `:8188`; graph unchanged.

## Normie-facing
**Character Sheet** — "Drop in one face photo and one sentence; get a locked character sheet — front, side, back plus an expression row — that every later stage (lipsync, 3D, video) reuses as the same person."

## UI affordance
Stage card **② Character** in the lane: a reference drop slot (accepts MEDIA/comfyui_inputs uploads), a subject prompt box ("a wiry woman in a yellow raincoat, silver buzzcut…"), and a **▶ Generate Sheet** button. Output renders as one sheet card with 6 tile children; each tile is an asset with `parent_id` = this job's id, ready to be picked as the next stage's input.

## Pass chips (user-adjustable nodes)
| chip | node(s) | what the user tweaks |
|---|---|---|
| reference | 4 | swap face photo |
| prompt | 5 / 6 | subject + negative |
| identity lock | 13 (+11) | PuLID weight (0–5), start/end window; face-detector provider CPU↔CUDA (CPU default = VRAM headroom, ~1 s slower) |
| engine | 1 + 8 | dev 20-step quality ↔ schnell 4-step fast (fast mode: unet→`flux-schnell/flux1-schnell.safetensors`, steps=4, bypass 13/14 optional) |
| guidance | 14 | 3.5 default |
| canvas | 7 | 1536×1024 (3×2 grid of 512px tiles) |
| sampler | 8 | seed / steps |
| tiles | 20–24, 30 | per-tile x/y/w/h — drag bounds over the sheet, re-run crops only |

Re-running a tile chip re-executes only crop+save — ComfyUI caches everything upstream of node 9.

## Inputs
- **image** (required): one reference photo with a clear, roughly frontal face ≥64px (PuLID/insightface). Staged via MEDIA/comfyui_inputs → ComfyUI input dir; node 4 patched to the filename.
- **text** (required): subject description → patched into the `{{subject}}` slot of node 5.
- **text** (optional): negative prompt override.

## Outputs
`MEDIA/generated/{job_id}/`: `sheet_full_*.png` (1536×1024 primary) + 6 tiles `view_front/side/back_*.png`, `expr_a/b/c_*.png` (512×512 default grid). Tiles carry lineage for lipsync (front/expr tiles) and 3D stage (all views).

## Cost (3090 Ti, 24 GB)
FLUX-dev fp8 (~11.7 GB) + T5-fp8/CLIP-L (~5.2 GB) + VAE + PuLID stack (~2.6 GB) ≈ **20 GB peak** — fits, but not alongside a resident LTX-22B video model; face detector runs on CPU by default to keep ~1 GB of headroom. **Cold ~2–2.5 min** (model loads), **warm ~45–75 s** (20 steps @1536×1024). Schnell fast mode: warm ~15 s, weaker identity.

## Failure modes
1. **No face detected** in reference → PuLID errors, job fails. Guard in UI: face-check on drop.
2. **Multiple faces** in reference → largest wins; identity may be the wrong person.
3. **Grid drift** — the model does not land views exactly on 512px boundaries → tiles mis-crop; user drags tile chips and re-runs crops (cheap, cached).
4. **Back-of-head face** hallucination on back view → negative covers it; regenerate with new seed if persistent.
5. **Identity flattens views** (weight too high) → lower node 13 weight or end_at.
6. **OOM** if LTX 22B GGUF is resident in VRAM → pool worker must serialize/unload.
7. **`__`-key crash** — submit path MUST strip top-level `__*` keys before POST /prompt (probed: ComfyUI 500s). Per-node `_meta` is safe.
8. T5-fp8 truncates very long prompts — keep subject under ~200 words.
