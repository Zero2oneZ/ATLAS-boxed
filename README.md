# ATLAS — the boxed platform

**The sovereign-client creator platform, as a monorepo you can clone and run.**

Create with AI. Sell what you make. Your sessions, secrets, and proof of
authorship never leave the device. Devs clone this, build on it, and launch
their own economies on top — every one anchored to the genesis in `GENESIS`.

## What's in the box

| dir | what it is |
|---|---|
| `BACKEND/` | all logic + db + API (fleet of services, the trust spine) |
| `CORE/nixstring-core/` | the Rust sovereign-client core (vault, genesis chain, journal contract) |
| `_NIXSTRING_BROWSER/` | the browser shell (Electron) + GUI backend |
| `web/` | the main app (`app.jsx`) + surfaces |
| `FRONTEND/` | platform surfaces |
| `HUBS/` | tenant apps |
| `WORKFLOWS/` | the media/automation workflow DAGs |
| `DOCS/` + `docs/` | the doctrine — the specs are the product |
| `bin/` | the tooling (fleet, dcc, exports) |
| `ARENA/` | the brain shell + recursive proxy |

## The architecture in one line

```
client = hashed state machine (OPEN)  →  per-device lanes off genesis
  →  droplet = ledger + router (no secrets)  →  chain proofs gate every mutation
```

## The doctrine (read these — the docs are the spec)

The stack, in dependency order: genesis chain → secrets vault → state.bb →
droplet router → pluggable artifacts → novelty engine → governance frame →
cage×tau harness → public docs engine → the hash router. All in `DOCS/atlas/`.

The legal layer (Wyoming series LLC, operating-agreement clauses, deflection
architecture, ToS + data creed, data-access economy) is in `docs/`.

## Status

Early and real. The trust spine (genesis chain, secrets vault, novelty engine,
artifact store, docs engine) is built and test-green. The studio GUI and the
bazaar are in active development.

## License

Apache 2.0 — see `LICENSE`.

*Boxed by `bin/atlas_export_boxed`. Every copy carries `GENESIS` — the pin back
to the root it mines from.*
