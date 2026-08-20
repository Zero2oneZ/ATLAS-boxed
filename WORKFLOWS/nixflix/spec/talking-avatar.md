# talking-avatar — NIxFlix stage spec

- **ID:** `talking-avatar` · **Stage lane:** 4 of 5 — **lipsync** (idea → image → character sheet → **lipsync** → 3D/video scene)
- **DAG:** `WORKFLOWS/nixflix/dag/talking-avatar.json` (ComfyUI API format, v1.0.2 — 50 nodes / 73 links / 0 dead / 0 orphans, re-validated 2026-08-17)
- **Normie name:** **Talking Avatar** — *"Upload a portrait and a voice recording; the person in the picture says your words on video."*

## UI affordance
Stage-lane card **"Make it talk"**, one primary button `Generate talking video`. Takes the previous
stage's output by lineage (`parent_id` = character-sheet/portrait asset) or a fresh upload; output
lands in the lane as a video thumbnail with pass chips beneath. cursor_lens verbs: portrait → "swap
face", audio → "retake voice", any chip → "re-run downstream" (ComfyUI caches upstream latents, so
a chip tweak re-runs only from that node).

## Submit contract
Worker strips top-level `__*` keys itself (`comfyui_worker.py:98`) — GUI posts this file **verbatim**
as `payload` to `:7830/api/jobs/render`. Assets must be uploaded first: `POST :8188/upload/image`
(portrait) + `:8188/upload/audio` (speech) into ComfyUI `input/`, then patch `149.inputs.image` and
`5400.inputs.audio`. Placeholders: `nixflix_avatar_portrait.png` / `nixflix_avatar_audio.wav`.

## Pass chips (user-adjustable nodes)
| Chip | Node.field | Default | Effect |
|---|---|---|---|
| prompt | `5536.text` (+`5537` neg) | static-camera talking head | scene/wardrobe/mood direction |
| duration | `196.Xi` (=`Xf`) | 7 s | clip length; also cuts audio |
| fps | `5445.value` | 25 | frames/sec (frames = dur*fps+1) |
| seed | `521:5542.noise_seed` | fixed | variation; randomize per run |
| identity lock | `521:470.strength` + `521:495.strength` | 0.8 | higher = more likeness, less motion |
| motion | `211.lora_1.strength` | 0.6 distilled | dynamics vs stability |
| camera | `211.lora_2.on` | OFF (dolly-in) | enable for slow push-in |
| resolution | `5383`/`5382` | 720x1280 | portrait 9:16; 512x896 saves VRAM |

## Inputs / Outputs
- **In:** portrait image (png/jpg, face visible, portrait orientation preferred) · speech audio (wav/mp3, clean dialogue) · optional prompt text.
- **Out:** `MEDIA/generated/{job_id}/NIxFlix/talking_avatar*.mp4` — h264/yuv420p, 720x1280 @ 25fps, original audio muxed back in. `result_json.files[0]` is the deliverable; the 3D/video-scene stage consumes it by lineage.

## Models (all verified loadable on :8188)
LTX-2.3 22B AV transformer via UnetLoaderGGUF · Gemma-3-12B fp4 + ltx-2.3 projection (DualCLIPLoader
type `ltxv`) · video VAE `LTX23_video_vae_bf16` + audio VAE `LTX23_audio_vae_bf16` (VAELoaderKJ) ·
preview VAE `taeltx2_3` · spatial upscaler `ltx-2.3-spatial-upscaler-x2-1.0` · distilled dynamic LoRA
(0.6) · dolly-in camera LoRA (present, off). Mechanism is native: audio → audio-VAE latent →
`LTXVConcatAVLatent` jointly denoised with the portrait-conditioned video latent by the AV transformer.
**Yes — the LTX audio VAE carries audio-driven talking heads.** No Wav2Lip/SadTalker needed.

## VRAM / time (3090 Ti, 24 GB) — CORRECTED 2026-08-16
`ltx-2-3-22b-dev-Q4_K_M.gguf` is a **mislabeled symlink**: the real blob is **BF16 ~42 GB**, and the
"fp8_scaled" safetensors is likewise bf16 ~42 GB. The graph loads fine (GGUF loader reads true dtypes
from the header), but ComfyUI partial-offloads the transformer to system RAM (107 GB free on z21 —
viable, slow). **Expect tens of minutes for the default 7 s two-pass render, not 4–8 min.** To unlock
the intended profile (~14–17 GB peak, ~4–8 min): download the real Q4_K_M (~13 GB, `unsloth/LTX-2.3-GGUF`)
or true fp8 (~23 GB, `Kijai/LTX2.3_comfy`) into `diffusion_models/` and repoint node `366`. Not yet
run end-to-end through :7830 — FLUX txt2img (job-35d529bcca) is the only proven worker run.

## Failure modes
1. **Assets not uploaded first** → LoadImage/LoadAudio error; GUI must upload + patch.
2. **Landscape portrait** → center-crop to 9:16 cuts the face; ask for portrait shots.
3. **Audio longer than duration chip** → truncated; shorter audio leaves a silent tail.
4. **Non-speech audio** (music/noise) → still animates a mouth; results get weird.
5. **Identity drift at long durations** → raise identity-lock toward 0.9, lower motion LoRA.
6. **bf16-in-disguise transformer** → first render looks hung (CPU/RAM offload, not a crash); watch the ComfyUI console for block-swap progress before canceling.
7. **OOM with other models resident** → drop resolution to 512x896 or shorten duration; never co-schedule with FLUX-dev resident.
8. **Generative, not pixel-locked** → mouth follows speech well, but teeth/tongue detail can smear on long clips. Inherent to the mechanism, not a bug.
