# tts-kokoro — Script → Voice Track (Kokoro v1.0)

**Stage lane:** `idea → script → voice → lipsync-video → talking scene` · sibling of `sfx-bed` (the sound bed that sits under the voice)
**Normie name:** **Give it a voice** — one-line: *"Type the line, pick a voice, get a finished voice track ready to lipsync."*

## What it does

Turns script text into a finished voice track in two honest legs:

- **Leg A — synthesis (EXTERNAL to ComfyUI).** Kokoro v1.0 (82M params) phonemizes
  the script and synthesizes a **24kHz mono wav** using one of the shipped voice
  packs. This leg runs as a plain Python/ONNX pipeline step — probed live
  `:8188 /object_info` 2026-08-18 (1197 node classes): audio *plumbing* classes
  exist but **no Kokoro/TTS generator node is installed**, so there is no ComfyUI
  graph that can honestly do the synthesis. The wav it writes is staged into
  ComfyUI's input dir.
- **Leg B — finish/package (THIS DAG).** `LoadAudio` (staged take) →
  `TrimAudioDuration` (cut head/tail to the line) → `AudioAdjustVolume` (dB gain)
  → `SaveAudio` (**lossless wav master** — the exact feed `lipsync-video` node
  5400 `VHS_LoadAudioUpload` consumes) + `SaveAudioMP3` (320k delivery/preview).

The DAG is deliberately small and fully valid: every class was signature-probed on
live `:8188` 2026-08-18.

## Inputs

| Input | Channel | Notes |
|---|---|---|
| `prompt` / `__PROMPT__` | leg A | the script text. Not consumed by any node in this graph — leg A reads it |
| `voice` | leg A | voice id from `voices/*.pt` (e.g. `af_alloy`, `am_puck`, `bm_george`; see `VOICES.md` in the model dir). Default `af_alloy` |
| `input_image` / `__INPUT_IMAGE__` | leg B, node 1 | the staged raw wav. Token name is image-flavored but `dag_runner._patch_value` substitutes it in **any** string field, and `_resolve_input_image` stages **any** file type into the input dir |
| trim `start_index` / `duration` | leg B, node 3 | seconds; negative start counts from the end. Default `0 → 600s` is a pass-through |
| gain `volume` | leg B, node 2 | int dB, `0` = unity. Kokoro ONNX output lands with headroom; `+3` to `+6` is the usual pre-lipsync lift |

## Outputs

- `nixflix/tts/voice_wav_*` — lossless wav master, collected into
  `MEDIA/generated/{job_id}/`, registered in MEDIA/pool. **This** is what gets
  handed to `lipsync-video` as its staged `STAGE_PARENT_AUDIO_HERE`.
- `nixflix/tts/voice_*.mp3` — 320k mp3 for preview/playback surfaces.

## Tokens

`__PROMPT__` (script, leg A) · `__INPUT_IMAGE__` (staged wav filename, node 1).
`__SEED__` / `__NEGATIVE__` / `__DENOISE__` are not meaningful here and unused.

## Execution

Leg B through the pool, same as every NIxFlix DAG:

```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"tts-kokoro","payload":<dag/tts-kokoro.json>}'
```

→ comfyui_worker strips `__*` keys → ComfyUI `/prompt` → `/history` → file collect
into `MEDIA/generated/{job_id}/`.

Via the runner (stages the wav, patches tokens):

```python
from BACKEND.logic.nixflix import dag_runner
dag_runner.run("tts-kokoro", {"input_image": "MEDIA/generated/legA/raw_take.wav"})
```

## Model requirements (leg A)

All on disk at `/data/Projects/MediaLab/audio/tts/kokoro/`:

- `kokoro-v1.0.onnx` (325MB, the runtime-friendly path) and `kokoro-v1_0.pth` (327MB torch)
- `voices-v1.0.bin` + `voices/*.pt` voice packs (af_*/am_*/bf_*/bm_*/jf_*/…)
- `config.json`, `VOICES.md` (voice catalog), `README.md`

Kokoro is ~300MB and CPU-class — **the only NIxFlix stage that never touches the
3090s**, so it cannot VRAM-collide with FLUX-dev or the LTX 22B resident.

## Honest gaps

- **Synthesis leg is not yet wired into the pool.** `POST :7830/api/jobs/render`
  runs leg B only. Leg A needs a small runner (onnxruntime + the `kokoro`/`misaki`
  G2P stack, or torch + the `.pth`) that writes the raw wav into the staging dir;
  until that exists, leg A is a manual/MediaLab step.
- **Phonemization dependency unverified.** Kokoro's G2P (misaki / espeak-ng) has
  not been probed in the runner env — if espeak-ng is missing, leg A fails at
  phonemize time, not model time.
- **No silence auto-trim.** `TrimAudioDuration` cuts by seconds only; there is no
  VAD gate in the graph. Long Kokoro generations carry their tail silence into the
  wav unless the trim chip is set.
- **Voice id is a leg-A parameter**, not a pass chip — the finish graph never sees it.

## Failure modes

- **Unstaged wav** → node 1 `LoadAudio` 400s at `/prompt` (reads only the input
  dir). Stage first or go through `dag_runner.run`.
- **Empty `__INPUT_IMAGE__`** (no input staged) → same 400; the runner errors
  earlier with `could not stage input image` if the ref doesn't resolve.
- **Trim past EOF** → `duration` beyond the take length just returns the take
  (min-clamped upstream); negative `start_index` counts from the end.
- **Gain clipping** → Kokoro +6dB on an already-hot take can clip; the chip
  default is `0` for a reason.
- **Feeding the mp3 to lipsync** — don't. `lipsync-video` wants the lossless wav
  (node 4); the mp3 is for humans.
