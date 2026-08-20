# batch-grid — NIxFlix workflow spec

- **ID:** `batch-grid` · **Stage:** `util` (review surface — hangs off every image stage)
- **DAG:** `WORKFLOWS/nixflix/dag/batch-grid.json` (ComfyUI API format, posts verbatim via `POST :7830/api/jobs/render {job_type:"comfyui", model_id:"batch-grid", payload}`)

## Normie-facing

**Name:** "Deal me the grid" — one-line: *Takes the batch of takes you just made and lays them out as one contact sheet, so you pick a winner instead of opening four tabs.*

## What it does

Tiles N lane assets into ONE contact-sheet PNG. This is the human-in-the-loop
checkpoint of the lane: `variations` fans an image out into N candidates, this DAG
grids them, the human clicks a cell, and the winning asset's `parent_id` lineage
continues downstream to character-sheet / lipsync / 3D-video. The same surface
works for comparing txt2img vs txt2img-hq outputs, character-sheet tiles, or
store-thumbnail takes.

The judgment is **not** automated here. This is a pure pixel graph — no diffusion
model, no LLM, no vision scoring. Auto-picking a winner is the job of the sibling
util passes (`quality-score`, `auto-tag`), which can read this grid as their input.

## UI affordance

A **"▦ Grid view"** chip on any multi-output card (variations runs, batch renders)
and a multi-select → grid action in the MEDIA/pool browser. Click a cell in the
returned sheet → lane UI maps x/y back to the cell's asset id (cells are recorded
in `result_json` in slot order, column-major math is the UI's) → "keep this one"
sets it as the parent for the next stage and archives the losers.

## Pass chips (user-adjustable nodes)

| Chip | Node | Exposes | Default |
|---|---|---|---|
| Grid | 12 ImageConcatFromBatch | `num_columns`, `max_resolution` | 2 cols / 4096px cap |
| Thumb size | 5–8 ImageScale | `width` × `height`, `crop` | 512×512 center-crop |
| Cells | 1–4 LoadImage | `image` per slot | the N selected assets |
| Output | 13 SaveImage | `filename_prefix` | `nixflix/batch-grid` |

## Inputs

- **1–4 images** (template ships 4 slots): lane assets by `parent_id`, MEDIA/pool
  items, or uploads. The job layer stages each into the ComfyUI `input/` dir and
  patches `__INPUT_IMAGE_1__` … `__INPUT_IMAGE_4__` (nodes 1–4) to bare filenames
  before submit — same staging contract as the other DAGs.
- **Grid geometry** (optional): `num_columns` (node 12), thumb `width`/`height`
  (nodes 5–8, all four must match).

## Outputs

- **One contact-sheet PNG** via SaveImage → `MEDIA/generated/{job_id}/` →
  `result_json.files`. Columns = `num_columns`, rows = ceil(N / columns), tiles
  uniform at the thumb size. Lineage: `parent_id` = cell-1 asset id; the full
  ordered `cells[]` list is recorded in `result_json` so clicks map back to assets.

## Execution

```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"batch-grid","payload":<dag/batch-grid.json with tokens patched>}'
```

comfyui_worker strips the `__*` keys, POSTs the graph to ComfyUI `/prompt`,
polls `/history`, collects the sheet into `MEDIA/generated/{job_id}/`.

## Model requirements

**None.** No UNet, no CLIP, no VAE is loaded. Node classes used — LoadImage,
ImageScale, ImageBatch, ImageConcatFromBatch, SaveImage — are all present on the
live `:8188` install (verified against `/object_info` 2026-08-18;
`ImageConcatFromBatch` exposes `images`, `num_columns` 1–255, `match_image_size`,
`max_resolution`).

## VRAM / time (3090 Ti 24GB)

~0 VRAM — all ops are CPU pixel work. A 2×2 grid of 1024² sources lands in
**under 2 seconds** warm. Because nothing loads into VRAM, this job is safe to
run **concurrently** with a FLUX-dev or LTX video render — it is the one NIxFlix
DAG that does not need gpu_pool serialization (worker still claims serially
today; relaxing that for `__stage:"util"` pixel-only graphs is a scheduler note,
not a requirement).

## Failure modes / honest gaps

1. **N is structural.** ComfyUI API format has no loops — the template ships 4
   slots (2×2). A 9-grid means re-templating: clone a LoadImage+ImageScale pair
   per extra cell, extend the ImageBatch chain, set node 12 `num_columns: 3`.
   The GUI owns that expansion; the DAG does not grow itself.
2. **Partial grids duplicate.** Only 3 assets? Repeat the last filename into
   slot 4 — ImageBatch requires every input wired; LoadImage accepts duplicates.
   The GUI may also crop the doubled tile out of the displayed sheet.
3. **Thumb-size mismatch 400s.** ImageBatch refuses mismatched dimensions; all
   four ImageScale nodes must share one `width`/`height`. The chip enforces this.
4. **Center-crop is lossy for odd aspects.** A wide banner tiled at 512×512
   `crop:"center"` loses its edges. Set `crop:"disabled"` for a squashed-but-
   complete tile instead — the GUI should offer both.
5. **No winner logic.** This DAG tiles; it does not rank. Pair with
   `quality-score`/`auto-tag` (util siblings) if the grid needs a machine
   pre-pick before the human looks.
6. **`__INPUT_IMAGE_N__` must be staged.** LoadImage only reads ComfyUI's
   `input/` dir; unpatched tokens 400 instantly at `/prompt`.
7. **Pre-2026-08-15 workers** did not strip `__` metadata keys → instant 400.
   Patched in comfyui_worker.py.
