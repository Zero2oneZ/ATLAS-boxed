# video-walkthrough — NIxFlix stage spec

- **ID:** `video-walkthrough` · **Stage lane position:** 4c of 5 — **move through the space** (idea → image → character sheet → animate / **walkthrough** → 3D/video scene). The archviz leg: turns one archviz still into a camera-path clip. Pairs with the archviz gateway (`archviz.html`, address→themed-slug pipeline); primary input is any archviz/archviz-viz output via `parent_id`.
- **DAG:** `WORKFLOWS/nixflix/dag/video-walkthrough.json` (ComfyUI API format, 36 nodes, v1.0.1 — cleaned cut of vendor-verified `i2v.json`, mislabel-corrected)
- **Normie name:** **Walk Through the Room** — *"Pick a room render; the camera glides into it like a real-estate video — with room tone."*

## UI affordance
Appears as the `🚶 Walkthrough` button on archviz stills (hub3d/archviz outputs,
any interior/exterior render in the lane) and as stage card **"Camera walkthrough"**.
Lineage is mandatory: parent asset id is the input — GUI stages the parent file
into ComfyUI's input dir, patches `149.image`, submits. The job emits BOTH an mp4
and a **last-frame PNG**; the GUI surfaces that PNG with a `↳ keep walking` chip —
clicking it re-submits this same workflow with the last frame as the new input and
a different camera keyword, extending the path segment-by-segment (parent_id chains
the segments). cursor_lens verbs on a still: "walk through" → this workflow; on the
video output: "keep walking" → chained re-run, "sync speech" → `lipsync-map`.

## Submit contract
Strip top-level `__*` keys before `POST :7830/api/jobs/render` (ComfyUI `/prompt`
500s on them; worker also strips per index conventions). **The still must be copied
into ComfyUI's input dir first** (`/home/tom/models/LTX2.3-Studio/comfyui/input/`;
staging zone `MEDIA/comfyui_inputs/`) — LoadImage reads only that dir; `149.image`
takes the bare staged filename. **EXR/HDR must be flattened to PNG/JPG first** —
LoadImage cannot read EXR. Outputs via `result_json.files` in `MEDIA/generated/{job_id}/`.

## Pass chips (user-adjustable nodes)
| Chip | Node.field | Default | Effect |
|---|---|---|---|
| image | `149.image` | — (parent archviz still) | the room render — staged filename, not a path |
| prompt | `5536.text` (+`5537` neg) | dolly-in walkthrough | **camera + motion** description — MUST keep the camera keyword matching the active camera LoRA ("dollies in"); light/air motion is free, geometry is anchored |
| camera | `211.lora_2.on/strength` | ON dolly-in @1.0 | the camera move; only dolly-in is on disk (see caveats) |
| anchor | `209:213.strength` **and** `209:154.strength` | 0.8 / 0.8 | geometry lock — set BOTH; 1.0 freezes the camera, ≤0.5 melts walls |
| duration | `196.Xi` **and** `196.Xf` | 6 s | frames = dur×fps+1; keep ≤ 8 s per segment, chain for longer |
| fps | `5445.value` | 25 | 24 for film feel |
| seed | `209:5541.noise_seed` | fixed | randomize per segment or chained segments stutter-match |
| motion | `211.lora_1.strength` | 0.6 distilled | dynamics vs stability |
| resolution | `5383`/`5382` | 1280×720 landscape | archviz standard; portrait 720×1280 same VRAM |
| input-clean | `209:212.img_compression` | 33 | higher hides noise/fireflies in the source render |

## Inputs / Outputs
- **In:** one image (archviz still, flattened PNG/JPG) + camera-path prompt (negative optional).
- **Out:** `NIxFlix/walkthrough*.mp4` — h264/yuv420p, 1280×720 @ 25 fps, **model-generated
  room-tone muxed in**; plus `NIxFlix/walkthrough_lastframe*.png` — the chaining
  primitive. Consumed downstream by chained `video-walkthrough` segments, `lipsync-map`
  (agent voiceover), `color-grade`.

## Models (all verified loadable on :8188, 2026-08-16; node classes re-probed 2026-08-17)
LTX-2.3 22B AV transformer via UnetLoaderGGUF · Gemma-3-12B fp4 + `ltx-2.3_text_projection_bf16`
(DualCLIPLoader type `ltxv`) · video VAE `LTX23_video_vae_bf16` + audio VAE
`LTX23_audio_vae_bf16` (VAELoaderKJ) · latent upscaler `ltx-2.3-spatial-upscaler-x2-1.0` ·
distilled dynamic LoRA rank-105 @ 0.6 · camera-control **dolly-in** LoRA @ 1.0.
The still enters twice via `LTXVImgToVideoInplace` — frame-0 anchor at half-res,
re-anchor after the x2 latent upscale; that double anchor is what keeps walls straight.

## VRAM / time (3090 Ti, 24 GB) — read before scheduling
**MISLABEL (verified 2026-08-17, stat + symlink targets):** the file named
`ltx-2-3-22b-dev-Q4_K_M.gguf` is really a **BF16 blob, 42.0 GB**; the "fp8_scaled"
safetensors is also BF16 42.0 GB. Neither fits in 24 GB — ComfyUI partial-offloads
~18+ GB of weights to system RAM (host has 125 GB, absorbed) and streams per step.
**Estimate: ~15–35 min for the 6 s default** (8-step anchored pass @640×360 → x2
latent upscale → re-anchor → 4-step refine @1280×720). UNMEASURED — no LTX job has
executed through :7830 yet; first run calibrates. Fix: download a true Q4_K_M
(~13 GB, fully resident → ~4–8 min territory) or true fp8 (~23 GB). Never co-schedule
with FLUX-dev resident. For deadline work, the archviz gateway's 3D-rendered path
(homerender3d) is deterministic; this graph is the generative shortcut.

## Failure modes
1. **`__` keys not stripped** → ComfyUI 500.
2. **Still not staged / EXR fed to LoadImage** → job fails at node 149; GUI must copy-then-patch and flatten EXR→PNG.
3. **Prompt camera keyword ≠ active camera LoRA** → LoRA fights the text, camera barely moves or drifts; keyword and `211.lora_2` must agree.
4. **Anchor at 1.0** → a 6 s slideshow frame; **anchor ≤0.5** → walls warp, windows migrate by second 3 (archviz death).
5. **Duration patched on only one of Xi/Xf** → slider collapses silently; set both.
6. **OOM when FLUX-dev resident** (never co-schedule FLUX bf16+T5 with the 22B) → free the image model first; second lever is shorter duration, NOT smaller canvas (latent upsampler expects the x2 geometry).
7. **Sigmas/sampler freestyling breaks quality** — ManualSigmas are tuned to the distilled LoRA at cfg=1; fixed, not chips.
8. **Chained-segment drift** — each last-frame re-injection re-interprets the room; palette/geometry wander compounds after ~3-4 segments. Keep chains short; for long paths render keyframes in 3D and use the vendor `keyframe.json` two-still shape (LTXVAddGuideMulti) — a separate NIxFlix workflow id, not this graph.
9. **Only dolly-in is on disk** — dolly-out/left/right and jib-up/down LoRAs are NOT installed; prompting those moves without the LoRA gives weak, wobbly parallax. Downloads: `Lightricks/LTX-2-19b-LoRA-Camera-Control-*` on HF (same repo pattern as the cached dolly-in).
10. **Generated audio is room tone, not narration** — for voiceover chain `lipsync-map` / `talking-avatar`.
11. **Same seed + same still + same prompt = same clip** — randomize seed per segment.
12. **Not true 3D** — parallax is hallucinated by the video model; geometry behind the camera does not exist. True 3D walkthrough = Trellis2-GGUF mesh leg or homerender3d camera path.
13. **First/last-frame keyframing is NOT this graph** — that's vendor `keyframe.json` (two stills); build as sibling workflow if the archviz gateway emits paired views.
