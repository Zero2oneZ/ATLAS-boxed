# NIxFlix workflow — inpaint

- **id:** `inpaint` · **version:** 1.0.1 · **stage lane:** `image` (refinement pass — sits ON the image stage, consumes any image asset, emits a child asset that continues down idea → image → character sheet → lipsync → 3D/video)
- **Normie name:** **Fix This Spot**
- **One-liner:** Paint over the broken part, say what should be there instead — the hand gets five fingers, the frame stays untouched everywhere else.

## UI affordance
On any image output in the stage lane: **🖌 Fix This Spot** button opens a mask brush over the image (paint = repaint zone), one prompt box ("what should be here?"), one **▶ Fix** button and a **🎲 re-roll** (new seed, same mask+prompt — hands often need 2-3 rolls). Output lands back in the lane as a child (`parent_id` = source asset) — lineage preserved for downstream re-runs.

## Pass chips (user-adjustable nodes)
| chip | node | fields | default |
|---|---|---|---|
| prompt | 4 CLIPTextEncode | text | — (hero chip) |
| re-roll | 7 KSampler | seed | dice button, random 0..1e15 |
| edge blend | 12 GrowMaskWithBlur | expand, blur_radius | 8 / 8.0 — raise if a seam shows |
| guidance | 6 FluxGuidance | guidance | 3.5 (1.5–6.0) |
| sampler | 7 KSampler | steps, sampler, scheduler | 20 · euler · simple |
| model | 1 UNETLoader | unet_name, weight_dtype | flux-dev fp16; schnell swap = 4 steps |
| resolution cap | 11 ImageScaleToTotalPixels | megapixels | 1.0 (0.5–2.0) |

Click a chip → only that node's settings → re-run downstream; ComfyUI caches loaders/latents across re-runs.

## Inputs
- **image+mask:** PNG whose alpha channel is the painted mask (transparent = repaint). Painted in-GUI; staged to the ComfyUI `input/` dir, filename substituted for `__INPUT_IMAGE_WITH_ALPHA__` (node 10).
- **text:** what should appear inside the mask (`__PROMPT__`, node 4). Optional negative (`__NEGATIVE__`, node 5 — FLUX at cfg 1.0 effectively ignores it).
- **int:** seed (`__SEED__`, node 7 — wired as of 1.0.1; was a literal 0 before, making re-roll a no-op).

## Outputs
One PNG in `MEDIA/generated/{job_id}/` — the repainted region composited back onto the original pixels (node 14 → 9). Registered as a child of the input asset.

## Estimated cost (3090 Ti, 1 MP)
- FLUX.1-dev fp16, 20 steps: **~40–80 s** sampled (weights ~23.4 GB — tight but runnable via ComfyUI offload; slower if LTX/VRAM is shared). First run adds model-load time.
- fp8_e4m3fn dtype halves UNET VRAM (~11.7 GB) with minor quality cost; schnell swap → ~6–10 s at 4 steps.
- Masking does not save compute — noise_mask limits WHERE the sampler changes, not how long it runs. Cost equals a full txt2img at the same resolution.

## Failure modes
1. **JPEG / no alpha input** → mask is all-keep, output equals input. GUI must reject or auto-mask.
2. **Prompt describes the whole scene instead of the region** → the model redraws the same defect. Region-focused prompts ("a relaxed open hand, five fingers") are more reliable.
3. **Large mask (>~35 % of frame)** → blur/seam artifacts: this graph repaints with the base dev model, not a dedicated inpaint checkpoint. Big fills want `flux1-fill-dev.safetensors` (FLUX Fill + InpaintModelConditioning) — **not installed**; download and symlink into `diffusion_models/` if that use case matters.
4. **OOM** when VRAM is shared with LTX video jobs → flip node 1 `weight_dtype` to fp8_e4m3fn or drop to schnell.
5. **Hard paste seam** on busy backgrounds → raise edge-blend chip (expand/blur_radius).
6. **Token left unsubstituted** → ComfyUI 400 "image not found" on node 10; submitter owns substitution (worker strips `__` metadata keys only, comfyui_worker.py:98).
7. **Identity drift on face-detail swaps** → base FLUX repaint is prompt-guided, not identity-locked; for same-person face work route through the PuLID stack (installed) or the character-consistent-set workflow instead.
