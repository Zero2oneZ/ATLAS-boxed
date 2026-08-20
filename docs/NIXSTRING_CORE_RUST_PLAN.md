# NIXSTRING-CORE — the Rust core plan (post full-app scan)
*2026-08-19 · scan: 57 logic modules, 33 fleet services, 30.8k-line app.jsx, ~30 web surfaces, 189-crate gently workspace*

> **The scan's headline: we do not write a Rust core. We COMPOSE one.** Every
> primitive the sovereign client needs already exists as a tested crate in the
> gently workspace. `nixstring-core` is a thin composition + binding layer over
> them — not a new crypto stack.

---

## 1. What the full-app scan says must be in the core

The trust-critical, must-run-on-every-client set:

| need | serves |
|---|---|
| secrets vault (append-only JSONL, AES-GCM, AAD slots) | sessions, API keys, the artifact salt |
| genesis chain (ratchet links, HMAC continuity proofs) | droplet↔client auth, update gating |
| session freeze/thaw | the social stack (frozen cookies → browser process) |
| artifact mint/plug/verify | the pluggable SVG layer |
| state.bb fold | the OPEN client as hashed state machine |
| journal format = the JSONL contract | Python fleet ↔ Rust core compat |

Explicitly NOT in the core (stays server/Python): the 33-service fleet, ollama
callers, ComfyUI runners, DCC client, media pipelines. Those are the *router
side*. The core is the *client side*.

## 2. The composition map (what already exists)

| core need | existing crate | what it already implements |
|---|---|---|
| chain ratchet | `buster-browser/src/beacon/chain.rs` | BootChain: SHA256(master‖prev‖ts) links, 0600 secret, NDJSON append |
| XOR key split | `telos-key-rotation` | BTC-rooted HKDF master → per-epoch Ed25519, XOR Lock/Key split, **apoptosis** (old keys mathematically orphaned) |
| OPEN state machine | `gently-session` | **Open-Window Commit** — null-addressed deltas while open, ONE chain extension on unplug, k-anonymity. This IS Tom's "client side is OPEN" |
| append-only DAG | `mini-chain` | content-addressed blocks, sealed main (MainWriter token), fork = a block kind |
| vault crypto | `telos-blind-vault` | AEAD at rest, master commitment (proves set exists, reveals none), TripBond-nonced ephemeral session keys |
| identity | `telos-identity` | Individual Identity Chains — "the user IS their chain", XOR-split auth (server Lock + client Key) |
| content addressing | `gently-crystal` | BLAKE3 crystal_hash + pin.cid — semantic + structural integrity |
| ledger anchors | `telos-chains` | Sui/Solana/EVM adapters + Shamir-share contract backends (telos-shard-vault) |
| rotation/backup | `manifold_vault` | key/plug/rotation/backup modules — the recovery-kit skeleton |

The genesis protocol I spec'd from the tau scan is — functionally — a
re-derivation of what these crates already do. The honest move is composition.

## 3. The crate

```
gently/crates/nixstring-core/
├── src/lib.rs          — facade: Vault, Chain, Session, Artifact types
├── src/journal.rs      — the JSONL contract (split("\n"), quarantine, fold)
├── src/bindings/       — UniFFI defs (Swift/Kotlin) + wasm-bindgen feature
└── tests/roundtrip.rs  — THE contract test: Python-written journal parses in
                          Rust and vice versa (byte-identical folds)
```

**Facade over four crates:** `telos-blind-vault` (crypto), `beacon/chain.rs`
ported into a `chain` module (or extracted to its own crate),
`gently-session` (open windows), `mini-chain` (the DAG). `nixstring-core`
owns the *journal format* and the *bindings* — everything else is re-export.

### Binding strategy per platform
| target | binding |
|---|---|
| desktop (Electron sidecar) | native dylib, called from the Python fleet + node |
| Android | UniFFI → Kotlin; master key in Android Keystore |
| iOS | UniFFI → Swift; master key in Secure Enclave |
| web (degraded tier) | wasm-bindgen — WASM vault, in-browser keys |

### The journal is the compat contract
`secrets.jsonl` (from brick 2, Python) is the format of record. The Rust
`journal.rs` must fold a Python-written journal **byte-identically** — the
roundtrip test is the gate. Same for chain links (canonical JSON = sorted keys,
no spaces — `genesis_chain/store.py::_canonical`).

## 4. Where it lives

**`ATLAS/CORE/nixstring-core/`** (committed there 2026-08-19). The boundary
doctrine: gently = substrate (product-blind primitives), ATLAS = platform
(routing/orchestration/factory), nixstring = product. The core's *dependencies*
are gently crates (reached by path through `INFRA/gently`); the *composition*
answers to the product, so the crate lives in ATLAS. (It was briefly committed
to the gently workspace and reverted — gently never names a product.)

The Python reference implementations stay in `BACKEND/logic/` as the
fleet-side ports.

## 5. Build order

1. `nixstring-core` skeleton + `journal.rs` + the Python↔Rust roundtrip test
   (the contract gate — do this FIRST)
2. `chain` module: port `beacon/chain.rs` ratchet + `genesis_chain` HMAC proofs
3. `vault` module: facade over telos-blind-vault, AAD slot binding
4. `session` module: facade over gently-session open windows (freeze/thaw)
5. UniFFI defs + Android binding (keystore) — iOS after
6. WASM build for the web tier
7. Wire: Electron sidecar loads the dylib; the 33-service fleet keeps Python
   (the services are router-side, they don't need the port)

## 6. The honest risks

- **Two implementations of one format** (Python fleet + Rust core) drift unless
  the roundtrip test runs in CI. That test is non-negotiable.
- gently crates have their own dep trees (gently-runtime, bb-runtime-adapter);
  the facade must not let those leak into the mobile bindings (feature-gate).
- WASM + Secure Enclave differ on key custody (browser keys are softer) —
  the degraded tier is documented as such.

*The scan's real finding: the core was never the hard part — it exists. The
hard part is the discipline of one journal format across two languages, and
the bindings. Both are testable, so both are cheap.*
