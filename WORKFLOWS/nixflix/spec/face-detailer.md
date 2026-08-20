# face-detailer — NIxFlix workflow spec

- **id:** `face-detailer` · **stage lane position:** idea → image → **image refinement** → character / lipsync / 3D-video
- **kind:** `img2img.face_detail` · **dag:** `WORKFLOWS/nixflix/dag/face-detailer.json`
- **verified 2026-08-18 against live :8188:** all 17 node classes present in `/object_info` (1197 total) — `UNETLoader`, `DualCLIPLoader`, `VAELoader`, `LoadImage`, `ImageScaleToTotalPixels`, `DWPreprocessor`, `SDPoseFaceBBoxes`, `BboxToInt`, `ImageCrop`, `ImageScale`, PuLID stack (`PulidFluxModelLoader` / `PulidFluxInsightFaceLoader` / `PulidFluxEvaClipLoader` / `ApplyPulidFlux`), `CLIPTextEncode`, `FluxGuidance`, `VAEEncode`, `KSampler`, `VAEDecode`, `SolidMask`, `GrowMaskWithBlur`, `ImageCompositeMasked`, `MaskToImage`, `SaveImage`. DWPreprocessor defaults (`yolox_l.onnx` bbox + `dw-ll_ucoco_384_bs5.torchscript.pt` pose) confirmed on disk under `comfyui_controlnet_aux/ckpts/{yzd-v/DWPose, hr16/DWPose-TorchScript-BatchSize5}`; insightface `antelopev2` present.
- **honest gap:** Impact Pack's `FaceDetailer` / `UltralyticsDetectorProvider` are **not installed** (probed 2026-08-18). This DAG is the ADetailer pattern hand-built from live core + controlnet_aux nodes — nothing to download, nothing to install.

## What it does

ADetailer-style auto face pass. Detects the face itself (no hand-painted mask), crops a
1.6× square window around it, re-renders **only that crop** at 1024² with FLUX-dev fp8
while PuLID locks identity from the same input photo, then pastes the detailed face back
through a feathered mask. Pixels outside the face window stay bit-identical to the input.

That makes it the auto-mask middle sibling: `inpaint` = you paint the region by hand,
`upscale-4x` = the whole frame gets resolution, `face-detailer` = the face gets detail.

## Normie-facing

**Detail This Face** — *"The face in this image is mushy. Point the DAG at it; it finds
the face, repaints just the face with real skin/eye/brow texture, and glues it back in.
Nothing else in the picture changes."*

## UI affordance

A **"🙂 Detail face"** button on any image asset card (next to inpaint's "Fix This Spot").
Group shots get a small face-index stepper (node 8: 0, 1, 2…). Output lands as a child
asset (`parent_id` = input) and re-enters the lane for character/lipsync/3D stages.

## Pass chips (user-adjustable nodes)

| Chip | Node | Exposes | Default |
|---|---|---|---|
| Engine | 1 UNETLoader | `unet_name` / `weight_dtype` | flux-dev fp8 — fast mode: schnell + node 19 steps=4 + node 17 guidance=1.0 |
| Input photo | 4 LoadImage | `image` (token `__INPUT_IMAGE__`) | runner-staged upload |
| Normalize | 5 ImageScaleToTotalPixels | `megapixels` | 1.0 |
| Face detect | 6 DWPreprocessor | `detect_face`, `resolution` | enable / 512 |
| Face box | 7 SDPoseFaceBBoxes | `scale` 1.0–2.0, `force_square` | 1.6 / true |
| Face index | 8 BboxToInt | `index` | 0 (first detected face) |
| Face render size | 10 ImageScale | `width` × `height` | 1024² (768 for VRAM squeeze) |
| Identity lock | 14 ApplyPulidFlux (+12) | `weight`, `start_at`/`end_at`; detector provider CPU↔CUDA | 0.9 / CPU |
| Detail prompt | 15 CLIPTextEncode | `text` (token `__PROMPT__`) | texture prompt, see Tokens |
| Negative | 16 CLIPTextEncode | `text` (token `__NEGATIVE__`) | identity-guard negative, see Tokens |
| Guidance | 17 FluxGuidance | `guidance` | 3.5 |
| Detail pass | 19 KSampler | `seed` (`__SEED__`), `denoise` (`__DENOISE__`), steps | 20 steps, denoise 0.45 |
| Edge blend | 23 GrowMaskWithBlur | `expand` −4, `blur_radius` 16 | feather of the paste-back seam |

Re-running with only a changed face-index re-executes from node 8 down — detection,
PuLID embeddings, and text encodes are cached upstream.

## Tokens (runner patches before submit)

| Token | Node.field | Meaning | House default |
|---|---|---|---|
| `__INPUT_IMAGE__` | 4.image | bare filename staged into ComfyUI input dir (from `MEDIA/comfyui_inputs`) | — required, job fails without it |
| `__PROMPT__` | 15.text | what "detailed" means — texture only, **never identity** | `"close-up portrait face of the same person, detailed natural skin texture with visible pores, sharp focused eyes with detailed irises, individual eyebrow hairs, natural lip texture, soft even studio lighting, photorealistic, high detail"` |
| `__NEGATIVE__` | 16.text | identity + plastic-skin guard | `"different person, changed identity, plastic skin, airbrushed, waxy, blurry, deformed eyes, asymmetric eyes, cross-eyed, bad teeth, extra teeth, watermark, text, logo"` |
| `__SEED__` | 19.seed | re-roll the detail pass | random int |
| `__DENOISE__` | 19.denoise | strength knob | `0.45` (0.3 subtle polish … 0.7 heavy rebuild) |

## I/O

- **In:** one image asset (any size, ≥1 detectable face; face ≥ ~128px on the long side
  for the pass to add anything). Staged via MEDIA/comfyui_inputs → ComfyUI input dir.
- **Out:** `MEDIA/generated/{job_id}/`:
  - `detail_*.png` — **primary**: input frame with only the face re-rendered
  - `face_pass_*.png` — raw detailed face crop pre-composite (debug)
  - `mask_debug_*.png` — feathered paste mask (trust surface: *where* the pass touched)

## Execution

```bash
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"face-detailer",
       "payload":"<dag/face-detailer.json with __INPUT_IMAGE__/__PROMPT__/__NEGATIVE__/__SEED__/__DENOISE__ substituted>"}'
```

comfyui_worker strips `__*` top-level keys (BACKEND/logic/gpu_pool/comfyui_worker.py:98)
→ ComfyUI `/prompt` → `/history` → file collect into `MEDIA/generated/{job_id}/`.

## Models (verified 2026-08-18)

- UNET `flux-dev/flux1-dev.safetensors` @ `fp8_e4m3fn` (~11.7 GB)
- DualCLIP `flux-dev/t5xxl_fp8_e4m3fn.safetensors` + `flux-dev/clip_l.safetensors`, type `flux`
- VAE `flux-schnell/ae.safetensors` (the only loadable VAE — shared family file)
- PuLID `pulid_flux_v0.9.1.safetensors` + EVA02 clip + insightface `antelopev2` (CPU default)
- DWPose `yolox_l.onnx` (bbox) + `dw-ll_ucoco_384_bs5.torchscript.pt` (pose) — controlnet_aux ckpts, on disk

## Cost (3090 Ti, 24 GB)

~20 GB peak (dev fp8 + T5/CLIP-L + PuLID stack + DWPose, all resident). The sampler only
touches a 1024² face crop regardless of frame size, so **warm ~25–45 s**; cold adds ~20 s
model loads. Fast mode (schnell 4-step): warm ~10–15 s. **Never co-schedule with an
LTX-22B video job** — pool worker must serialize.

## Failure modes

1. **No face detected** → `SDPoseFaceBBoxes` emits nothing, downstream crop fails. UI guard:
   face-check on asset select; suggest `inpaint` as the manual fallback.
2. **Profile / occluded / tiny faces** — DWPose keypoints get unreliable under ~128 px or
   hard profile angles; detection returns a bad box or none. Same fallback: inpaint.
3. **Group shots detail ONE face per run** (node 8 index). Batch = one job per index;
   upstream cache makes re-runs cheap.
4. **Edge-of-frame faces** — scale 1.6 can push the box past the frame; the crop clips.
   Lower the Face box chip toward 1.2, or accept the clip (paste-back is exact at the
   clipped coords, so the seam still lands).
5. **Seam visibility** — raise node 23 `blur_radius` (16 → 24) or deepen `expand`
   (−4 → −8). `mask_debug_*.png` shows exactly what feather was applied.
6. **Identity drift at high denoise** (>0.6) — raise PuLID weight 0.9 → 1.1 before
   lowering denoise; detail texture should never cost the person.
7. **Plastic skin** — the prompt asked for beauty instead of texture, or denoise too high;
   keep `__PROMPT__` about pores/irises/brows, never "flawless".
8. **VRAM contention** with a resident LTX-22B → OOM; gpu_pool serializes GPU jobs.
