# style-transfer — NIxFlix workflow spec

> **Verified 2026-08-17** against live ComfyUI :8188: every model name resolves in
> `/models/*`, every node schema matches `/object_info`, union-CN type enum
> = auto/canny/tile/depth/blur/pose/gray/low quality. `style_models/` is empty —
> the Redux gap below is current.

- **Stage lane position:** `image` (idea → **image** → character sheet → lipsync → 3D/video). Consumes a stage-1 image; its output re-enters the lane as a restyled image with `parent_id` = target asset.
- **Normie name:** **Restyle** — "Keep the picture, change the art style."
- **UI affordance:** `🎨 Restyle` button on any image asset card; opens a panel with the target image, style preset chips, and the pass chips below.
- **DAG:** `WORKFLOWS/nixflix/dag/style-transfer.json` (ComfyUI API format; strip `__*` top-level keys before submit — ComfyUI `/prompt` 500s on them, verified).

## What it does

FLUX-dev (fp8) img2img with a Shakker union ControlNet (canny) structure lock.
The **target image** supplies composition (VAE-encoded latent + canny edge map);
the **style prompt** supplies the new look. Denoise 0.62 + controlnet released at
75% lets texture fully restyle while layout survives.

## Inputs

| input | kind | lands on |
|---|---|---|
| `target_image` | image asset (pool / comfyui_inputs drop) | node `6` — GUI stages file into ComfyUI `input/`, patches filename |
| `style_prompt` | text or preset chip | node `4` text |

## Pass chips (user-adjustable nodes)

| chip | node.field | range | default |
|---|---|---|---|
| style-prompt | `4.text` | free text / presets | watercolor fragment |
| style-strength | `14.denoise` | 0.35–0.85 | 0.62 |
| structure-lock | `13.strength` + `13.end_percent` | 0–1 | 0.7 / 0.75 |
| structure-mode | `11.type` | canny/depth/pose/tile/auto | canny |
| edge-detail | `12.low/high_threshold` | 0–1 | 0.4 / 0.8 |
| prompt-adherence | `9.guidance` | 2.0–5.0 | 3.5 |
| engine-quality | preset patch (node 1 + 14) | dev-fp8 / schnell-fast | dev-fp8 |
| seed | `14.seed` | int | random |

Clicking a chip re-runs only downstream of that node — ComfyUI caches the
VAEEncode/canny/conditioning intermediates, so chip tweaks cost ~25–35s, not a
cold run. Depth/pose modes swap node 12 for Zoe/DWPose preprocessors
(auto-download ~0.4GB on first use — needs internet once).

## Outputs

One restyled PNG (`SaveImage` → worker collects to `MEDIA/generated/{job_id}/`,
`result_json.files[0]`). GUI registers lineage `parent_id = target_image id`.

## VRAM / time (3090 Ti, 24GB)

- Weights: dev-fp8 12GB + union-CN 6.6GB + T5-fp8 4.9GB + clip_l 0.25GB + VAE 0.35GB.
  Encoders offload after conditioning → sampling peak ≈ **21GB**. Tight; do not run
  alongside a resident LTX 22B.
- **Cold run ~60–90s** (model load + fp8 cast), **warm ~30–45s** at 1024²/24 steps.
- Schnell-fast preset: ~5–8s warm, visibly weaker style at partial denoise.

## Failure modes

1. **OOM** — dev bf16 at `default` dtype is 23.8GB and *will* OOM with the
   controlnet resident; the `fp8_e4m3fn` cast on node 1 is load-bearing.
2. **LoadImage 400** — asset not staged into ComfyUI `input/`; GUI must copy first.
3. **Texture ghosting** on busy/organic targets — canny over-constrains; lower
   structure-lock to ~0.5 or switch structure-mode to depth.
4. **Undercooked style** on schnell-fast preset — keep denoise ≥ 0.6 there.
5. **Submit-time 500** — `__*` metadata keys not stripped (verified behavior).

## Honest gap — reference style *image*

The assignment's "reference style" is served here by text presets, **not by a
reference image**: no Redux style model (`style_models/` is empty) and no IPAdapter
nodes in this install. True image-referenced style needs ONE of:
- `flux1-redux-dev.safetensors` (~1.3GB, HF `black-forest-labs/FLUX.1-Redux-dev`) →
  `style_models/` + `sigclip_vision_patch14_384.safetensors` (~850MB) →
  `clip_vision/`; `StyleModelLoader`/`CLIPVisionLoader`/`StyleModelApply` nodes are
  **already installed** — graph gains a 3-node style leg on node 9.
- or symlink the IPAdapter pack from `/home/tom/Projects/ComfyUI` (like Trellis2).
The LTX IC-LoRA `style.json` does reference-image restyle but on the 22B video
model — wrong cost profile for an image-stage chip iteration loop.
