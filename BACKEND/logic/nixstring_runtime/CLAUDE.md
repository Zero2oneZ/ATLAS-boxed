# nixstring_runtime — profile-driven chain runtime

*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-28*

## One sentence

**nixstring is a mixing runtime: users pass an array of profiles, and the runtime composes capability chains following the APP_SHELL bucket→chain→post→share model.**

## Files

| File | Purpose |
|------|---------|
| `runtime.py` | Core composition engine: profiles → manifest |
| `server.py` | HTTP API on `:7824` |
| `CLAUDE.md` | This file |

## Ports / routes

- Port `:7824`
- `POST /api/runtime/compose` — compose profiles into a manifest (or pass `prefab_id`)
- `GET /api/runtime/composition/{id}` — fetch a composition
- `GET /api/runtime/list` — list compositions
- `POST /api/runtime/profile` — save a profile
- `GET /api/runtime/profiles` — list prefab profiles
- `GET /api/runtime/pick?hostname=...&path=...` — auto-pick prefab from client context
- `GET /api/runtime/client_profile.js` — browser primitive for swipable prefab onboarding
- `GET /health`

## Profile kinds

- `user` — identity, preferences, audience
- `tenant` — e.g. `homerender3d.com`, `lennoxrisk.com`, `nixstring.com`
- `capability` — tools this composition may invoke
- `chain` — pre-built chain template

## App shell model

Every composition emits a manifest with:

```
buckets  → small-grid advertisement mediums (camera, archviz, blueprint, form, etc.)
chain    → ordered steps using buckets
post     → the double-length shareable card
share    → slug + networks
```

## Agents

- `agent:profile_runtime` — governs `nixstring.com/runtime`
- `agent:archviz_consumer` — first consumer, uses runtime + camera_primitive

## Example

```json
POST /api/runtime/compose
{
  "owner": "realtor@homerender3d.com",
  "profiles": [
    {"profile_id": "homerender3d", "kind": "tenant"},
    {"profile_id": "realtor-pro", "kind": "user", "data": {"audience": ["buyers", "contractors"]}},
    {"profile_id": "can-capture", "kind": "capability", "data": {"tools": ["camera_primitive", "doc_pipeline"]}}
  ]
}
```
