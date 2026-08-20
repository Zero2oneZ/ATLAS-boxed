# sfx-bed — Text-to-Audio Sound Bed Generator

**Stage lane:** audio bed → **under** dialogue/voiceover (`tts-kokoro`) → mux into lipsync / talking-avatar video
**Normie name:** **Add atmosphere** — one-line: *"Type the room — 'rain on a tin roof, distant thunder' — and get a bed that sits under the voices."*

## UI affordance
A **"🎚 Add sound bed"** button on any audio/video lane asset. Output lands as a sibling
audio asset in the lane (`parent_id` = the scene or voiceover asset it was prompted from)
with a duck slider live on the card — the duck is node 3, so moving it re-runs only the
last two nodes (generation is cached upstream by input hash).

## Submit contract
Worker strips top-level `__*` keys itself (`comfyui_worker.py`) — GUI posts the DAG file
**verbatim** as `payload` to `:7830/api/jobs/render`. The patcher replaces `__PROMPT__`
(node 1 `prompt`) and `__SEED__` (node 1 `seed`, random int) before POSTing to `/prompt`.
Per-node `_meta` keys are safe and stay.

## Pass chips (user-adjustable nodes)
| Chip | Node.field | Default | Effect |
|---|---|---|---|
| Generator | `1.prompt` / `1.duration` / `1.seed` / `1.steps` | `__PROMPT__` · 60s · patched · 8 | the bed itself; steps 4 = draft, 8 = full |
| Length | `2.start_index` / `2.duration` | 0.0 / 30.0 | cut to scene length; negative start counts from the end |
| Duck | `3.volume` | −8 dB | bed under dialogue; 0 dB for standalone SFX |
| WAV master | `4.filename_prefix` | `nixflix/sfx-bed/bed` | lossless deliverable |
| MP3 preview | `5.quality` | 320k | lane-player audition copy |

## I/O
- **In:** text prompt (the room/scene description); optional seed lock; target length.
- **Out:** one WAV (`nixflix/sfx-bed/bed_*`) + one MP3 (`bed_preview_*`) via SaveAudio /
  SaveAudioMP3, collected by comfyui_worker into `MEDIA/generated/{job_id}/`, returned in
  `result_json.files` (WAV is the deliverable, MP3 is the audition copy), registered in
  MEDIA/pool. Downstream: muxed under `tts-kokoro` voiceover in the lipsync/talking-avatar stage.

## Execution
```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"sfx-bed","payload":<dag/sfx-bed.json>}'
```
→ comfyui_worker strips `__*` keys, patches `__PROMPT__`/`__SEED__` → ComfyUI `/prompt`
→ `/history` → file collect. All 5 node classes verified present in live `:8188 /object_info`
(2026-08-18); wiring is linear AUDIO chain, no VRAM-resident models.

## Model requirements — the honest part
Node 1 is **`StabilityTextToAudio`, a Stability AI CLOUD API node** (`model: stable-audio-2.5`,
the only option the live node offers). It does not load a local checkpoint — it calls
Stability's API. Therefore:
- **`STABILITY_API_KEY` must be set in the ComfyUI host environment** (ComfyUI API nodes read
  keys server-side; via `src/key-client.js getKey()` → env on the ComfyUI process). No key →
  the node errors at execution time with an auth failure, not a graph-validation failure.
- **It spends API credits** per generation — this breaks the $0/free-local default
  (`feedback-zero-budget-free-local-default`) and should be flagged in the GUI with a cost pill
  until the local variant below exists.

**Free-local variant (not yet loadable):** the live node set also has the full Stable Audio
Open graph surface — `UNETLoader` + `ConditioningStableAudio` + `EmptyLatentAudio` +
`KSampler` + `VAEDecodeAudio`. Verified 2026-08-18: `diffusion_models/` contains only
flux-dev/flux-schnell/LTX-2.3 — **`stable_audio_open_1.safetensors` (and its audio VAE) must
be downloaded** (Stability AI / HuggingFace, free with license acceptance) before a local
swap is possible. Same `__pass_chips` shape applies; only node 1 changes.

**AceStep path:** `EmptyAceStepLatentAudio`/`TextEncodeAceStepAudio` exist but `checkpoints/`
is empty — no AceStep model on disk. Not viable today.

## VRAM / time (3090 Ti 24GB)
- Cloud path: **zero local VRAM** — generation happens server-side; wall time is API
  latency (~10–40s for 30–60s of audio). Safe to co-schedule with FLUX-dev or LTX jobs.
- Local variant (when downloaded): Stable Audio Open ~3–6GB VRAM, seconds per minute of
  audio at 47s latent default — trivially co-schedulable, but still serialize via gpu_pool
  if an LTX-22B job is resident.

## Failure modes
- **Missing `STABILITY_API_KEY`** → execution-time auth error on node 1; GUI should preflight
  (`GET /object_info` cannot detect this — probe by checking the key env server-side).
- **Duration > 190s** → API cap; loop longer beds by feeding the output back through
  `AudioConcat` (present on the box) or request two seeds and crossfade in the mix stage.
- **Trim longer than generated audio** → `TrimAudioDuration` returns what exists (silent
  shortfall); keep `2.duration` ≤ `1.duration` — the lane UI enforces this pairing.
- **Music-style prompts** ("epic orchestral score") work but drift toward loops with
  audible seams; beds and atmospheres are the strong case, scored music is not.
- **Prompt left as `__PROMPT__`** → the worker patcher must replace it; a literal
  `__PROMPT__` string reaching the API yields a nonsense bed. Worker pre-2026-08-15 did
  not strip `__` metadata keys → would 400; patched in comfyui_worker.py.
