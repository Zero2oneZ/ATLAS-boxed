# NIxFlix · OUTPAINT — "Extend Canvas"

**Stage lane:** `idea → image → [THIS: extend canvas] → character sheet → lipsync → 3D/video scene`.
Consumes an image asset (usually the txt2img output via `parent_id`), returns a wider/taller
image asset. The original pixels survive untouched — only the new ring is generated.

**Normie name + one-liner:** **Extend Canvas** — *drag any edge of your picture outward and AI
paints what was beyond the frame.*

## UI affordance
- **↔ Extend** button on every image card in the stage lane (plus a `cursor_lens` verb on hover).
- Edge-drag control over the thumbnail: drag left/top/right/bottom to set pads (snapped to 8 px),
  one prompt box pre-filled from the parent asset's prompt, **Extend** runs it.
- Output drops in the lane as a child of the input (lineage by `parent_id`); pass-chip row
  appears under it immediately. ComfyUI caches the parent encode, so chip re-runs are fast.

## Pass chips exposed (`__pass_chips` in the DAG)
| chip | node | fields |
|---|---|---|
| `source` | 6 LoadImage | image (staged parent filename) |
| `pad` | 10 ImagePadForOutpaint | left/top/right/bottom (step 8), feathering |
| `prompt` | 4 CLIPTextEncode | text — describe the WHOLE scene, not just the border |
| `blend` | 11 VAEEncodeForInpaint | grow_mask_by (seam softening 0–64) |
| `sampler` | 7 KSampler | seed, steps, denoise (keep 1.0 — lower leaves noise in the ring) |
| `model` | 1 UNETLoader | schnell 4-step (default) ↔ dev quality mode* |

*dev quality mode = swap node 1 to `flux-dev/flux1-dev.safetensors`, steps 20, insert
FluxGuidance 3.5 on positive (node verified on :8188). Slower, cleaner detail on big extensions.
Node 12 (DifferentialDiffusion) is wired in permanently — it maps the feathered mask gradient
to per-pixel denoise strength, which is what makes seams soft; not user-exposed.

## Inputs
- `image` (asset, required): parent staged into ComfyUI `input/` — patch `6.inputs.image` with
  the staged filename (drop zone `MEDIA/comfyui_inputs`, lineage parent_id). GUI/worker stages.
- `text` (prompt): full-scene description; pre-fill from the parent's generation prompt.
- 4 ints: pad per edge, multiples of 8 (node enforces).

## Outputs
- One PNG, dimensions = parent + pads (1024×1536 → 1280×1536 at +256 right, proven live).
- Lands in `MEDIA/generated/{job_id}/` via SaveImage `NIxFlix/outpaint`; job `result_json.files`.

## Estimates (3090 Ti, 24 GB)
- **15.0 s measured live** at 1280×1536 output (schnell 4-step, warm models, 2026-08-16).
- +20–40 s cold model load. Peak VRAM ~18–22 GB (bf16 unet + t5-fp8; ComfyUI auto-offloads).
- dev quality mode: ~60–90 s.

## Failure modes
1. **Prompt mismatch** — describing only the border gives incoherent rings; restate the scene.
2. **Visible seam** — raise feathering (40→80) then grow_mask_by (8→16); re-run `blend` chip.
3. **Detail drift on big extensions** — schnell 4-step softens beyond ~50% canvas growth; use
   dev quality mode or chain two smaller extends.
4. **Identity drift at the boundary** — FLUX is not an inpaint specialist; original region is
   pixel-safe (mask keeps it at zero denoise) but seam style continuity is best-effort.
5. **LoadImage staging** — `6.inputs.image` must name a file in ComfyUI `input/`; submitting the
   GUI's asset path directly errors ("image not found"). Worker/GUI stages first.
6. **VRAM OOM** — total canvas ≥2048 px/side with bf16 can OOM; shrink pads or split the extend.
7. **Metadata keys** — `__*` keys are NIxFlix metadata; the :7830 worker strips them before
   ComfyUI /prompt. Raw posts must strip too or validation 400s.

## Patch points (GUI contract)
`6.inputs.image` · `10.inputs.{left,top,right,bottom,feathering}` · `11.inputs.grow_mask_by` ·
`4.inputs.text` · `7.inputs.{seed,steps}` · `1.inputs.unet_name`

DAG: `WORKFLOWS/nixflix/dag/outpaint.json` — all 12 class_types registered + all model names
loadable on ComfyUI :8188 (2026-08-16). **Executed live:** prompt d5292715, 15.0 s,
1024×1536 → 1280×1536. Graph shape mirrors verified txt2img job-35d529bcca.
