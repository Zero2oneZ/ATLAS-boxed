# background-remove — NIxFlix workflow spec

- **ID:** `background-remove`
- **Stage lane position:** `image` (post-process leg) — runs on any image artifact: a `txt2img`
  output, an uploaded photo, or a frame pulled from a video stage. Its output feeds downstream
  stages: character sheet (clean subject), lipsync (subject + mask region), 3D/video scene
  (sprite/composite layer). Lineage: `parent_id` = source image job.
- **Normie name:** **"Cut Out Subject"** — one click lifts the subject off its background and
  hands back a transparent PNG.
- **UI affordance:** a **✂️ Cut Out** button on any image card in the stage lane (also reachable
  from the AI power mouse: cursor_lens target an asset → verb `image.cutout`). Result lands as a
  child artifact with a checkerboard backdrop; mask PNG attached as a secondary thumb.

## Pass-chips (user-adjustable nodes)

All adjustable knobs live on the single matting node (`RMBG`, id `2`) — the chip panel edits
only this node, then re-runs the graph (ComfyUI caches `LoadImage`, so re-runs are ~free):

| chip | field | default | what it does |
|---|---|---|---|
| `model` | `model` | `RMBG-2.0` | quality tier: `RMBG-2.0` (best, ~880MB) / `INSPYRENET` (fast, ~176MB) / `BEN` / `BEN2` |
| `sensitivity` | `sensitivity` | `1.0` | how aggressively foreground is claimed |
| `edge softness` | `mask_blur` | `1` | feather on the cut edge (0 = hard) |
| `edge grow/shrink` | `mask_offset` | `0` | dilate/erode the matte boundary (±64 px) |
| `res` | `process_res` | `1024` | matting resolution; 2048 for hair/fur close-ups |
| `de-spill` | `refine_foreground` | `false` | Fast Foreground Colour Estimation — fixes color bleed on edges |

## Inputs / outputs

- **In:** one image (`{{INPUT_IMAGE}}` staged via `MEDIA/comfyui_inputs/<uuid>/` → comfy input
  dir). Kinds: generated PNG/JPG, user upload, or a video frame exported upstream.
- **Out:** (1) `cutout.png` RGBA transparent PNG; (2) `cutout_mask.png` binary foreground mask.
  Both land in `MEDIA/generated/{job_id}/` via the standard render-job chain
  (`POST :7830/api/jobs/render {job_type:"comfyui", payload:<this graph>}`).

## VRAM / time (RTX 3090 Ti, 24GB)

- RMBG-2.0 @1024: ≈ 3 GB VRAM, ~2–4 s per image. INSPYRENET: ≈ 1.5 GB, <2 s. `process_res 2048`
  pushes ~8–10 GB — still safe alongside an idle FLUX/LTX cache, but queue it after samplers.

## Failure modes

1. **Not installed (today's state):** node `RMBG` unregistered → ComfyUI rejects at `/prompt`.
2. **First run downloads the model** from HF (`1038lab/RMBG-2.0`); offline HF = node RuntimeError.
   Pre-warm the download before shipping to normies.
3. Missing/stale `{{INPUT_IMAGE}}` staging → `LoadImage` error (GUI must sync the drop zone first).
4. Hair/glass/smoke/motion blur → halo or torn edges; steer user to `de-spill` + `edge softness`
   chips before re-run.
5. No salient subject (flat patterns, crowds) → mask grabs the wrong region. v2 upgrade path:
   the same pack's `Segment` node (GroundingDINO + SAM2) adds a text prompt ("the red car").
6. Animated GIF/WebP/EXR inputs unsupported by `LoadImage` — convert upstream first.

## Status

**ok: false — blocked on one install:** `ComfyUI-RMBG` pack (1038lab) + RMBG-2.0 model. Every
other node in the DAG (`LoadImage`, `MaskToImage`, `SaveImage`) is verified live on :8188.
Zero-install stopgaps exist but are rejected as primary: `BriaRemoveImageBackground` (installed,
but paid Comfy-Org API call) and `ColorToMask` chroma-key (installed, works only when the
upstream prompt forced a solid-color backdrop).
