# prompt-expand — NIxFlix workflow spec

- **ID:** `prompt-expand` · **Stage lane position:** `util` (slot 0 — the front door: `idea (raw one-liner) → **prompt-expand** → txt2img-fast / txt2img-hq → character sheet → lipsync → 3D/video scene`)
- **DAG:** `WORKFLOWS/nixflix/dag/prompt-expand.json` (ComfyUI-shape envelope with `nodes:[]` — this is an LLM pass, not a pixel graph; posts via `POST :7830/api/jobs/render {job_type:"comfyui", model_id:"prompt-expand", payload}` and the worker routes on `__stage:"util"`)

## Normie-facing

**Name:** "Flesh out my idea" — one-line: *You type five words, it writes the full photographer-grade prompt — lighting, lens, mood, the works — and fills in the settings for the next stage.*

## UI affordance

A **✨ Expand** button inside the idea box at the top of the lane, plus a subtle
*"looks thin — expand?"* hint when the idea is under ~6 words. The result lands as a
**text child asset** (`parent_id` = the chat/idea turn) whose fields pre-fill the
pass chips of `txt2img-fast` / `txt2img-hq` — the user edits the expansion, not the
raw DAG. Re-running with a different style steer mints a sibling, never overwrites.

## Pass chips (user-adjustable slots)

| Chip | Slot | Default | What tweaking does |
|------|------|---------|--------------------|
| `idea` | `__PROMPT__` token | (required) | the raw one-liner; everything keys off this |
| `style` | `__STYLE__` token | empty | steers the expansion (cinematic, product shot, watercolor…) |
| `target` | `__TARGET__` token | `txt2img-hq` | `txt2img-fast` → short prompt, steps 4 / cfg 1.0 hint; `txt2img-hq` → richer prose, steps 24 / cfg 3.5, negative live |
| `model` | expander model | `qwen3.5:27b` | `qwen3.5:0.8b` = ~1s fast tier, noticeably flatter prose; resolution chain `explicit → INFER_DESIGN_MODEL_PROMPT_EXPAND → INFER_DESIGN_MODEL → qwen3.5:0.8b` |
| `output` | output schema | fixed JSON | read-only in the normie UI; the schema the next stage consumes |

## Inputs / Outputs

- **In:** one line of free text (`__PROMPT__`); optional style steer and target stage.
- **Out:** strict JSON `{positive, negative, canvas:{width,height}, sampler_hint:{steps,cfg}, tags[], notes}` — **no pixels**. Persisted by the stage runner as the job's
  `result_json.expansion` + a text asset in MEDIA/pool; `result_json.files` is empty
  by design. The downstream txt2img job reads `positive`/`negative` into its
  CLIPTextEncode chips and `canvas`/`sampler_hint` into its canvas/sampler chips.

## Execution

```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"prompt-expand","payload":<dag/prompt-expand.json with __PROMPT__ patched>}'
```
→ worker strips `__*` keys → sees `nodes:[]` + `__stage:"util"` → hands
`__expansion_contract` to the **infer_design ollama gateway** (never raises;
`{ok:false}` on failure) → schema-validates the reply → stores the expansion as the
job result. ComfyUI `/prompt` is never touched.

## Models (verified live on :11434, 2026-08-18)

- `qwen3.5:27b` — quality tier, the default for anything user-facing
- `qwen3.5:0.8b` — fast tier (~1s), gateway default when nothing else resolves
- No GPU-image model involved; nothing loads into ComfyUI. `think:false` is set —
  reasoning models park the answer in `thinking` and leave `response` empty.

## VRAM / time (3090 Ti 24GB)

- `qwen3.5:0.8b`: negligible (~1–2GB), ~1–2s end-to-end, safe alongside any render.
- `qwen3.5:27b`: ~17–19GB resident — **never co-schedule with a FLUX-dev render**
  (dev alone peaks ~23GB). gpu_pool must serialize LLM-27b and FLUX jobs, or use the
  fast tier when a render is in flight. Same VRAM doctrine as the LTX rule.

## Failure modes

1. **Worker without util routing** → tries to submit `nodes:[]` to `/prompt`, instant
   400. Worker must branch on `__stage:"util"` before the ComfyUI path.
2. **Prose around the JSON** (mostly the 0.8b tier) → extract first `{...}` block,
   re-validate, one "JSON only" retry, then fail soft to passthrough
   `{positive: __PROMPT__, negative: ""}` — the lane keeps moving.
3. **Empty `response` from a reasoning model** → `think:false` is in the contract;
   if a swapped-in model still thinks, read `thinking` before declaring failure.
4. **Negative prompt ignored downstream** → schnell (`txt2img-fast`) runs cfg 1.0 and
   drops negatives; that is correct behavior, not a bug — the `target` chip sets expectations.
5. **VRAM contention** with an in-flight FLUX/LTX job → ollama OOM or render thrash;
   route to the 0.8b tier or queue behind the GPU job.
6. **Unsafe idea** → the system prompt returns `{"error":...}` instead of a prompt;
   the lane surfaces it as a checkpoint decision, not a crash.
7. **No lineage trap** — output is text; if the runner forgets the text asset +
   `parent_id`, downstream chips lose their prefill source and the chain looks broken
   while every job "succeeded".
