# texture-gen — NIxFlix workflow spec

- **Stage lane position:** `3d` (idea → image → character sheet → lipsync → **3D/video scene**). The material skin for the 3D leg: dresses Trellis2-GGUF meshes, archviz surfaces, and video-scene props. Consumes a text idea; emits a 6-map PBR set registered as one material asset with `parent_id` = the idea/prompt asset.
- **Normie name:** **Material Maker** — "Describe a surface, get the full texture set a 3D mesh can wear."
- **UI affordance:** `🧱 Material` button in the 3D stage lane; output card shows the albedo with a map-switcher strip (albedo/normal/height/roughness/ao/metallic), pass chips underneath.
- **DAG:** `WORKFLOWS/nixflix/dag/texture-gen.json` (ComfyUI API format; comfyui_worker strips `__*` metadata keys before `/prompt` — verified convention).

## What it does

One FLUX-dev (fp8) txt2img pass renders a **flat-lit, top-down albedo** (the
"no shadows / no specular / uniform diffuse" suffix on node 4 is load-bearing —
baked-in lighting poisons every derived map). All five other maps derive **from
that same decoded image**, so the set is pixel-aligned by construction — no
cross-map drift, the #1 PBR requirement. DSINE estimates the normal map,
DepthAnythingV2 estimates height (relative depth), roughness = invert + light
blur of height (cavity-driven heuristic), AO = heavy blur of height (crevice
occlusion), metallic = flat black dielectric constant.

## Inputs

| input | kind | lands on |
|---|---|---|
| `material_prompt` | text | node `4` text at the `{MATERIAL}` splice point — keep the flat-light suffix |

## Pass chips (user-adjustable nodes)

| chip | node.field | range | default |
|---|---|---|---|
| material | `4.text` | free text | `{MATERIAL}` + suffix |
| negative | `5.text` | free text | shadow, specular, … |
| resolution | `6.width/height` | mult. of 16 | 1024² (GUI must also patch `20.width/height`) |
| sampler | `7.seed/steps/cfg` | 8–28 steps, cfg 1–7 | 20 / 3.5 |
| quality | `1.unet_name+weight_dtype` | dev-fp8 / schnell-fast | dev-fp8 (schnell → steps 4, cfg 1.0) |
| normal-detail | `10.iterations/fov/resolution` | 1–20 iters | 5 / 60° / 1024 |
| height-source | `12.ckpt_name` | vitl / vitb / vits | vitl |
| roughness-feel | `16.blur_radius/sigma` | 1–31 | 2 / 1.5 |
| ao-softness | `18.blur_radius/sigma` | 1–31 | 6 / 3.0 |

Chip tweaks re-run only downstream: editing roughness/AO chips skips sampling
entirely (~2–5s); material/seed chips cost a full pass.

## Outputs

Six PNGs via `SaveImage` → worker collects all to `MEDIA/generated/{job_id}/`,
`result_json.files[]` carries the set; GUI groups as one material asset:
`albedo`, `normal`, `height`, `roughness`, `ao`, `metallic` (1024²).

## VRAM / time (3090 Ti, 24GB)

- Weights: dev-fp8 11.4GB + T5-fp8 4.9GB + clip_l 0.25GB + VAE 0.35GB; DSINE
  ~1GB and DepthAnything-vitl ~2.5GB transient after sampling frees VRAM.
  Peak ≈ **17–20GB**. Never co-schedule with the LTX 22B resident.
- **First-ever run blocks minutes** — nodes 10/12 auto-download ~1.6GB of
  checkpoints (dsine.pt + depth_anything_v2_vitl.pth) from HuggingFace into
  `comfyui_controlnet_aux/ckpts` (HF reachable, verified). Warm runs: cold-load
  ~90–120s, steady-state **~45–60s** for all six maps; schnell draft ~15–20s.

## Failure modes

1. **First-run stall** — checkpoint download above; pre-place the two files in
   `comfyui_controlnet_aux/ckpts/` to make it offline-clean.
2. **OOM** — flipping node 1 to `default` dtype loads dev bf16 at 23.8GB; fp8 is
   load-bearing with two preprocessors queued.
3. **Near-seamless only** — prompt enforces tileability, FLUX has no tiling
   padding; faint seams under repeat are expected. Upgrade path: `HyperTile`
   node (installed, core) patched between nodes 1→7 — untested on FLUX here.
4. **Heuristic maps** — roughness/AO derive from estimated depth, not measured
   BRDF; glossy/metallic materials need manual chip edits (metallic is a flat
   constant — raise `20.color` toward mid-gray for metals).
5. **Resolution chip drift** — node 6 change does not propagate to metallic
   node 20; the GUI patcher must set both or the set ships mismatched sizes.
6. **Relative height** — DepthAnythingV2 is monotonic, not metric; fine for
   bump/displacement, not for measured relief.
