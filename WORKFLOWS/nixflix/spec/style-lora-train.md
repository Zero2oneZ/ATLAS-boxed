# style-lora-train — Style References → Reusable LoRA (dataset-prep leg)

**Stage lane:** `style refs → dataset prep (THIS) → external kohya train → .safetensors → LoraLoader in any image DAG` · sibling of `style-transfer` (one-shot restyle, no training, no reusable artifact)
**Normie name:** **Teach it your style** — one-line: *"Drop 10–30 images of a style, get back a reusable LoRA you can load into any image workflow forever."*

## What it does

Two honest legs, exactly one of which is a ComfyUI graph:

- **Leg A — dataset prep (THIS DAG).** Loads a folder of style reference images
  with same-named `.txt` captions from ComfyUI's `input/` dir, normalizes to
  ~2MP (lanczos), center-crops to the 1024×1024 FLUX training bucket, and saves
  **kohya-ready image/caption pairs** (`PREFIX_000NN.png` + `.txt`) to
  `output/<folder_name>/`. A preview `SaveImage` node exists so the worker has
  files to collect into `MEDIA/generated/{job_id}/` (without it the job falsely
  reports "No output files found" — the dataset saver emits no history files).
- **Leg B — training (EXTERNAL, not a ComfyUI graph).** kohya-ss / fluxgym
  against the prepped pairs. Contract below. The output is a
  `<trigger>.safetensors` LoRA that drops into `MODELS/loras/` and loads via
  `LoraLoader` in `txt2img-hq`, `img2img`, `character-sheet`, anything.

**Verified live on :8188 2026-08-18** — graph posted + executed green end-to-end
against a 3-image probe dataset; crops, kohya-ready pairs, and previews all
landed.

## Inputs

| Input | Channel | Notes |
|---|---|---|
| `dataset_folder` | node 1 `folder` | subfolder of ComfyUI `input/`, staged by the lane from MEDIA/import or a curated asset set. Must exist at POST time (validated like LoadImage filenames). kohya-style `N_repeat_name` subfolders inside are honored |
| captions | files | same-named `.txt` beside each image. **Must already start with the trigger word** — the graph passes them verbatim (see probe findings) |
| bucket | node 3 `width/height` | default 1024×1024 (FLUX LoRA bucket); 512×512 only for SD-scale bases |

## Probed findings (baked into the DAG, 2026-08-18)

1. `ImageScaleToTotalPixels` **requires** `resolution_steps` on this build —
   first POST 400'd without it.
2. `AddTextPrefix → SaveImageTextDataSetToFolder` double-nests captions
   (`TypeError: write() argument must be str, not list` — upstream quirk in
   `comfy_extras/nodes_dataset.py`). **In-graph trigger-word injection fails**;
   captions must carry the trigger when the folder is staged.
3. The dataset saver (node 4) writes to `output/<folder_name>/` and emits **no
   history files** — node 5 (SaveImage preview) is the worker's collection
   point. `.txt` caption files are NOT collected by the worker; pull full pairs
   from ComfyUI `output/<folder_name>/` for the training leg.

## Leg B — the kohya/fluxgym training contract

| Knob | Default | Notes |
|---|---|---|
| base model | FLUX.1-dev | schnell LoRAs underperform; dev is the honest base |
| trigger word | chosen per style | must match the caption prefix from leg A |
| steps | 1500–3000 | ~100/img for 20–30 images |
| rank / alpha | 16 / 16 | 32 for stubborn styles |
| lr | 1e-4 (adamw8bit) | flux standard |
| output | `MODELS/loras/<trigger>.safetensors` | then register in `BACKEND/registry/model_registry.json` |

VRAM: FLUX LoRA training wants ≥24GB — fits one 3090 Ti, but **never co-schedule
with an LTX-22B or FLUX-dev inference job** (house rule).

## Consumer example

```bash
# 1. stage refs + captions into comfyui input/style_dataset/
# 2. submit prep
curl -X POST http://127.0.0.1:7830/api/jobs/render -H 'Content-Type: application/json' \
  -d "{\"job_type\":\"comfyui\",\"model_id\":\"style-lora-train\",\"payload\":$(cat WORKFLOWS/nixflix/dag/style-lora-train.json)}"
# 3. train externally (kohya), drop the .safetensors into MODELS/loras/
```

## Honest gaps

- **No gate verb yet** — `media.train_lora` would need the runner to also stage
  the dataset folder + write captions (today that's manual or lane-side). The
  DAG is in the library and runnable by `model_id`; verb wiring waits on the
  folder-staging step being automated.
- Undersized refs pass through the crop **without padding or error** — pre-flight
  anything under 1024px or the bucket silently shrinks.
- kohya/fluxgym is not yet installed as an ATLAS service — leg B is a documented
  manual/ssh step until someone builds `BACKEND/logic/lora_trainer/`.
