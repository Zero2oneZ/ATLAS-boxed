# image-to-3d — Reconstructor Prep (FLUX-dev img2img)

**Stage lane:** `image → 3D` (the prep slot) · siblings: `turntable` (LTX orbit video),
`turnaround` (LTX orbit → 8-view contact sheet)
**Normie name:** **Prep for 3D** — one-line: *"Cleans your picture into the exact
studio front-shot a 3D scanner app wants — square, centered, plain background, no shadows."*

## Honest scope (read this first)

**No mesh comes out of ComfyUI on this box.** The ComfyUI-Trellis2-GGUF custom-node
pack is symlinked into `custom_nodes` but registers **zero nodes** on live `:8188`
(import fails, probed 2026-08-17), so the true image→mesh step is **external** to this
graph. What this DAG honestly delivers is **step 0**: the normalized single-image input
every reconstructor (Trellis / Hunyuan3D-2 / TripoSR) demands — square canvas, single
subject dead-center with margin, seamless neutral background, soft even lighting,
orthographic front view, no cast shadows. Feed the output to the external mesh step
(§ External 3D step), or take the sibling legs instead: `turntable` for a video-model
approximation of the spin, `turnaround` for the 8× 45° frame set multi-view
reconstructors consume.

## UI affordance

A **"🧊 Prep for 3D"** button on any image asset card (txt2img/img2img/product
outputs). Output lands as a **child asset** (`parent_id` = source image) stamped
"3D-ready". The card then offers three forward chips: **Export for mesh tool**
(copies to `MEDIA/export/`), **🎥 Turntable** (orbit video sibling), **🔄 Turnaround**
(8-view set sibling).

## Pass chips (user-adjustable nodes)

| Chip | Node | Exposes | Default |
|---|---|---|---|
| Input still | 6 LoadImage | `image` (`__INPUT_IMAGE__` — staged bare filename) | parent asset |
| Prompt | 4 CLIPTextEncode | `text` (`__PROMPT__`) | template below |
| Negative | 5 CLIPTextEncode | `text` (`__NEGATIVE__`) | template below — *live at cfg 3.5* |
| Canvas | 7/8 INTConstant | `value` × 2 (multiple of 16) | 1024 × 1024 — **keep square** |
| Sampler | 11 KSampler | `seed` (`__SEED__`), `steps` 24, `cfg` 3.5, `denoise` (`__DENOISE__`) 0.5 | 0.35 keep-identity … 0.65 force-clean bg |
| Precision | 1 UNETLoader | `weight_dtype`: `default` ↔ `fp8_e4m3fn` | default (bf16) |

Default prompt template (runner patches `__PROMPT__`):

```
a single <subject>, perfectly centered, full object visible with margin on all sides,
plain seamless neutral light-gray studio background, soft even diffuse lighting,
no shadows, orthographic front view, product photography for 3D reconstruction reference
```

Default negative (`__NEGATIVE__`):

```
cluttered background, textured background, cast shadow, harsh lighting, perspective
distortion, fisheye, cropped, cut off, multiple objects, hands, text, watermark, border
```

Click chip → only that node's settings → re-run downstream. ComfyUI caches the VAE
encode and CLIP embeds by input hash, so a seed/denoise tweak skips image prep.

## I/O

- **In:** one image asset (any kind, any size — node 9 center-crop/scales to canvas);
  optional prompt/negative overrides; seed + denoise.
- **Out:** one PNG at canvas size (default 1024²) via SaveImage (`NIxFlix/image-to-3d/prep_*`),
  collected by comfyui_worker into `MEDIA/generated/{job_id}/`, returned in
  `result_json.files`, registered in MEDIA/pool with `parent_id` lineage.

## Execution

```
POST :7830/api/jobs/render {job_type:"comfyui", model_id:"image-to-3d", payload: dag/image-to-3d.json}
```

→ comfyui_worker strips `__*` keys → patches `__INPUT_IMAGE__` (after copying the
parent into ComfyUI's input dir), `__PROMPT__`, `__NEGATIVE__`, `__SEED__`,
`__DENOISE__` → ComfyUI `/prompt` → `/history` → file collect.

```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"image-to-3d",
       "payload":"<contents of dag/image-to-3d.json>",
       "inputs":{"image":"pool_asset_4815162342.png",
                 "prompt":"a single oak armchair, ... (template above)",
                 "seed":-1,"denoise":0.5}}'
```

## Models (verified live on :8188, 2026-08-15)

- UNET `flux-dev/flux1-dev.safetensors` (bf16; fp8 chip available)
- DualCLIP `flux-dev/t5xxl_fp8_e4m3fn.safetensors` + `flux-dev/clip_l.safetensors`, type `flux`
- VAE `flux-schnell/ae.safetensors` — the only loadable FLUX VAE (flux-dev's own ae
  sits under `unet/`, invisible to VAELoader)

## External 3D step (the real mesh)

The prep PNG satisfies the single-image input contract of the open reconstructor
family. Until the in-ComfyUI Trellis2-GGUF pack is fixed (zero registered nodes,
probed 2026-08-17), run one of:

| Tool | Input it wants | Notes |
|---|---|---|
| **Trellis** (standalone repo/venv) | this prep PNG directly | the intended in-ComfyUI target once the pack imports |
| **Hunyuan3D-2** | this prep PNG; mv variant wants `turnaround`'s 8 frames | stronger geometry, heavier venv |
| **TripoSR** | this prep PNG | fastest, weakest fine detail — good smoke test |

Handoff: copy the output to `MEDIA/export/{job_id}/prep_*.png` (the Export chip).
When the mesh comes back (`.glb`/`.obj`), register it in MEDIA/pool with
`parent_id` = this job's output asset so the lane shows image → prep → mesh.
Fixing the Trellis2-GGUF import turns this lane position into a true in-graph stage —
the DAG then gains a mesh tail and this section shrinks to a model-name note.

## VRAM / time (3090 Ti 24GB)

- bf16 path: UNet 23.8GB + T5-fp8 4.9GB → partial offload, peak ~23GB. Denoise 0.5
  runs ~12 effective steps of the 24-step schedule: **~45–80s @1024²**.
- fp8 chip: UNet ~12GB, no offload: **~20–40s**, visually near-identical.
- **Never co-schedule with the LTX 22B video model resident** (nixflix index
  convention) — gpu_pool must serialize GPU jobs.

## Failure modes

1. **`__` keys not stripped** → ComfyUI `/prompt` 400/500; comfyui_worker strips
   since 2026-08-15.
2. **Input not staged** → LoadImage fails the job; LoadImage reads only ComfyUI's
   input dir — copy-then-patch `6.image` (fleet contract).
3. **Expecting a mesh from this job** → impossible until the Trellis2-GGUF pack
   imports; this graph's deliverable is the prep PNG (see § External 3D step).
4. **Denoise >0.65** → subject gets re-drawn (identity drift); **<0.3** → background
   clutter survives normalization. 0.5 is the calibrated middle.
5. **Non-square canvas** → reconstructors letterbox/crop badly; keep node 7 == node 8.
6. **VRAM contention with an LTX video job** → offload thrash / OOM; serialize.
7. **Fine surface detail may shift** — this is a re-draw, not a filter: logos, print
   text, and jewelry can mutate at denoise 0.5. For pixel-exact identity chain
   `background-remove` first (NOTE: its RMBG nodes are NOT installed on :8188 per its
   DAG header) or drop denoise to 0.35.
8. **Text/logos you want to keep** — the default negative removes them; trim "text"
   from the negative chip if the print is part of the asset.
