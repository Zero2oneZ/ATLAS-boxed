# lipsync-map — NIxFlix workflow spec

- **Stage lane position:** `lipsync` — fourth stop on the normie lane: `idea → image → character sheet → **lipsync** → 3D/video`. Consumes the character-sheet portrait; its 9 mouth-shape frames + phoneme→viseme table are the reference layer the `talking-avatar` job (LTX-2.3 audio-driven video) and any 2D rig draw on.
- **Normie-facing name:** **Mouth Shape Sheet** — *"The nine mouth positions your character needs to talk — same face, locked identity, every sound of English mapped."*
- **UI affordance:** a 👄 **Mouth Sheet** button on any character asset card. Runs as one job; the lane shows a 3×3 grid child asset with `parent_id` = the source portrait, plus 9 individually-addressable viseme children keyed by viseme id (`01_REST…09_OO`).
- **Lineage:** input portrait is the parent; each viseme frame is its own child so a single mouth shape can be re-minted without redoing the sheet. `viseme_map.json` (persisted by the stage runner from the DAG's `__viseme_map` metadata) is the phoneme-sidecar child.

## The map (shipped inside the DAG as `__viseme_map`)

Simplified 9-viseme set with full ARPAbet coverage: **REST** (silence) · **MBP** (M/B/P) · **FV** (F/V) · **TH** (TH/DH) · **LDN** (default consonant: L D T N S Z CH JH SH ZH G K NG HH…) · **AH** (AA/AE/AH/AX/AY/AW) · **EH** (EH/EY/ER + folded IY/IH) · **OH** (AO/OW/OY) · **OO** (UW/UH/W). Merge note in the DAG: split `EE` out as a 10th frame if a rig needs a dedicated smile-viseme.

## Pass chips (user-adjustable nodes)

| Chip | Node(s) / field | Default | Notes |
|------|-----------------|---------|-------|
| Reference face | `4` LoadImage.image | staged upload | must be staged into ComfyUI `input/` first |
| Identity strength | `8` ApplyPulidFlux.weight | 1.0 | 1.2 if drifting; 0.7 if face looks pasted-on |
| Seed | `20–28` KSampler.seed | 777777 | identical across all nine — the coherence trick |
| Quality | `20–28` KSampler.steps | 4 | 8 for subtle shapes — TH tongue and FV teeth-on-lip wash out first |
| 9× viseme prompts | `10–18` CLIPTextEncode.text | baked copy | one chip per viseme; shared framing prefix holds lighting/pose |
| Mouth guard | `9` CLIPTextEncode.text (negative) | baked | keeps teeth/lips from deforming — the named failure of this sheet |
| Phoneme grouping | `__viseme_map` metadata | 9-way split | data chip, not a node — edit groupings, runner re-emits `viseme_map.json` |
| VRAM saver | `1` UNETLoader.weight_dtype | default | `fp8_e4m3fn` if OOM |

## Inputs

- **image** (required): one clear, front-facing portrait — output of the `character sheet` stage, or any upload via `MEDIA/comfyui_inputs` → copied into ComfyUI's `input/` dir.
- **text** (optional): per-viseme prompt overrides + negative-prompt override.
- **map** (optional): alternate phoneme→viseme grouping JSON (e.g., a 10-cell set, or a non-English phoneme inventory).

## Outputs

- `nixflix/viseme_map/01_REST … 09_OO` — nine 1024×1024 PNGs (individually re-runnable, keyed by viseme id for rig substitution).
- `nixflix/viseme_map/_grid` — one 3088×3088 contact-sheet PNG (3×3, 8px padding), the asset card thumbnail.
- `viseme_map.json` — the phoneme→viseme table with per-viseme output pointers (written by the stage runner, not by ComfyUI).

## Mechanism (why identity + coherence hold)

PuLID-Flux conditions the FLUX model itself on the reference face (InsightFace antelopev2 → EVA-CLIP embedding), so all nine samplers inherit the same face; one fixed seed + one shared framing prefix across all nine keeps pose/lighting identical while only the mouth clause varies; a mouth-specific negative prompt suppresses the classic teeth/deformation artifacts. All node packs and models validated against live `:8188` `/object_info` (56/56 nodes, 2026-08-16; independently re-verified 2026-08-17 — 15/15 unique classes OK, `ApplyPulidFlux` field names match the installed Enhanced pack exactly, `pulid_flux_v0.9.1.safetensors` is the loader's only offered file and EVA02/antelopev2 are on disk, and the placeholder input `1810822dc0bd3233feeaf0c37f4039cc.jpg` exists in `input/` — the DAG is smoke-submittable as-is).

## Estimated cost (3090 Ti, 24GB)

- **VRAM peak:** ~20–21 GB (schnell bf16 ≈ 12 GB + T5-fp8 ≈ 5 GB + PuLID/EVA/InsightFace ≈ 2.3 GB + activations). Tight but fits; fp8 UNET chip drops it to ~14 GB. Never co-schedule with the LTX 22B video model resident.
- **Time:** cold ≈ 2–3 min (model load + face analysis); warm ≈ 80–110 s total (9 × ~6 s sampling + 9 decodes + grid).

## Failure modes

1. **No face detected** (profile, heavy stylization, non-human) → InsightFace/PuLID errors, job fails. Fix: front-facing portrait; for non-human characters bypass PuLID (wire node `1` straight to samplers `20–28`) and lean on prompt + seed only — weaker lock.
2. **Subtle shapes collapse at 4 steps** (TH/FV look like REST) → bump steps chip to 8; still soft → flux-dev variant (add `FluxGuidance`, ~20 steps, ~5–7 min).
3. **Identity drift between cells** → raise identity-strength chip; keep seed fixed; check the negative chip wasn't cleared.
4. **Missing input file** → LoadImage validates against `input/` at submit time; GUI must copy the parent asset there first, else `/prompt` 400s.
5. **`ImageGrid` is a KJNodes pack node** (present, not core). If the pack disappears, replace nodes `50–58` with an `EmptyImage`(3088×3088) + chained `ImageCompositeMasked` paste chain — core-only fallback.
6. **The map is metadata, not pixels** — ComfyUI emits PNGs only. The stage runner must persist `__viseme_map` → `viseme_map.json` into the output dir; the dunder-strip patch already keeps it out of `/prompt`.
7. **Not audio-driven** — this graph maps phonemes to mouth *references*; it does not extract phonemes from audio or animate. Audio→phoneme alignment needs a forced aligner (wav2vec2-class) in the stage runner — named gap, not a ComfyUI node. Real-time audio-driven mouths are the sibling `talking-avatar` workflow (LTX-2.3 a2v).
8. **OOM** with other GPUs/models resident → fp8 chip; the graph has no batching so per-image memory stays flat.
