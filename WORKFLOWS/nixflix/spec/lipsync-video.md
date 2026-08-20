# lipsync-video — NIxFlix workflow spec

- **Stage lane position:** `video` — fifth stop on the normie lane: `idea → image → character sheet → lipsync map → **lipsync-video** → 3D/video scene`. Consumes a character portrait (character-sheet child) plus a dialogue audio track; emits the first true *scene* — a talking-character mp4 with the voice muxed on.
- **Normie-facing name:** **Make It Talk** — *"Drop in a voice recording and your character says it — on camera, in a real video clip."*
- **UI affordance:** a 🎙 **Talk** button on any character asset card (opens an audio drop + prompt line); the output lands as a video child asset with `parent_id` = the source portrait, audio attached as lineage sidecar. The 👄 Mouth Sheet (`lipsync-map`) is the optional prepass for rigs, not required here.
- **Lineage:** portrait is the visual parent, audio track is the performance parent — both ids recorded on the child so re-running with a new take (same face, new audio) is one click: swap node `5400`, re-run.

## Mechanism (why the lips move)

This is the verified LTX2.3-Studio `lipsync.json`, cut to production shape the same way as its landed siblings (`img2video-ltx`, `txt2video-ltx`): dead vendor branches stripped (second image, reference video, IC-LoRA chain, preview-VAE override, Any-Switch passthroughs), node ids kept verbatim so `modes.py` patch maps apply unchanged. The character still is resized/preprocessed and painted into the latent video (`521:470`/`521:495`, strength 0.8); the dialogue is encoded by the LTX23 **audio VAE** (`521:510`) and concatenated with the video latent (`521:474`/`521:476`) — the 22B transformer then generates face motion **conditioned on the speech itself**. No phoneme aligner, no viseme lookup: sync is end-to-end. Two sampling passes (half-canvas 8-step → latent ×2 upscale → full-canvas 4-step refine), tiled VAE decode, and `VHS_VideoCombine` muxes the **original** audio track back onto the picture.

## Pass chips (user-adjustable nodes)

| Chip | Node / field | Default | Notes |
|------|--------------|---------|-------|
| Character frame | `149` LoadImage.image | staged parent | front-facing portrait holds identity best |
| Dialogue audio | `5400` VHS_LoadAudioUpload.audio | staged parent | mp3/wav; truncated to clip-length chip |
| Scene prompt | `5536` CLIPTextEncode.text | baked | describe delivery: "angry whisper", "to camera" |
| Negative prompt | `5537` CLIPTextEncode.text | baked | keep the subtitle/watermark guards |
| Clip length (s) | `196` mxSlider.Xi | 7 | frames = s×fps+1; also sets audio duration |
| FPS | `5445` INTConstant.value | 25 | |
| Canvas | `5383`/`5382` INTConstant.value | 720×1280 portrait | landscape swap = same VRAM |
| Seed | `521:5542` RandomNoise.noise_seed | fixed | same seed feeds both passes |
| Frame adherence | `521:470`/`521:495` .strength | 0.8 | lower = more motion freedom, higher = stricter to the still |
| Distilled LoRA | `211` lora_1.strength | 0.6 | speed LoRA; raise toward 1 for sharper motion |
| Camera dolly-in | `211` lora_5.on | on | turn OFF for static tripod dialogue |
| Sigma schedules | `521:465` / `521:475` | 8-step / 4-step | quality floor: don't go below these |

## Inputs

- **image** (required): one character portrait — character-sheet output or any upload, staged into ComfyUI `input/` by the worker (placeholder `STAGE_PARENT_ASSET_HERE.png`).
- **audio** (required): dialogue track, mp3/wav (placeholder `STAGE_PARENT_AUDIO_HERE.mp3`); `VHS_LoadAudioUpload` decodes via ffmpeg.
- **text** (optional): scene prompt + negative override; seed/length/fps/canvas overrides.

## Outputs

- `NIxFlix/lipsync_*.mp4` — h264/yuv420p, 720×1280 @ 25 fps default, 7 s, **original dialogue muxed on**; collected into `MEDIA/generated/{job_id}/` and registered as a video child asset.

## Estimated cost (3090 Ti, 24 GB)

- **VRAM peak:** ~16–20 GB with the GGUF loader + `LTXVChunkFeedForward` offload — but see failure mode 1: the "Q4_K_M" file is really a ~42 GB bf16 blob, so weights spill to system RAM and the first pass is offload-bound.
- **Time:** warm ≈ **6–12 min** for the 7 s default (audio encode + 8-step half-res + ×2 upscale + 4-step refine + tiled decode); cold add ~2–4 min model load. Never co-schedule with FLUX-dev resident.

## Failure modes

1. **Mislabeled checkpoint** (index convention `gguf_mislabel`, found 2026-08-16): `ltx-2-3-22b-dev-Q4_K_M.gguf` is really bf16 ~42 GB — every LTX dag offloads to system RAM until a true Q4_K_M (~13 GB) or fp8 (~23 GB) quant is downloaded. Expect slow first pass; named fix, not a graph bug.
2. **Audio longer than the clip** → `5400.duration` truncates the take to the clip-length chip. Bump `196` (or trim the take) — frames track automatically via `seconds×fps+1`.
3. **Identity is carried by the still, not PuLID** — this graph has no face-lock stack; off-angle or heavily stylized portraits drift once the head moves. Use the front-facing character-sheet output; for hard identity holds, run the portrait through `character-consistent-set` first.
4. **Dolly-in LoRA fights tight dialogue framing** (slow push crops the chin on long clips) → toggle chip `211.lora_5` off for tripod-static delivery.
5. **Non-speech audio** (music/SFX) → the model still mouth-moves to energy; for music-driven scenes use the sibling `a2v`/`talking-avatar` route instead.
6. **Missing staged inputs** → LoadImage/LoadAudio validate against ComfyUI `input/` at submit; GUI must copy both parents there first, else `/prompt` 400s.
7. **Long monologues drift** (lip sync softens past ~10 s per generation) → chain segments: each 7–10 s take is its own child with `parent_id` = previous take's final frame, stitched downstream.
8. **OOM with other models resident** → unload FLUX, keep chunks=4 on `700`, drop canvas to 512×912; per-frame cost is flat after that.
