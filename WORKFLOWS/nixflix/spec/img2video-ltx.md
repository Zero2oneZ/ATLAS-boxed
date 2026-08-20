# img2video-ltx — NIxFlix stage spec

- **ID:** `img2video-ltx` · **Stage lane position:** 4b of 5 — **animate the still** (idea → image → character sheet → **animate** / lipsync → 3D/video scene). The bridge that turns any image-stage output into motion; primary consumer of `character-sheet`, `expression-sheet`, `turnaround`, `txt2img-hq` via `parent_id`.
- **DAG:** `WORKFLOWS/nixflix/dag/img2video-ltx.json` (ComfyUI API format, 46 nodes, cleaned cut of vendor-verified `i2v.json`)
- **Normie name:** **Make It Move** — *"Pick any picture you've made; it comes alive for a few seconds — with sound."*

## UI affordance
Appears as the `🎬 Animate` button on every image asset in the lane (character
sheet, turnaround, any txt2img output) and as stage card **"Animate a still"**.
Lineage is mandatory: the parent asset id is the input — GUI stages the parent
file into ComfyUI's input dir, patches `149.image`, submits. cursor_lens verbs on
an image thumbnail: "make it move" → this workflow; on the video output:
"sync speech" → `lipsync-video`, "keep going" → `scene-extend`.

## Submit contract
Strip top-level `__*` keys before `POST :7830/api/jobs/render` (ComfyUI `/prompt`
500s on them; worker also strips per index conventions). **The still must be
copied into ComfyUI's input dir first** (`/home/tom/models/LTX2.3-Studio/comfyui/input/`)
— LoadImage reads only that dir; `149.image` takes the bare staged filename.
Output via `result_json.files[0]` in `MEDIA/generated/{job_id}/`.

## Pass chips (user-adjustable nodes)
| Chip | Node.field | Default | Effect |
|---|---|---|---|
| image | `149.image` | — (parent asset) | the still — staged filename, not a path |
| prompt | `5536.text` (+`5537` neg) | breathing/blinking | **motion** description — what moves, how the camera behaves; scene content comes from the image |
| anchor | `209:213.strength` **and** `209:154.strength` | 0.8 / 0.8 | fidelity to the still vs freedom to move — set BOTH; 1.0 freezes, ≤0.5 drifts off-character |
| duration | `196.Xi` **and** `196.Xf` | 6 s | frames = dur×fps+1; keep ≤ 10 s |
| fps | `5445.value` | 25 | 24 for film feel |
| seed | `209:5541.noise_seed` | fixed | randomize per run or clip is identical |
| motion | `211.lora_1.strength` | 0.6 distilled | dynamics vs stability |
| camera | `211.lora_2.on` | OFF (dolly-in) | prompt should agree ("pushing into…") |
| resolution | `5383`/`5382` | 1280×720 landscape | portrait swap 720×1280 (character sheets!) same VRAM |
| input-clean | `209:212.img_compression` | 33 | higher hides noise/artifacts in the source still |

## Inputs / Outputs
- **In:** one image (parent asset, any stage) + motion prompt (negative optional).
- **Out:** `NIxFlix/img2video*.mp4` — h264/yuv420p, 1280×720 @ 25 fps,
  **model-generated audio muxed in** (ambience/room-tone class). Consumed
  downstream by `lipsync-video`, `scene-extend`, `video-walkthrough`.

## Models (all verified loadable on :8188, 2026-08-16; node classes probed live)
LTX-2.3 22B AV transformer `ltx-2-3-22b-dev-Q4_K_M.gguf` (UnetLoaderGGUF) ·
Gemma-3-12B fp4 + `ltx-2.3_text_projection_bf16` (DualCLIPLoader type `ltxv`) ·
video VAE `LTX23_video_vae_bf16` + audio VAE `LTX23_audio_vae_bf16` (VAELoaderKJ) ·
latent upscaler `ltx-2.3-spatial-upscaler-x2-1.0` · distilled dynamic LoRA
rank-105 @ 0.6 · camera dolly-in LoRA (present, off). The image enters twice via
`LTXVImgToVideoInplace` — frame-0 anchor at half-res, re-anchor after the x2
latent upscale; that double anchor is what keeps the character on-model.

## VRAM / time (3090 Ti, 24 GB)
GGUF Q4_K_M ≈13 GB transformer; Gemma offloads after encode; chunked FF + tiled
decode bound peaks. **~15–18 GB peak, ~4–8 min** for the 6 s default (8-step
anchored pass @640×360 → x2 latent upscale → re-anchor → 4-step refine
@1280×720); ~linear in frame count. Final-quality swap: fp8 transformer via
plain UNETLoader in place of node 366 — ~20–23 GB peak, +30–60 % time.

## Failure modes
1. **`__` keys not stripped** → ComfyUI 500.
2. **Still not staged in input dir** → LoadImage fails the job; GUI must copy-then-patch.
3. **Aspect mismatch** — 5429 center-crops to canvas; a wide sheet into portrait canvas loses the wings. Match `5383`/`5382` to the parent aspect.
4. **Anchor at 1.0** → output barely moves (the negative prompt's "still frame" can't save it); **anchor ≤0.5** → character melts off-model by second 3.
5. **Duration patched on only one of Xi/Xf** → slider collapses silently; set both.
6. **OOM when FLUX-dev resident** (never co-schedule FLUX bf16+T5 with LTX 22B) → 960×544, shorter clip, or free the image model first.
7. **Sigmas/sampler freestyling breaks quality** — ManualSigmas are tuned to the distilled LoRA at cfg=1; fixed, not chips.
8. **Prompt describes the scene, not the motion** → model re-draws instead of animating; prompt the verbs ("blinks", "turns", "smiles").
9. **Generated audio is ambience, not dialogue** — for speech chain `lipsync-video` / `talking-avatar`.
10. **Same seed + same image + same prompt = same clip** — randomize seed per run.
11. **GGUF banding** on flat shading/gradients at Q4_K_M → fp8 swap for finals.
12. **First/last-frame keyframing is NOT this graph** — that's vendor `keyframe.json` (two images); separate NIxFlix workflow if needed.
