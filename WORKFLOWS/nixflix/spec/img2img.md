# img2img — Restyle with Direction

**Stage lane position:** `idea →` **IMAGE** `→ character sheet → lipsync → 3D/video scene`
Second slot in the lane. Consumes any upstream image (a txt2img output, an upload, a
character-sheet frame) by `parent_id`, emits an image that becomes the next stage's input.

**Normie name:** **Restyle with Direction**
**One-liner:** "Keep the picture, change the feel — tell it what you want and how far to go."

**UI affordance:** The `✏️ Image-to-Image` tool panel (`web/app.jsx` case `"img2img"`):
drop-zone for the source image + edit-prompt textarea + one **▶ Restyle** button. The
`style` mode chip in that panel maps to this workflow; `inpaint`/`upscale`/`blend` are
separate DAGs. AI-power-mouse verb on any image asset: `restyle this…`.

## Pass chips (user-adjustable nodes)
| chip | node | exposes | notes |
|------|------|---------|-------|
| `prompt` | 4 CLIPTextEncode | text | the direction ("make it watercolor dusk") |
| `denoise` | 7 KSampler | denoise 0.2–0.9 | **hero chip** — slider under every output; low = faithful, high = reimagined |
| `sampler` | 7 KSampler | steps, sampler_name, scheduler | default 8/euler/simple |
| `model` | 1 UNETLoader | schnell ↔ dev | dev = quality mode, set steps ≥20 |
| `resolution` | 11 ImageScaleToTotalPixels | megapixels 0.25–2.0 | aspect-safe cap |

Click a chip → only that node's settings → re-run downstream (ComfyUI caches
loaders 1–3 and encode 6 when their inputs are unchanged).

## Inputs
- **image** (required): staged into ComfyUI `input/`; GUI drop-zone → `MEDIA/comfyui_inputs`, or upstream asset via `parent_id`
- **prompt** (required): text direction
- **negative** (optional): ignored by schnell at cfg 1.0, kept for dev-mode parity
- **seed** int, **denoise** float 0.2–0.9 (default 0.6)

## Outputs
- One PNG via SaveImage prefix `nixflix/img2img` → lands `MEDIA/generated/{job_id}/`,
  returned in `result_json.files`, lineage recorded with `parent_id` = source asset.

## VRAM / time (RTX 3090 Ti 24 GB)
- Peak ~20–22 GB (schnell bf16 + T5-fp8 + clip_l + VAE; same envelope as the proven txt2img job-35d529bcca). First run adds ~30–60 s cold model load.
- schnell, 8 steps, ≤1 MP: **~5–10 s**. dev, 20 steps: ~30–45 s.

## Execution contract
`comfyui_worker.py` posts the payload **verbatim** to `/prompt`. Submitter must strip
all `__*` keys and substitute `__INPUT_IMAGE__`, `__PROMPT__`, `__NEGATIVE__`,
`__SEED__`, `__DENOISE__` before POST `:7830/api/jobs/render` (see `__worker_note`).

## Failure modes
- **Placeholder not substituted / image not staged** → LoadImage hard-error; job fails fast.
- **Oversized source (4K+)** → OOM without node 11; do not bypass the downscale.
- **denoise < 0.3** → output ≈ input ("nothing happened" complaint).
- **denoise > 0.85 on schnell** → composition lost, muddied txt2img; switch to dev for high-denoise work.
- **Non-image drop** (pdf/svg/etc.) → LoadImage rejects; GUI must MIME-gate the drop-zone.
- **flux-dev VAE trap** → only `flux-schnell/ae.safetensors` is loadable; `flux-dev/ae.safetensors` is NOT in the VAE list — never point node 3 at it.

## Caveats
- True inpainting (masked) and ControlNet-locked restyle are NOT this graph — they need
  `SetLatentNoiseMask` / controlnet_aux preprocessors and are separate NIxFlix DAGs.
- Node graph shape 1–9 mirrors the txt2img reference that ran live today; only nodes
  10/11/6 (LoadImage→Scale→VAEEncode) are new, all verified present on :8188.
