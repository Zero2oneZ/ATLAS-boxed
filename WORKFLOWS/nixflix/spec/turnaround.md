# turnaround — 360 Turnaround (character stage)

**Stage lane:** idea → image → **character** → lipsync → 3D/video scene. Consumes the
image/character stage's portrait or sheet front-view; produces a true 360-degree frame
set the 3D leg (Trellis2-GGUF image→3D, installed) and sculpting/modeling references
expect. Lineage: `parent_id` = the upstream character asset job.

**Normie name:** "360 Turnaround"
**One-liner:** *"The camera walks a full circle around your character and hands you the
8 views — front to back, ready for 3D."*

**UI affordance:** `🔄 Turnaround` button on any character asset card. Output lands as
one orbit video + 8 frames + one 4x2 contact sheet, each stamped `parent_id` = this job,
so the stage lane links forward into 3D/video scene.

> Supersedes the earlier FLUX 4-panel sheet version (2026-08-15): that made 4 loosely
> consistent panels with crop-drift risk; this makes 8 temporally-consistent views from
> one continuous orbit. The quick-sheet use case stays with `character-sheet`.

## How it works

LTX-2.3 22B (fp8) image-to-video, mirroring the proven LTX2.3-Studio `i2v.json` chain:
the input portrait is VAE-locked as frame 0 (`LTXVImgToVideoInplace`, strength 0.8,
applied in both passes) and the prompt drives one smooth 360-degree camera orbit.
Two-pass sampling: 8-step base at 360x640 (distilled dynamic LoRA @ 0.6, euler_ancestral,
manual sigmas) → x2 spatial latent upscale → 4-step refine at 720x1280. 6 s @ 24 fps =
145 frames (8n+1, valid LTXV length). `GetImagesFromBatchIndexed` pulls frames
0/18/36/54/72/90/108/126 = exact 45-degree steps; `ImageConcatFromBatch` builds the sheet.

## Pass chips (user-adjustable nodes)

| Chip | Node · field | Effect |
|---|---|---|
| Character description | `10.text` | `{CHARACTER_DESCRIPTION}` splice into the orbit template |
| Input portrait | `19.image` | swap identity reference (must be staged in ComfyUI input dir) |
| Orbit length | `17.value` (seconds) | frames auto-derive (`18` = s*fps+1) |
| FPS | `12.value` (24) | ⚠ keep seconds*fps a multiple of 8 or the length is not 8n+1 |
| First-frame lock | `28.strength` / `37.strength` | higher = sticks to portrait; lower = freer (driftier) |
| Base / refine detail | `32.sigmas` / `41.sigmas` | step schedules of the two passes |
| Shuffle | `30.noise_seed` | re-roll the orbit |
| Speed vs quality | `2.lora_1.strength` | distilled LoRA weight |
| Frame picks | `46.indexes` | which frames become the reference set |
| Sheet layout | `48.num_columns` | contact-sheet columns |

All patches are `(node_id, field, value)` (modes.py pattern); ComfyUI caches loaders and
upstream latents, so a chip re-run only re-executes downstream of the edit.

## Inputs / Outputs

- **In:** image (character portrait, staged by GUI/worker) · text (character description) · seed · seconds/fps.
- **Out:** in `MEDIA/generated/{job_id}/` — `orbit_*.mp4` (720x1280@24 h264),
  `frame_*.png` x8 (720x1280), `sheet_*.png` (4x2 grid, 2880x2560).

## VRAM / time (RTX 3090 Ti, 24 GB)

- Peak ≈ 20–23 GB with ComfyUI auto-offload (22B fp8 transformer + Gemma-12B fp4 +
  video/audio VAEs; `LTXVChunkFeedForward` chunks=4 bounds the feedforward).
- ~10–20 min cold (model load + 2 passes + tiled decode), ~7–12 min warm.
- Low-VRAM swap: node `1` → `UnetLoaderGGUF` + `ltx-2-3-22b-dev-Q4_K_M.gguf` (~12 GB weights).

## Failure modes

1. **Prompt-driven orbit** — no orbit camera LoRA is installed (only dolly-in), so rotation
   completeness is not guaranteed: under-rotation (~270°) or over-rotation happens. Check
   the contact sheet; re-roll seed or adjust seconds before feeding 3D.
2. **Identity drift** — the back/three-quarter views are hallucinated from frame-0
   conditioning; treat frames as reference-grade, not measurement-grade. Optional polish:
   run frames through `character-consistent-set` (PuLID FLUX) to re-lock the face.
3. **VRAM contention** — never run with FLUX-dev resident (nixflix index convention);
   worker must unload image models first, or use the GGUF swap.
4. **Frame-count constraint** — LTXV length must be 8n+1. Default 145 (6s*24fps). Setting
   fps=25 yields 151 and will fail or pad garbage; keep s*fps divisible by 8.
5. **Input staging** — `LoadImage` reads only ComfyUI's input dir; worker stages the parent
   asset and patches `19.image` before submit (fleet contract).
6. **Worker must strip `__*` keys** before POSTing to `/prompt` (already patched).
7. **Not geometry** — output is 2D frames; the 3D/video scene stage (Trellis2-GGUF) turns
   the 8-view set into an actual mesh.
