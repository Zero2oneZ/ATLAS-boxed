# camera_primitive — reusable camera input/output primitive

*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-28*

## One sentence

**A single primitive that captures camera input (photo, video, stream, depth, screen) and routes frames to any ATLAS consumer as content-addressed L0 pixel layers.**

## Files

| File | Purpose |
|------|---------|
| `primitive.py` | Core: sessions, frame ingestion, blob storage, DCC claims, semantic manifest builder |
| `server.py` | HTTP API on `:7823` |
| `client.js` | Browser client wrapping `getUserMedia` + canvas → POST frames |
| `CLAUDE.md` | This file |

## Ports / routes

- Port `:7823`
- `POST /api/camera/start` — start session `{kind, owner, consumer, meta}`
- `POST /api/camera/{id}/frame` — ingest base64 JPEG frame
- `POST /api/camera/{id}/stop` — stop session
- `GET /api/camera/{id}` — session status
- `GET /api/camera/{id}/manifest` — semantic layer manifest (L0/L1/L2)
- `GET /api/camera/{id}/frame/{seq}` — fetch raw frame blob
- `GET /api/camera/list` — list sessions

## Design

- **Reusable by any consumer.** `consumer` field scopes the session: `lyv/archviz`, `homerender3d/streamer`, `twitch/model`, `lennox/inspection`, etc.
- **Content-addressed.** Every frame blob is stored by SHA-256 CID.
- **DCC-aware.** Posts `state_change` and `checkpoint` claims as `agent:camera_primitive`.
- **Semantic-layer native.** `build_manifest()` emits L0 pixel + L1 depth layers for the SVG pipeline.

## Agent

DCC agent: `agent:camera_primitive` · jurisdiction `atlas/primitive/camera`.

## Consumers

- `agent:archviz_consumer` — first consumer, archviz listing capture
- `agent:homerender3d` — model streamer / virtual tour
- future: `agent:lennox_insurance` — property inspections
