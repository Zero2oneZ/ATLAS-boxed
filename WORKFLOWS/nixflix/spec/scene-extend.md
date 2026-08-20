# NIxFlix · SCENE-EXTEND — "Extend the Scene" (outpaint chain)

- **id:** `scene-extend` · **stage lane position:** idea → image → **[THIS: extend the scene, 2 hops per job, chainable]** → character sheet → lipsync → 3D/video scene
- **kind:** `outpaint-chain` · **dag:** `WORKFLOWS/nixflix/dag/scene-extend.json` (18 nodes, ComfyUI API format)
- **sibling:** `outpaint` (single-pass Extend Canvas) — scene-extend is the chained form.
- **verified 2026-08-18:** all 11 distinct node classes re-probed against live `:8188 /object_info`; all 5 model files verified against live `/models/*`. Graph recipe inherits the **executed-live** outpaint sibling (prompt d5292715, 15.0 s, 1024×1536 → 1280×1536, 2026-08-16).

## What it does

Extends a scene **two outpaint hops in one job**: hop A pads the parent image and
generates only the new ring, hop B pads hop A's decoded output and generates the
next ring. Both rings come down in one job (`hop_a` intermediate + `extended`
final). For hops 3+ the lane re-submits the `extended` output as the next input —
chained jobs joined by `parent_id` lineage, two rings per job.

The original pixels survive every hop untouched: `DifferentialDiffusion` (node 12)
wraps the model **once** and feeds both samplers, so each hop's feathered mask
gradient drives per-pixel denoise and only the new ring is ever noised.

**Default direction:** RIGHT, twice — 1024 → 1280 → 1536 wide. That is deliberate:
the output is a **pan plate** for `img2video-ltx`. This is the "keep going" verb
the video lane points at (`txt2video-ltx` failure mode 4: a >10 s single LTX gen
drifts and blows VRAM; a wide plate + short clips does not).

**Normie one-liner:** *"Drag the edge of your scene outward and keep going — each
run paints two more slices of whatever was beyond the frame."*

## UI affordance

- **⟶ Keep Going** button on every image card (plus a `cursor_lens` verb on the
  thumbnail of any scene: "extend scene" → `scene-extend`).
- Edge-drag control over the thumbnail sets hop-1 pads; hop-2 pads default to
  "same again" and can be edited on the chip row. One prompt box pre-filled from
  the parent asset's prompt.
- Output drops in the lane as **two children** of the input (`hop_a`, `extended`);
  `extended` carries a one-click **⟶ Again** that re-submits it as the next input.
- Downstream affordance on the final plate: "make it move" → `img2video-ltx`
  with a pan prompt.

## Pass chips (`__pass_chips` in the DAG)

| chip | node | fields |
|---|---|---|
| source | 6 LoadImage | image (staged parent filename) |
| scene prompt | 4 CLIPTextEncode | text — describe the WHOLE final scene |
| hop-2 prompt | 14 CLIPTextEncode | defaults to the same `__PROMPT__`; patch directly for divergent far-ring content |
| hop 1 edges | 10 ImagePadForOutpaint | left/top/right/bottom (step 8), feathering |
| hop 2 edges | 20 ImagePadForOutpaint | same, applied to hop 1's output |
| hop 1 blend | 11 VAEEncodeForInpaint | grow_mask_by (seam softening 0–64) |
| hop 2 blend | 21 VAEEncodeForInpaint | grow_mask_by for ring 2 |
| hop 1 sampler | 7 KSampler | seed (`__SEED__`), steps — keep denoise 1.0 |
| hop 2 sampler | 17 KSampler | shares `__SEED__`; patch a literal int to re-roll ring 2 alone |
| quality | 1 UNETLoader | schnell 4-step (default) ↔ dev quality mode* |

\* dev quality mode = swap node 1 to `flux-dev/flux1-dev.safetensors`, steps 20 on
**both** samplers, insert FluxGuidance 3.5 on both positives (nodes verified on
:8188). ~3–4× slower; use it for the final plate, not for scouting the chain.

## Inputs

- `input_image` (asset, required): parent staged into ComfyUI `input/` —
  `dag_runner.run("scene-extend", {...})` resolves MEDIA/ paths, `/generated/…`
  URLs and absolute paths, copies to `input/`, and sweeps every LoadImage node to
  the staged name. Raw posters: patch `6.inputs.image` to a bare filename already
  in the ComfyUI input dir.
- `prompt` (text, required): the WHOLE final scene, both rings consistent with it.
- `negative` (text, optional): usually empty on the schnell path.
- 8 ints: pad per edge per hop, multiples of 8 (node-enforced).

## Outputs

`MEDIA/generated/{job_id}/`, two PNGs:

- `nixflix/scene-extend/hop_a_*.png` — parent + hop-1 pads (1024×1024 → 1024×1280 at +256 right).
- `nixflix/scene-extend/extended_*.png` — hop A + hop-2 pads (→ 1024×1536 default) — **the plate**, lineage child of the input asset, intended as the next `input_image` or an `img2video-ltx` source.

## Runtime tokens (patched by `dag_runner.py`)

| token | lands at | notes |
|---|---|---|
| `__PROMPT__` | `4.inputs.text`, `14.inputs.text` | both hops by default |
| `__NEGATIVE__` | `5.inputs.text` | empty default |
| `__SEED__` | `7.inputs.seed`, `17.inputs.seed` | same seed both hops = coherent rings |
| `__INPUT_IMAGE__` | `6.inputs.image` | staged bare filename |
| `__DENOISE__` | — not used | denoise is pinned 1.0; lower leaves noise in the ring |

## Model requirements (all verified loadable on :8188, 2026-08-18)

- `flux-schnell/flux1-schnell.safetensors` (UNETLoader, diffusion_models) — default engine; quality chip swaps `flux-dev/flux1-dev.safetensors`.
- `flux-dev/t5xxl_fp8_e4m3fn.safetensors` + `flux-dev/clip_l.safetensors` (DualCLIPLoader, text_encoders, type `flux`).
- `flux-schnell/ae.safetensors` (VAELoader) — **the only loadable FLUX VAE** (index.json convention; flux-dev's ae is invisible to VAELoader).
- No LoRAs, no upscale models, no PuLID — nothing else to download.

## Consumer

```bash
# Preferred — the runner stages the image, substitutes tokens, strips __ keys:
python3 - <<'PY'
import sys; sys.path.insert(0, "/data/Projects/ATLAS/BACKEND/logic")
from nixflix.dag_runner import run
print(run("scene-extend", {
    "input_image": "MEDIA/generated/job-abc123/nixflix/hq_00001_.png",
    "prompt": "neon-lit night market street stretching into the distance, cinematic wide shot, wet pavement reflections, the scene continuing naturally beyond the frame",
}))
PY

# Raw — strip top-level __* keys yourself or ComfyUI /prompt 400s/500s:
curl -X POST http://127.0.0.1:7830/api/jobs/render \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"comfyui","model_id":"scene-extend","payload":<this file, __ keys stripped, tokens substituted>}'
```

## Estimates (3090 Ti, 24 GB)

- **~25–35 s warm** for the 2-hop job at default growth (one schnell 4-step hop
  measured 15.0 s live on the outpaint sibling; hop B is a same-size pass over
  cached loaders).
- +20–40 s cold model load. Peak VRAM ~18–22 GB (bf16 unet + t5-fp8; ComfyUI
  auto-offloads). dev quality mode: ~2–3 min for both hops.
- Chaining to a 6-ring plate = 3 jobs ≈ 1.5–2 min warm total.

## Honest gaps / failure modes

1. **Two hops are baked in.** ComfyUI API graphs are static — there is no N-hop
   loop node. Hops 3+ are **separate jobs**: re-submit `extended_*.png` as
   `input_image`. The lane's **⟶ Again** button is the loop.
2. **It is an image plate, not a longer video.** "Extend a video scene" =
   scene-extend the keyframe plate, then feed the plate to `img2video-ltx` with a
   pan/crawl prompt. No temporal extension happens in this DAG.
3. **Hop-2 prompt shares `__PROMPT__` by default.** Divergent far-ring content
   requires patching `14.inputs.text` directly (post-substitution) — the pass chip
   exists, but the token system does not have a second prompt slot.
4. **Same seed both hops.** Patch `17.inputs.seed` to a literal to re-roll only
   ring 2; there is no per-hop seed token.
5. **Seam compounding** — each hop's seam is best-effort; on a long chain, ring N
   sits next to ring N−1's seam. Raise feathering (40→80) then grow_mask_by
   (8→16) on the offending hop and re-run that job.
6. **Detail drift on big growth** (inherited from the sibling): schnell 4-step
   softens beyond ~50% canvas growth per hop — that is exactly why this DAG hops
   twice at +256 instead of once at +512. Use dev quality mode for the final plate.
7. **Prompt mismatch** — describing only the border gives incoherent rings;
   restate the whole scene. T5-fp8 truncates past ~200 words.
8. **VRAM ceiling** — total canvas ≥2048 px/side with bf16 can OOM; shrink pads or
   split the chain. **Never co-schedule with the LTX 22B video model resident**
   (index.json convention).
9. **LoadImage staging** — `6.inputs.image` must name a file in ComfyUI `input/`;
   raw GUI asset paths error ("image not found"). Use the runner or stage first.
10. **Metadata keys** — `__*` keys are NIxFlix metadata; the :7830 worker strips
    them before ComfyUI /prompt. Raw posts must strip too.

## Patch points (GUI contract)

`6.inputs.image` · `4.inputs.text` · `14.inputs.text` ·
`10.inputs.{left,top,right,bottom,feathering}` · `20.inputs.{left,top,right,bottom,feathering}` ·
`11.inputs.grow_mask_by` · `21.inputs.grow_mask_by` ·
`7.inputs.{seed,steps}` · `17.inputs.{seed,steps}` · `1.inputs.unet_name`
