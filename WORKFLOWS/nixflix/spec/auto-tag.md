# auto-tag — NIxFlix workflow spec

- **ID:** `auto-tag` · **Stage lane position:** `util` (ingest + post-generation metadata spine — runs on every image/video asset that lands in MEDIA/pool, plus on every stage output, so search and stage pickers have something to filter on)
- **kind:** `util.auto_tag` · **DAG:** `WORKFLOWS/nixflix/dag/auto-tag.json` (NOT a ComfyUI prompt graph — `nodes:[]` is empty on purpose; the `pass` key is the executable body, consumed by the worker's util router, never POSTed to `:8188/prompt`)
- **models verified live 2026-08-18** against `:11434/api/tags`: `qwen2.5vl:3b` and `qwen3-vl:2b` installed; `qwen2.5vl:7b` is NOT present (it is the default named by sibling spec quality-score — pull it or accept the 3b)

## Normie-facing

**Tag it** — one-line: *Every render and every upload gets searchable labels — what it shows, the mood, the style — so "find that rainy yellow-raincoat shot" actually works.*

## UI affordance

A **tag row** on every asset card, filled silently the moment a render lands or an upload hits `MEDIA/import/` — no button required in the default flow. Three manual wire-ups:

1. **Re-tag**: right-click any asset → "Tag it" for a fresh pass (e.g. after switching vocabulary mode, or when the first pass ran metadata-only because ollama was down).
2. **Sweep**: a "tag everything untagged" button on the pool view — `input` = `pool_untagged`, walks the backlog oldest-first.
3. **Batch**: select N assets → tag row shows the union with per-asset counts; useful before building a variations grid or a character-consistent set.

Tags and caption persist on the asset in the pool index, so pool search, clustering, and downstream stage pickers (character reference chooser, lipsync face picker) filter without re-tagging.

## Pass chips (user-adjustable)

| Chip | Key | Default | What tweaking does |
|------|-----|---------|--------------------|
| `input` | `pass.input` | `__INPUT_IMAGE__` (the job's own output) | one path, a list, or `pool_untagged` sweep mode |
| `vision model` | `pass.steps[1].model` | `qwen2.5vl:3b` | which ollama vision tag describes the asset — `qwen3-vl:2b` is the ultralight, `qwen2.5vl:7b` the upgrade pull |
| `tag budget` | `pass.steps[2].max_tags` | 12 | cap on tags per asset; worker re-renders the describe prompt's budget when changed |
| `vocabulary` | `pass.steps[2].vocabulary` | `free` | `controlled` snaps tags to the lexicon buckets (subject/setting/mood/style/technical) — consistent search, less flavor |
| `writeback` | `pass.steps[3].writeback` | on | off = dry-run: `result_json.tags` only, pool untouched |

## Inputs / Outputs

- **Input:** `__INPUT_IMAGE__` — one image path or a list (worker-resolved: `MEDIA/generated/…` paths, `/generated/…` URLs, absolute paths; video contributes poster + 3 sampled frames, tags unioned). Optional `__PROMPT__` — the generation prompt, prepended to the describe step as context (tags describe the image, not the prompt).
- **Output:** no pixels. Per-asset JSON `{caption, tags, subjects, setting, mood, style}` → `result_json.tags` + rows in `asset_tags` in `MEDIA/pool/index.db` (created on first write — the pool index has zero tables as of 2026-08-18).

## Execution

`POST :7830/api/jobs/render {job_type:"comfyui", model_id:"auto-tag", payload: dag/auto-tag.json}` → worker sees `__stage:"util"` and routes to the tagging pass, not ComfyUI:

```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"auto-tag",
       "payload": '"$(cat WORKFLOWS/nixflix/dag/auto-tag.json)"',
       "input_assets":["MEDIA/generated/job-7f3a/nixflix_hq_00001_.png"],
       "prompt":"a cinematic portrait, volumetric light, 35mm"}'
```

Four steps, all local, no pixel models loaded:

1. **resolve** (worker-side): input refs → local paths; video → ffmpeg poster + 3 frames; a missing file skips that asset, the job continues.
2. **describe** (local ollama vision tag via the infer_design gateway — free-local default): rubric JSON `{caption, tags[], subjects[], setting, mood, style}`. ~1.5–4s/image on the 3090 Ti with the 3b tag.
3. **normalize** (worker-side): lowercase, dedupe, stopword-strip, optional snap to lexicon buckets, cap at `max_tags`.
4. **persist** (worker-side): `INSERT OR IGNORE` per `(asset_id, tag, source)` so re-tagging is idempotent; `result_json.tags` always emitted even when `writeback` is off.

## Models (required)

- `qwen2.5vl:3b` (installed, verified 2026-08-18) — default. `qwen3-vl:2b` (installed) — ultralight fallback. `qwen2.5vl:7b` — better vocabulary, NOT pulled today: `ollama pull qwen2.5vl:7b`.
- No ComfyUI checkpoint involvement at all — FLUX/LTX are never loaded by this pass, so it is safe to co-schedule with any render job (the ollama tag should still unload before an LTX-22B job starts; worker serializes via gpu_pool as usual).
- If ollama / the vision tag is unreachable: **metadata-only mode** — tags from file facts (dimensions, format, has-alpha) plus tokens from the generation prompt when present; `caption: null`, tags marked `~approx`. The pass never hard-fails on a missing vision model.

## VRAM / time (3090 Ti 24GB)

- Metadata-only: ~0 VRAM, <0.5s per asset.
- With describe step: ~3–4GB transient (3b vision tag), ~1.5–4s per image; a `pool_untagged` sweep of 50 assets ≈ 2–4 min. Video adds ffmpeg frame extraction (~1s/clip).

## Failure modes

1. **ollama down / vision tag missing** → silent degradation to metadata-only mode (tags marked `~approx`), not an error. Fix: `ollama pull qwen2.5vl:3b`.
2. **Util payload reaching ComfyUI** → 400 on the unknown top-level keys + empty nodes body. The worker MUST route on `__stage:"util"` BEFORE the strip-and-post path. Note the two submit paths: direct curl keeps `__stage` visible at the pool boundary; `dag_runner.run()` strips `__` keys itself before POSTing, so jobs arriving through dag_runner must be routed by `model_id` / presence of `payload.pass`.
3. **Vision model answers prose instead of JSON** → one retry with a "JSON only" reminder, then fallback: caption = first sentence, tags = extracted keywords, marked `~approx`.
4. **Video with no extractable frames** (ffmpeg fails) → tagged from container metadata only, `~approx`.
5. **Vocabulary drift** across sessions in free mode (same concept tagged `rainy` vs `rain`) → controlled mode snaps to the lexicon; pool search should match tag prefixes to absorb drift.
6. **Sweep re-runs** → idempotent by `INSERT OR IGNORE` on `(asset_id, tag, source)`; a re-tag with a different model adds rows under its own `source` rather than duplicating.
7. **Worker pre-2026-08-15** does not strip `__` keys and has no util router — this DAG predates that worker at your own risk.

## Honest gaps

- **3b is a small tagger.** Denser, more consistent vocabulary would come from a WD14/booru-style tagger (no WD14 custom node in this ComfyUI install) or the 7b pull; the 3b occasionally tags at category level ("portrait") where a booru tagger gives twenty specifics.
- **Video is frame-sampled** (poster + 3 frames) — action and camera moves between samples are invisible until a video-aware pass exists.
- **No identity linkage.** Tags say "woman in a yellow raincoat", never "the character from job-7f3a" — joining PuLID/character-sheet lineage to tags is future work and belongs in the character stage, not here.
- **Controlled lexicon ships inside the pass body** (five buckets), not as a canonical pool table — a shared lexicon table is the next schema pass, at which point `normalize` should read it instead.
- **Pool schema is newborn.** `index.db` has zero tables today; `persist` creates `asset_tags` on first write. If the real pool schema lands elsewhere, this pass must be repointed to it.
