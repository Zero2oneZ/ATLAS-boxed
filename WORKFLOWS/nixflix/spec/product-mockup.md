# product-mockup — Lifestyle Mockup

- **id:** `product-mockup` · **version:** 1.0.0 · **stage lane:** `commerce` — a side lane that consumes any `image`-stage asset (supplier photo, upload, txt2img product render, or a `background-remove` cutout) and emits a storefront-ready mockup. Feeds the Shopify CSV pipeline. Lineage: `parent_id` = product photo asset.
- **Normie name:** **Lifestyle Mockup**
- **One-liner:** "Drop in a product photo, describe the scene — your product shows up on the kitchen table / studio podium / forest moss, label pixel-perfect."

## UI affordance
On any image asset in the lane (and in the Shopify import flow): **🛍 Lifestyle Mockup** button → scene-prompt box ("where does this product live?") + **▶ Mock it up**. Result lands as a child artifact. AI-power-mouse verb on a product asset: `mockup this…`. Batch mode: the Shopify CSV importer fans one product photo + N scene presets into N child assets.

## Pass chips (user-adjustable nodes)
| chip | node | fields | default |
|---|---|---|---|
| scene | 4 CLIPTextEncode | text | — (**hero**) the lifestyle scene around the product |
| re-roll | 7 KSampler | seed | dice — scene lottery, product never changes |
| shadow rim | 15 GrowMaskWithBlur | expand 6, blur 8 | repaint bleed past the silhouette — where contact shading forms |
| edge feather | 18 GrowMaskWithBlur | blur 2 | seam softness on the pixel paste-back |
| scene strength | 7 KSampler | denoise 0.85–1.0 | 1.0 = full new scene; <1 lets the original backdrop ghost through |
| guidance | 17 FluxGuidance | 1.5–6.0 | 3.5 |
| sampler | 7 KSampler | steps / euler / simple | 20 |
| model | 1 UNETLoader | dev ↔ schnell | schnell swap → steps=4, ~8–12 s |
| resolution | 11 ImageScaleToTotalPixels | megapixels 0.5–2.0 | 1.0 |
| mask channel | 13 ImageToMask | red / alpha | red for mask PNGs; alpha when the input IS the cutout |

Click a chip → only that node's settings → re-run downstream (loaders 1–3, encode 6, and the mask leg cache across re-rolls).

## Inputs
- **product image** (required): staged into ComfyUI `input/` — `__PRODUCT_IMAGE__` (node 10).
- **product mask** (required): white-on-black PNG, same dims — `__PRODUCT_MASK__` (node 12). Sources: the `background-remove` dag's `cutout_mask`, an external rembg/PIL white-threshold step in the import pipeline, or pass the RGBA cutout itself and flip the mask-channel chip to `alpha`.
- **scene prompt** (required): `__SCENE_PROMPT__` (node 4). **negative** (optional, node 5). **seed** int (node 7).

## Outputs
One PNG via SaveImage prefix `nixflix/product-mockup` → `MEDIA/generated/{job_id}/`, returned in `result_json.files`; child of the product asset, mask recorded as secondary parent.

## How it works (why the label survives)
`SetLatentNoiseMask` (16) confines diffusion to the inverted+softened mask — the background alone is repainted at denoise 1.0 while the product latent passes through untouched. Then `ImageCompositeMasked` (19) pastes the **original product pixels** back over the generated scene, so logos, labels, and fine print stay byte-exact — the hard requirement for commerce.

## VRAM / time (RTX 3090 Ti 24 GB)
- FLUX-dev fp16, 20 steps, 1 MP: **~40–80 s**, peak ~23 GB (tight; never co-scheduled with the LTX 22B video model). First run adds ~30–60 s cold load.
- `weight_dtype: fp8_e4m3fn` halves UNET VRAM (~11.7 GB) at minor quality cost; schnell 4-step swap: **~8–12 s**.

## Failure modes
1. **No mask staged** → LoadImage hard-error on node 12. Auto-matting in-graph is NOT available today: ComfyUI-RMBG + RMBG-2.0 are uninstalled (see `background-remove`). Until that pack lands, the pipeline must derive masks externally or ship RGBA cutouts.
2. **Mask/photo dims mismatch** → composite misalignment. Nodes 11/12b scale both with identical params — keep the staged mask at the photo's native size.
3. **Mask leaks** (background pixels inside "product") → those pixels are pasted over the new scene as artifacts. Clean the matte upstream; do not fix with edge feather.
4. **Sticker look** — product keeps its original lighting (no IC-Light relight installed); mitigate by prompting scene lighting that matches the photo, and raise the shadow-rim chip so the repaint forms contact shading around the base.
5. **OOM on shared VRAM** → flip node 1 to fp8 or schnell.
6. **flux-dev VAE trap** → only `flux-schnell/ae.safetensors` is VAELoader-visible; never point node 3 at `flux-dev/ae.safetensors`.

## Caveats
- True relighting (IC-Light) and generative shadows under the product are v2; the shadow-rim rim is the honest substitute today.
- Graph shape: loader chain 1–3 mirrors the live-proven txt2img (job-35d529bcca); mask/composite legs are core nodes verified present on :8188 (`SetLatentNoiseMask`, `ImageToMask`, `InvertMask`, `GrowMaskWithBlur`, `ImageCompositeMasked`, `FluxGuidance`).
