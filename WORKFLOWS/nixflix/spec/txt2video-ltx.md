# txt2video-ltx — NIxFlix stage spec

- **ID:** `txt2video-ltx` · **Stage lane position:** 5 of 5 — **video scene** (idea → image → character sheet → lipsync → **3D/video scene**). Also a **lane starter**: needs no parent, text only.
- **DAG:** `WORKFLOWS/nixflix/dag/txt2video-ltx.json` (ComfyUI API format, 39 nodes, cleaned cut of vendor-verified `t2v.json`)
- **Normie name:** **Scene from a Sentence** — *"Describe a place or moment; get a short cinematic clip that moves — with sound."*

## UI affordance
Stage-lane card **"Create scene"**, one primary button `🎬 Generate video`, prompt
box only (no upload slot; lineage optional via `parent_id`). Output lands in the
lane as a playable video thumbnail, pass chips under it. cursor_lens verbs: the
thumbnail ("extend scene" → `scene-extend`, "walk through it" → `video-walkthrough`),
prompt chip ("rewrite scene"), any chip ("re-run downstream" — upstream latents cached).

## Submit contract
Strip top-level `__*` keys before `POST :7830/api/jobs/render` (ComfyUI `/prompt`
500s on them, probed). Pure t2v: **no asset upload step** — GUI patches only the
parameter fields below. Output via `result_json.files[0]` in `MEDIA/generated/{job_id}/`.

## Pass chips (user-adjustable nodes)
| Chip | Node.field | Default | Effect |
|---|---|---|---|
| prompt | `5536.text` (+`5537` neg) | misty forest aerial | the scene — subject, motion, mood, camera language |
| duration | `196.Xi` **and** `196.Xf` | 6 s | frames = dur×fps+1; keep ≤ 10 s |
| fps | `5445.value` | 25 | 24 for film feel |
| seed | `5464:5539.noise_seed` | fixed | randomize per run or clip is identical |
| motion | `211.lora_1.strength` | 0.6 distilled | dynamics vs stability |
| camera | `211.lora_2.on` | OFF (dolly-in) | prompt should agree ("pushing into…") |
| resolution | `5383`/`5382` | 1280×720 landscape | portrait swap 720×1280 same VRAM; 960×544 saves VRAM |

## Inputs / Outputs
- **In:** text prompt only (negative optional). Nothing else.
- **Out:** `NIxFlix/txt2video*.mp4` — h264/yuv420p, 1280×720 @ 25 fps,
  **model-generated audio muxed in**. Consumed downstream by `scene-extend`,
  `video-walkthrough`, `lipsync-video` via lineage.

## Models (all verified loadable on :8188, 2026-08-16; node classes registered)
LTX-2.3 22B AV transformer `ltx-2-3-22b-dev-Q4_K_M.gguf` (UnetLoaderGGUF) ·
Gemma-3-12B fp4 + `ltx-2.3_text_projection_bf16` (DualCLIPLoader type `ltxv`) ·
video VAE `LTX23_video_vae_bf16` + audio VAE `LTX23_audio_vae_bf16` (VAELoaderKJ) ·
latent upscaler `ltx-2.3-spatial-upscaler-x2-1.0` · distilled dynamic LoRA
rank-105 @ 0.6 · camera dolly-in LoRA (present, off). Sound is native: the AV
transformer denoises an audio latent jointly with video (`LTXVConcatAVLatent`),
decoded by the LTX audio VAE — no TTS, no external mux.

## VRAM / time (3090 Ti, 24 GB) — READ THE MISLABEL NOTE
**Mislabel (stat-verified 2026-08-17):** both transformer blobs are really
**BF16 ~39 GiB** — the "Q4_K_M.gguf" symlinks to unsloth's BF16 file and the
"fp8_scaled" safetensors is BF16 too. So today: ComfyUI block-offloads ~25 GiB+
to system RAM (125 GB present, fits) and every denoise step streams it over PCIe.
**~22–23 GB VRAM pinned, +40 GB RAM, ~20–60 min** for the 6 s default (12 steps
total across both passes); ~linear in frame count. The 4–8 min figure only
appears once a **true Q4_K_M (~13 GB)** lands — `huggingface-cli download
unsloth/LTX-2.3-GGUF ltx-2.3-22b-dev-Q4_K_M.gguf` into `diffusion_models/`;
node 366 needs no edit, the filename matches. Until then, queue overnight-style,
never co-schedule FLUX, and prefer 960×544 / ≤ 6 s for iteration.

## Failure modes
1. **`__` keys not stripped** → ComfyUI 500.
2. **Duration patched on only one of Xi/Xf** → slider collapses silently; set both.
3. **OOM when FLUX-dev resident** (never co-schedule FLUX bf16+T5 with LTX 22B) → 960×544, shorter clip, or free the image model first.
4. **Clips > 10 s** → temporal drift + time/VRAM blowup; chain `scene-extend` instead.
5. **Sigmas/sampler freestyling breaks quality** — ManualSigmas are tuned to the distilled LoRA at cfg=1; fixed, not chips.
6. **Generated audio is ambience, not dialogue** — wind/room-tone class sound; for speech use `talking-avatar` / `lipsync-video`.
7. **Camera LoRA + static prompt conflict** → smeared motion; enable dolly-in only with matching camera language.
8. **Same seed + same prompt = same clip** — randomize seed per run.
9. **"Q4_K_M"/"fp8" are both BF16 today** (mislabel, 39 GiB each) → no banding
   concern, but no quant speed either; swapping loaders is a no-op until a true
   quant is downloaded.
10. **IC-LoRA/style/keyframe control NOT in this graph** — separate vendor modes (`style.json`, `keyframe.json`), separate NIxFlix workflows.
