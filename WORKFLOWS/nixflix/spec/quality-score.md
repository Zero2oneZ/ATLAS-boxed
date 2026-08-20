# quality-score — NIxFlix workflow spec

- **ID:** `quality-score` · **Stage lane position:** `util` (post-generation gate — attaches to the output of every image/video stage, scores it, routes keep / retry / upscale)
- **DAG:** `WORKFLOWS/nixflix/dag/quality-score.json` (NOT a ComfyUI prompt graph — `nodes:[]` is empty on purpose; the `pass` key is the executable body, consumed by the worker's util router, never POSTed to `:8188/prompt`)

## Normie-facing

**Name:** "Rate this take" — one-line: *Looks at what just got rendered, gives it a score out of 100, and decides whether the chain moves on, retries, or sharpens it.*

## UI affordance

A **score badge** (0–100, colored) stamped on every asset card the moment a render lands, plus a one-line critique in the tooltip. Three wire-ups:

1. **Auto-gate** (default on): below threshold → the lane auto-retries with a bumped seed, badge shows `retrying…`; above → badge shows score, `⬆ 4x` unlocks.
2. **Batch rank**: on a variations grid, one click scores all N and floats the keeper to slot 1.
3. **Manual**: right-click any asset → "Rate this take" for an on-demand second opinion (e.g. after a pass-chip tweak).

Score, axes, and critique persist on the asset row in MEDIA/pool, so the character / lipsync / 3D stages can filter "keepers only" without re-scoring.

## Pass chips (user-adjustable)

| Chip | Key | Defaults | What tweaking does |
|------|-----|----------|--------------------|
| `input` | `input` | parent job's outputs | which assets get scored (list for batch rank; video = poster + 3 sampled frames) |
| `vision model` | `steps[1].model` | `qwen2.5vl:7b` | which ollama vision tag grades aesthetic/artifacts/adherence |
| `weights` | `steps[2].weights` | .20 / .25 / .25 / .30 | slide the composite toward technical (sharpness/artifacts) or taste (aesthetic/adherence) |
| `gate` | `steps[2].threshold` | 0.60 | the keep/retry cutoff — lower = fewer retries, higher = pickier lane |

## Inputs / Outputs

- **Input:** `__INPUT_IMAGE__` — one image path or a list (staged by the worker; video jobs contribute poster + 3 sampled frames). Optional `__PROMPT__` — the generation prompt, used for the adherence axis (neutral 0.5 when absent).
- **Output:** no pixels. Per-asset JSON `{score, verdict, axes, critique, route}` → `result_json.score` + a row on the asset in the MEDIA/pool index. `verdict ∈ {keep, retry}`; `route` carries the retry seed bump / `__DENOISE__` nudge instruction.

## Execution

`POST :7830/api/jobs/render {job_type:"comfyui", model_id:"quality-score", payload: dag/quality-score.json}` → worker sees `__stage:"util"` and routes to the **scoring pass**, not ComfyUI:

```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"quality-score",
       "payload": '"$(cat WORKFLOWS/nixflix/dag/quality-score.json)"',
       "input_assets":["MEDIA/generated/job-7f3a/nixflix_hq_00001_.png"],
       "prompt":"a cinematic portrait, volumetric light, 35mm"}'
```

The pass runs three steps, all local, no pixel models loaded:

1. **metrics** (worker-side, PIL + numpy — same env as comfyui_worker): Laplacian-variance sharpness, resolution MP, highlight/shadow clip %, colorfulness. Milliseconds per image.
2. **grade** (local ollama vision model via the infer_design gateway — free-local default): rubric-graded 0..1 for aesthetic, artifacts, prompt_adherence, plus a one-line critique. ~2–6s/image on the 3090 Ti, VRAM-light (7B vision tag, unloads after).
3. **composite**: weighted sum → `score`; threshold → `verdict`; retry verdict emits the requeue route (seed bump, optional denoise nudge for img2img lanes).

## Models (required)

- `qwen2.5vl:7b` (or any ollama vision tag — `llava:13b` class works) pulled in the local ollama. No ComfyUI checkpoint involvement at all — FLUX/LTX are never loaded by this pass, so it is safe to co-schedule with any render job.
- If ollama / the vision tag is unreachable: **classical-metrics-only mode** — sharpness/clip/colorfulness still score, `aesthetic` and `prompt_adherence` report `null`, weights renormalize, badge is marked `~approx`. The pass never hard-fails on a missing grade model.

## VRAM / time (3090 Ti 24GB)

- Metrics-only: ~0 VRAM, <0.5s per image.
- With grade step: ~6–8GB transient (7B vision tag), ~2–6s per image; batch of 4 ≈ 10–25s. Never co-schedules FLUX-dev + LTX-22B itself (it loads neither), but the ollama tag should unload before an LTX job starts — worker serializes via gpu_pool as usual.

## Failure modes

1. **ollama down / vision tag missing** → silent degradation to metrics-only mode (badge shows `~approx`), not an error. Urgent-fix: `ollama pull qwen2.5vl:7b`.
2. **Video input with no frames extracted** → worker extracts poster + 3 frames first; if ffmpeg fails, verdict = `retry` with critique "unscorable input".
3. **Adherence axis without a prompt** (asset arrived via upload, not generation) → axis reports 0.5 neutral and is excluded from the critique, so uploads aren't penalized.
4. **Worker older than 2026-08-15** does not strip `__` keys — a `util` payload must never reach ComfyUI `/prompt` (it would 400 on the unknown top-level keys and the empty nodes body). Route by `__stage` BEFORE the strip-and-post path.
5. **Threshold churn** (score lands within ±0.02 of the gate) → verdict is `keep` (fail-open for borderline) with critique flagged `borderline`; prevents retry loops burning GPU on a coin-flip asset.

## Honest gaps

- **No learned aesthetic head** (LAION-style) installed — "aesthetic" is the vision LLM's rubric grade, not a calibrated predictor. Scores are consistent within a session but not yet benchmarked against human ranks; treat the 0.60 gate as a starting default, tune per lane.
- **Video scoring is frame-sampled** (poster + 3 frames) — temporal artifacts (flicker, motion smear) are invisible to this pass until a video-aware grader is added.
- **No NSFW / brand-safety axis** — that is a separate moderation pass, deliberately not folded in here.
