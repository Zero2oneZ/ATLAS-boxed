# digital-makeup-tryon — spec

**Stage lane:** commerce (post image/character stages — consumes a face photo, produces the sellable try-on). Lineage: `parent_id` = uploaded face asset in MEDIA/pool; output lands in `MEDIA/generated/{job_id}/` and chains onward (e.g. into lipsync / scene stages as the styled face).

**Normie name:** "Try this look on" — *See a makeup style on your own face before you buy it.*

**What it is:** img2img restyle of the buyer's selfie with FLUX dev. The makeup look is a prompt bundle (the SKU the merchant sells); the buyer's identity survives via three stacked locks — moderate denoise, canny→union-ControlNet structure hold, and PuLID-Flux face embeddings taken from the same photo.

**UI affordance:** On a style listing, button **"Try it on your face"** → selfie upload drop (MEDIA/comfyui_inputs) → result card with before/after slider. The merchant side edits the style preset (node 8 prompt + chips below) in the listing editor.

**Pass chips (user-adjustable nodes):**
| chip | node | field | range | meaning |
|---|---|---|---|---|
| input | 4 LoadImage | image | upload | buyer's face photo |
| style prompt | 8 CLIPTextEncode | text | text | the makeup look (merchant-authored; buyer sees presets, not raw prompt) |
| intensity | 17 KSampler | denoise | 0.35–0.65 | how much makeup lands; >0.65 identity drifts |
| structure lock | 11 ControlNetApplyAdvanced | strength | 0.3–0.9 | face geometry hold vs. freedom to reshape |
| identity lock | 15 ApplyPulidFlux | weight | 0.5–1.2 | face-recognition pull toward the buyer |

**Inputs:** 1 face image (jpg/png, frontal-ish, face >200px) + style preset (prompt bundle + chip values). No audio, no video.

**Outputs:** 1 PNG (~1MP, same aspect as input after 1MP normalize) — the styled try-on. `result_json.files[0]` per the :7830 worker contract.

**Estimated VRAM / time (3090 Ti, 24GB):** ~20–22GB peak (UNET fp8 12GB + T5/clip 5GB + PuLID stack ~5.5GB transient + union ControlNet 3.5GB); **~35–50s** per try-on at 28 steps / ~1MP.

**Failure modes:**
- *No face in photo* → antelopev2 raises in node 14; job fails. Fallback graph: bypass PuLID (KSampler.model ← node 1) and rely on controlnet only.
- *Face too small/blurry* → weak canny edges → structure slips; advise min face size in upload UI.
- *denoise >0.65* → identity drift even with PuLID; chip should hard-cap 0.65.
- *OOM on 24GB* → UNET is already fp8; next lever is dropping PuLID or lowering to 0.75MP (node 5).
- *Makeup bleeds to hair/background* → raise structure lock (node 11 strength), lower intensity.

**Verified on disk/API (2026-08-14):** flux-dev/flux1-dev.safetensors, flux-dev clip_l+t5xxl_fp8, flux-schnell/ae.safetensors, flux1-dev-controlnet-union.safetensors, pulid_flux_v0.9.1.safetensors, EVA02_CLIP_L_336_psz14_s6B.pt, insightface antelopev2; nodes ApplyPulidFlux/PulidFlux*Loader/CannyEdgePreprocessor/ControlNetApplyAdvanced/FluxGuidance all live in :8188 object_info.
