# character-consistent-set — "Same Character, New Scene"

**Stage lane:** idea → image → character sheet → **same character in N scenes** → lipsync → 3D/video scene

**Normie-facing name:** **Same Character, New Scene**
**One-liner:** Keep the person you already made — drop them into as many new scenes as you want, and their face stays theirs.

**UI affordance:** In the NIxFlix character tool, every approved character asset gets a **"🎬 New Scene"** button on its card (under the stage-lane output). Clicking it opens one text box — *"what's happening in this scene?"* — plus the pass chips below. Each run is one job; the lane fires it once per scene, holding seed + character block + reference constant and recording `parent_id` = the reference asset for lineage.

## How consistency is achieved (two stacked locks)

1. **Seed + description pinning** (the base lock): node 7 `seed` is minted once at character creation and frozen for the whole set; node 4's prompt carries a frozen `CHARACTER[...]` identity block — only the `SCENE[...]` part changes per render. Same string + same seed = FLUX reproduces the same person.
2. **PuLID-Flux face lock** (nodes 10–14, default on): the approved character-sheet face is loaded once and injected into the UNet via `ApplyPulidFlux`, so every scene carries the same face even across seeds, poses, and lighting. All PuLID models are installed and verified live on :8188 (pulid_flux_v0.9.1, EVA-CLIP-L, insightface antelopev2, CUDA provider).

**Seed-only mode** (first scene of a set, no reference yet): strip nodes 10–14, rewire node 7 `model → ["1",0]`. Weaker — consistency rests on seed+text alone — but needs zero inputs. This is how scene #1 gets minted; its output then becomes the reference face for scenes 2..N.

## Pass chips (user-adjustable nodes)

| Chip | Node | What the normie touches |
|---|---|---|
| Scene Prompt | 4 | the `SCENE[...]` text only — `CHARACTER[...]` is locked UI-side |
| Identity Seed | 7 | shown pinned; "re-mint character" is a deliberate, warned action |
| Canvas | 6 | width/height per scene (16-multiples) |
| Reference Face | 10 | swap the anchor image (defaults to the approved sheet) |
| Face Lock Strength | 14 | `weight` 0–2 (lower if scenes look stiff, raise if face drifts), `start_at`/`end_at`, `fusion` |

Click a chip → only that node's settings open → re-run re-renders just this scene; siblings are untouched (each scene is its own job).

## Inputs / Outputs

- **In:** reference face image (asset, frozen), character block (text, frozen), scene prompt (text, per-scene), seed (frozen), canvas size.
- **Out:** one 1024×1024 PNG per scene → `MEDIA/generated/<job_id>/`, prefix `nixflix/charset/<scene>`; each output registers `parent_id` = reference asset.

## VRAM / time (RTX 3090 Ti)

- Fast lane (schnell, 4 steps, cfg 1.0): ~18–20 GB peak (FLUX fp8-ish stack + T5 + PuLID EVA/insightface), **~5–8 s per scene** at 1024²; first run adds ~15 s one-time PuLID model load.
- HQ swap (flux-dev, 24 steps, cfg 3.5 — `__quality_swap` in the DAG): ~22 GB, **~40–60 s per scene**, visibly stronger face lock. Recommended for final/final frames.

## Failure modes

- **No face in reference** → insightface detects nothing and PuLID throws or silently no-ops. Fix: pick a reference with a clear, front-ish face; the UI should pre-warn.
- **Weight too high / all scenes identical** → lower node 14 `weight` toward 0.7 or shorten `end_at`.
- **Edited seed or CHARACTER block mid-set** → that's a new character; the lane must treat it as a fork, not an edit.
- **Tiny/occluded/non-human faces** → PuLID is human-face only; creatures/objects fall back to seed-only mode.
- **Metadata keys** — top-level `__*` keys are stripped by `comfyui_worker.py` before `/prompt` (verified 2026-08-15); any other consumer must strip them too.

*DAG: `WORKFLOWS/nixflix/dag/character-consistent-set.json` · verified models only · 2026-08-15*
