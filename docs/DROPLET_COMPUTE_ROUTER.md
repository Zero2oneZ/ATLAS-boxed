# DROPLET ROUTER — lazy-loaded distributed compute over the genesis chain
*2026-08-19 · extends GENESIS_CHAIN_PROTOCOL_2026-08-19.md · Tom: "we are cooking as much compute as we can — the bigger processes (rendering, inference, embedding) get lazy-loaded, distributed by the droplet. The droplet is router."*

> **One sentence:** the droplet routes and schedules but computes nothing heavy; client devices are the GPU workers; pipeline assets (models, DAGs, bundles) are content-addressed and lazy-loaded on first need; every dispatch and result rides the genesis-chain proof.

---

## 1. The topology inversion, applied to compute

```
dumb public tier          droplet = ROUTER
                          ├─ job queue (offers, claims, results)
                          ├─ capability registry (who has what GPU/model/latency)
                          ├─ content-addressed bundle store (models, dags, wheels)
                          └─ NO sessions, NO secrets, NO plaintext payloads

trusted edge tier         clients = WORKERS
                          ├─ the GPUs (3090 Tis today, fleet later)
                          ├─ the vault (sessions, secrets — never routed)
                          ├─ local model cache (lazy-filled from the bundle store)
                          └─ executes, signs results with the chain link
```

The droplet never executes and never holds cleartext payloads — it matches
jobs to workers. This is why the genesis chain matters here: **the router is
untrusted**, so dispatch and pickup both carry continuity proofs.

## 2. What already exists (do not rebuild)

| piece | where | role in the router |
|---|---|---|
| foreign node registration + node keys | `gpu_pool/pool_store.py` (`pool_node_keys`, `is_foreign`) | worker identity at the pool level |
| claim-based job pull (NAT-safe) | `gpu_pool_server` `/api/jobs/claim` | workers pull; the router never pushes into a NAT |
| remote result return | `comfyui_worker._POOL_REMOTE` + `files_b64` | results transit the router without disk sharing |
| job-type isolation for foreign nodes | claim handler: foreign = comfyui only | the trust gradient already exists |
| VRAM budgeting | MediaLab pattern + pool VRAM columns | capability matching input |
| 45 DAGs, hash-addressable | `WORKFLOWS/nixflix/dag/` | the pipeline definitions the router hands out |

## 3. What's new

### 3a. The capability registry (router's brain)
Each worker heartbeats: `{chain_proof, gpus:[{model, vram_free}], models_cached:[cids],
pipelines:[dag_ids], latency_class, max_parallel}`. The router matches jobs to
workers by capability — a FLUX-dev job only routes to a worker whose cache has
the checkpoint CID or whose bandwidth can lazy-load it in-budget.

### 3b. Lazy loading (the "as much compute as we can" enabler)
Pipeline assets live on the droplet as **content-addressed bundles**:
```
bundles/<cid>.tar.zst   cid = sha256 of contents   (manifest.json lists files+hashes)
```
Worker pulls on first need (`GET /bundles/<cid>`), verifies every file hash,
caches locally, reports the CID in its next heartbeat. A 22B video model is
fetched once per worker ever, then it's local. The droplet's disk is the CDN;
the clients' disks are the cache. No worker needs the whole zoo.

### 3c. Pipeline parallelism across clients
A stage-lane job (txt2img → upscale → lipsync → video) is a DAG of sub-jobs.
The router can **split stages across workers**: worker A (has FLUX cached) does
the image, worker B (has the upscaler) does the 4x, worker C (has LTX) rolls
the video. Intermediate artifacts return to the router as opaque
content-addressed blobs and route onward. VRAM rule stays per-worker:
never co-schedule FLUX-dev + LTX-22B on the same card.

### 3d. Chain-authenticated dispatch
- Job offer → worker: `HMAC(HKDF(L_n,"dispatch"), job_hash)` — the worker
  refuses jobs the router can't prove continuity for.
- Result → router: signed with the worker's current link; the router ratchets.
- A popped router can spam garbage jobs but cannot impersonate a real job
  stream, and cannot read sensitive payloads (they're encrypted to the target
  worker's genesis pubkey — router sees ciphertext only).

### 3e. Result trust gradient
Media out of foreign workers is **untrusted output**: hash-recorded,
vision-model spot-checked (the `quality-score` util DAG already exists), and
watermark-able later. The router never executes, so it never vouches.

## 4. The three job classes (routing policy)

| class | examples | route rule |
|---|---|---|
| **public** | txt2img, upscale, batch-grid, social-pack | any worker, foreign OK |
| **private** | anything touching user text/assets | registered workers only, payload encrypted to worker pubkey |
| **session** | posting via frozen social sessions | **never routes** — executes only on the device that owns the session (genesis rule) |

## 5. Build order (after genesis_chain store)

1. `BACKEND/logic/compute_router/registry.py` — capability heartbeats + match
2. bundle store on the droplet + `bin/atlas_bundle {push,pull,verify}` (CID tar.zst)
3. worker lazy-loader in `comfyui_worker` (manifest-driven cache fill)
4. dispatch/result chain proofs (rides genesis_chain.store)
5. router fan-out for stage-lane DAGs (the pipeline-parallel split)
6. quality spot-check wiring (`quality-score` DAG as the router's verifier)

*The pipedream from the top of this arc — decentralized inference with pipeline
parallelism — is this document. The queue-pull pattern is already proven in
gpu_pool; the chain makes it trustworthy; lazy loading makes it cheap.*
