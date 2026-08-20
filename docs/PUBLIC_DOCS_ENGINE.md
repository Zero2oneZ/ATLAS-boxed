# THE PUBLIC DOCS ENGINE — human-readable front, .bb-hash back
*2026-08-19 · Tom: "the frontend nixstring.com website has the human-readable code public while the inside is basically .bb hash that's constantly swapped from our client security architecture. Should we use workflows?"*

---

## The one idea

**Every public docs page is two layers:**
- **the face** — human-readable HTML/prose a visitor reads (the rendered doc)
- **the back** — the .bb content-addressed truth the face was rendered from, hashed, chained, and **swapped by the client security architecture** whenever the source moves

The public never sees the .bb. The .bb is the proof of what they're seeing. When the system changes, the workflow regenerates the .bb, re-hashes, re-chains, and the public face swaps — atomically, with a chain proof that the new face came from the new truth.

## Why workflows: yes

The regeneration IS a workflow — a .bb program, not a cron:

```
docs_regen.bb =
  watch(sources)                      # the live stores, chains, registry
  → detect_drift(source_hash != doc's last source_hash)   # the cage's trick
  → re-emit(.bb → human-readable)      # bb-emit renders the face
  → hash + chain the new .bb           # genesis lane, per the security arch
  → swap the public face atomically    # the droplet serves the new face
```

A workflow (not a script) because it's multi-stage, event-driven, and each stage is a hashable step — the regeneration itself lands on the chain. **The docs proving the system are themselves proven by the system.**

## The architecture

```
SOURCES (the live truth)              THE ENGINE (.bb workflow)          PUBLIC FACE
─────────────────────────             ─────────────────────────          ──────────────
genesis_chain.sqlite        ┐         watch + detect_drift
secrets slots (metadata)    │            │
novelty corpus              │            ▼
fleet manifest / registry   ├── .bb   emit face (bb-emit → HTML)    →   nixstring.com/docs/*
DCC claims                  │  hash      │
workflow DAGs (45)          │  chain     ▼
atlas_arch entities         ┘         swap on chain proof
                                            │
                                     each face carries its .bb cid
                                     in a header comment + a verify endpoint
```

- **Sources** are read live — the docs are a *view* over the running system, never a hand-written snapshot.
- **The .bb is the canonical content**; the HTML face is a rendering of it. Same content → same cid → no swap. Changed content → new cid → new chain link → atomic face swap.
- **Chain-gated publish**: the new face only goes live with a continuity proof (the droplet proposes, the client architecture verifies — per the genesis protocol). Nothing publishes that didn't come from the real system.

## "Constantly swapped from our client security architecture"

The security layer owns the swap:
1. A source changes (new module lands, a workflow ships, the chain grows).
2. The workflow detects the drift (source hash ≠ the doc's recorded hash — the cage docs-circle trick).
3. The .bb regenerates; the genesis chain ratchets; the new face's cid is computed.
4. The publish is a chain-signed event; the droplet mirrors it; the public face swaps.
5. Every served page can be verified: `GET /docs/<slug>/proof` → the cid + the chain link proving this face came from that .bb.

## What this is NOT

- Not a static site generator (those render from files; this renders from *live system state* through a hash-verified .bb).
- Not the droplet holding the truth (the droplet serves faces; the truth — the .bb + chain — lives client-side, per the sovereign architecture).
- Not hand-editable public docs (the face is read-only output; you change the system, the doc follows).

## Reuse map (already built)

| piece | from |
|---|---|
| drift detection by source hash | cage `ptc/docs.py` (docs circle) |
| doc = DB view | ATLAS `bin/atlas_arch overview` |
| the .bb content form | gently `.bb` doctrine + bb-emit |
| the chain + proofs | `genesis_chain/store.py` (built, tested) |
| the publish gate | genesis continuity proofs + token_gate |
| the workflow runner | the .bb / cascade runtime |

## Build order

1. `BACKEND/logic/docs_engine/` — watch/detect/emit/swap as a .bb workflow
2. the face templates (bb-emit → HTML, one per doc type)
3. the proof endpoint (`/docs/<slug>/proof`) on the public server
4. wire to nixstring.com (droplet serves faces, client signs)

*The public reads prose. The chain holds the truth. The swap is the proof.*
