# NIxFlix workflow — tattoo-overlay

- **id:** `tattoo-overlay` · **version:** 1.0.0 · **stage lane:** `commerce` (try-on preview — consumes a skin/club photo asset + a tattoo design asset, emits the preview child asset the Meta-glasses / AR preview surface and storefront listing card render)
- **Normie name:** **Try This Ink**
- **One-liner:** Pick a design, drag it onto your photo, and the ink settles under the skin — pores, sheen and club lighting wrap over it, no sticker look.

## UI affordance
On any skin/arm/club photo (or a storefront tattoo design card): **🖋 Try This Ink** opens the photo with the design floating on top — **drag to place** (hero chip), pinch/slider to size, one **▶ Preview** button and a **🎲 re-roll**. Output lands in the lane as a child of the photo (`parent_id` = photo asset; design id recorded as secondary parent) and is exactly the asset pushed to the glasses preview surface.

## Pass chips (user-adjustable nodes)
| chip | node | fields | default |
|---|---|---|---|
| placement | 18+21 ImageCompositeMasked | x, y | drag on photo (drives BOTH nodes) |
| size | 14 ImageScaleBy | scale_by | 0.35 (0.05–1.5) |
| prompt | 4 CLIPTextEncode | text | prefilled blend prompt |
| re-roll | 7 KSampler | seed | dice button |
| blend strength | 7 KSampler | denoise | 0.55 (0.35 sticker-crisp → 0.8 deep-blend, shape may drift) |
| edge feather | 20 GrowMaskWithBlur | expand, blur_radius | 6 / 8.0 — raise if a seam shows |
| guidance | 6 FluxGuidance | guidance | 3.5 (1.5–6.0) |
| sampler | 7 KSampler | steps, sampler, scheduler | 20 · euler · simple |
| model | 1 UNETLoader | unet_name, weight_dtype | flux-dev fp16; schnell swap = 4 steps |
| resolution cap | 12 ImageScaleToTotalPixels | megapixels | 1.0 (0.5–2.0) |

Click a chip → only that node's settings → re-run downstream; ComfyUI caches loaders, the photo latent and the placed mask across re-runs, so placement/size nudges are cheap.

## Inputs
- **image:** skin/club photo (`__INPUT_SKIN_IMAGE__`, node 10) — any JPEG/PNG; staged to ComfyUI `input/`.
- **image+alpha:** tattoo design PNG with real transparency (`__INPUT_TATTOO_IMAGE__`, node 11) — from MEDIA/pool, a storefront design asset, or an earlier image-stage output.
- **int,int:** ink top-left position in capped-photo pixels (`__POS_X__`/`__POS_Y__`, nodes 18+21 — the GUI maps its drag point to the 1 MP-capped frame and substitutes both nodes together).
- **float:** design scale multiplier (`__TATTOO_SCALE__`, node 14, default 0.35).
- **text:** blend prompt (`__PROMPT__`, node 4) — describes ink-under-skin, not the design. Optional negative (`__NEGATIVE__`, node 5 — FLUX at cfg 1.0 effectively ignores it).
- **int:** seed (`__SEED__`, node 7).

## Outputs
One PNG in `MEDIA/generated/{job_id}/` — the photo with the ink zone re-diffused and pasted back through the feathered mask (node 24 → 9); pixels outside the mask are bit-identical to the capped input. Registered as a child of the photo asset; this is the commerce preview asset for the glasses surface.

## Estimated cost (3090 Ti, 1 MP)
- FLUX.1-dev fp16, 20 steps, single masked pass: **~40–80 s** sampled (weights ~23.4 GB peak — never co-scheduled with the LTX 22B video model). First run adds model-load time.
- fp8_e4m3fn dtype halves UNET VRAM (~11.7 GB); schnell swap → ~6–10 s at 4 steps (fine for placement iteration, final render on dev).
- Masking does not save compute — noise_mask limits WHERE the sampler changes, not how long it runs.

## Failure modes
1. **Design JPEG / no alpha** → mask is all-ink, paints a white rectangle on skin. GUI must reject non-alpha designs or key them first (route through `background-remove`).
2. **Placement near frame edge** → composite clips cleanly, but the re-diffused zone hugs the border; seams show if the mask is clipped AND feather is high — lower edge feather or move the ink.
3. **Denoise too low (<0.4)** → flat sticker look survives; the blend prompt can't overcome the pasted pixels. Too high (>0.75) → design shape drifts, thin linework melts. Stay 0.45–0.7 for line tattoos.
4. **Curved anatomy (shoulder, forearm wrap)** → this graph does NOT warp the design onto body curvature; flat paste + blend only. True wrap needs a UV/depth-warp step (controlnet_aux depth + mesh warp — not wired here); acceptable for preview-grade try-on, not for final print stencil.
5. **Dark club photo / heavy color cast** → ink can pick up the cast unevenly; add "colored club lighting, neon reflections" to the blend prompt, or pre-grade via `color-grade`.
6. **OOM** when VRAM is shared with LTX video jobs → flip node 1 `weight_dtype` to fp8_e4m3fn or drop to schnell.
7. **Token left unsubstituted** → ComfyUI 400 on node 10/11 or a literal-string INT crash on 18/21; submitter owns substitution (worker strips `__` metadata keys only, comfyui_worker.py:98). pos_x/pos_y must BOTH be substituted — substituting only one desyncs mask and paste.
8. **Identity/brand design lock** → the sampler reinterprets fine detail; for a logo-exact mark keep denoise ≤0.45, or accept it as "ink-style rendering", or follow up with the FLUX union controlnet (`flux1-dev-controlnet-union.safetensors`, installed) wired to a canny of the flat composite — not wired in v1.0.0.
