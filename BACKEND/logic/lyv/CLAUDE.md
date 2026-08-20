# BACKEND/logic/lyv — Lyv Realty / ARCHVIZ hub

Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-27

## One sentence

SQLite-backed property/listing hub with assessor parcel intelligence and blueprint/floor-plan records, exposed over plain HTTP on `:7812`.

## Files

| File | Purpose |
|------|---------|
| `server.py` | HTTP entrypoint, default port `7812` |
| `property_store.py` | SQLite schema + CRUD |
| `intake_pipeline.py` | Customer question/action intake DAG |
| `onboarding_pipeline.py` | User signup/onboarding workflow |
| `context_compiler.py` | XML context compiler for cross-chat targeting |
| `orch_client.py` | Notify orchestrator of state changes |
| `dcc_bridge.py` | Post runtime DCC claims for intake/onboarding pipelines |

## Run

```bash
./launch lyv        # background via launch gateway
# or
python3 /data/Projects/ATLAS/BACKEND/logic/lyv/server.py --port 7812
```

## Data model

Tables in `stores/lyv.sqlite`:

- `lyv_properties` — listing records, now with `loc_id` join key to assessor parcels
- `lyv_property_media` — photos, thumbs, glb, usdz, splat, video
- `lyv_leads` — inbound lead capture
- `lyv_capture_jobs` — 3D capture/render queue
- `lyv_towns` — MA municipality registry (MassGIS `muni_id`)
- `lyv_assessor_parcels` — parcel intelligence keyed by `loc_id` (R0 crystal seed)
- `lyv_blueprints` — floor plans / site plans / elevations linked to property `slug`
- `lyv_insurance_canary` — home-insurance cross-sell signals from listing price + query

## API surface

### Properties
- `GET  /lyv/api/properties?q=&city=&status=&min_price=&max_price=&beds=&baths=&loc_id=&limit=&offset=`
- `POST /lyv/api/properties`
- `GET  /lyv/api/properties/{slug}`
- `PATCH /lyv/api/properties/{slug}`
- `DELETE /lyv/api/properties/{slug}`
- `GET  /lyv/api/facets`

Property detail includes linked `media[]`, `blueprints[]`, and `assessor_parcel` if `loc_id` is set.

### Media
- `POST /lyv/api/properties/{slug}/media`
- `GET  /lyv/api/properties/{slug}/media`
- `DELETE /lyv/api/media/{id}`

### Leads
- `GET  /lyv/api/leads?status=&slug=`
- `POST /lyv/api/leads`
- `PATCH /lyv/api/leads/{id}`

### Capture jobs
- `POST /lyv/api/capture`
- `GET  /lyv/api/capture/{id}`

### Assessor / parcel intelligence
- `GET  /lyv/api/assessor/towns?q=&county=&state=&limit=`
- `GET  /lyv/api/assessor/parcels?q=&city=&zip=&muni_id=&min_sqft=&max_sqft=&beds=&is_residential=&lat=&lon=&radius_mi=`
- `GET  /lyv/api/assessor/parcels/{loc_id}`
- `POST /lyv/api/assessor/parcels`
- `POST /lyv/api/assessor/seed` — idempotently re-seed MA towns + synthetic parcels

### Blueprints / floor plans
- `GET  /lyv/api/properties/{slug}/blueprints`
- `POST /lyv/api/properties/{slug}/blueprints`
- `GET  /lyv/api/blueprints?id={id}`
- `PATCH /lyv/api/blueprints/{id}`
- `DELETE /lyv/api/blueprints/{id}`

### Insurance canary (home-insurance cross-sell)
- `GET  /lyv/api/insurance-canary?status=&slug=&account_owner_email=` — list signals
- `GET  /lyv/api/insurance-canary/{id}` — get one signal
- `POST /lyv/api/insurance-canary` — create from query/listing_price
- `POST /lyv/api/properties/{slug}/insurance-canary` — create from property + query
- `PATCH /lyv/api/insurance-canary/{id}` — update status (`pending` → `offered` → `bound`)

The canary computes an instant HO3 offer: replacement cost, premium estimate, account-owner discount, and coverage limits. It emits an `insurance_canary` orchestrator state change for the Lennox hub to pick up.

### Dashboard / context
- `GET  /lyv/api/agent/dashboard?agent_email=`
- `POST /lyv/api/context`

### Customer intake DAG pipeline
- `POST /lyv/api/intake` — run intake through prediction DAG
- `GET  /lyv/api/intake?account_owner_email=&status=&intent=&limit=`
- `GET  /lyv/api/intake/{session_id}`
- `POST /lyv/api/intake/{session_id}/feedback`
- `POST /lyv/api/intake/{session_id}/replay`

### User onboarding workflow
- `POST /lyv/api/onboarding` — create user, verify identity, collect profile, select interests, provision tenant, grant hub access, welcome
- `GET  /lyv/api/onboarding` — list onboarded profiles
- `GET  /lyv/api/onboarding/{session_id}` — get one profile
- `POST /lyv/api/onboarding/{session_id}/replay` — lateral replay with custom step list

Onboarding DAG steps (source='onboarding' in `lyv_intake_sessions`):
1. `signup` — mint session from email/phone/welcome message
2. `verify_identity` — extract and validate email, phone, display name
3. `collect_profile` — build profile (role, timezone, language)
4. `select_interests` — capture interests (buy, sell, insure, rent, build, invest)
5. `provision_tenant` — generate tenant_id from email
6. `grant_hub_access` — assign hub roles/scopes from interests
7. `welcome` — generate welcome payload + first action
8. `log` — persist to `lyv_onboarding_profiles`

Data-train bounds:
- **Minimum**: 6 steps — `signup → verify_identity → collect_profile → select_interests → provision_tenant → log`
- **Maximum**: 8 steps — full chain

Default hub access map:
- `buy/sell/rent/invest` → `lyv` hub (customer)
- `insure` → `lennox` hub (insurance_canary)
- `buy/sell` → `homerender3d` hub (viewer)

Pipeline steps (all reversible via `transform_log`):
1. `intake` — capture raw question/action
2. `parse` — extract entities (price, beds, baths, location, intent guess)
3. `validate` — signal sufficiency check
4. `enrich` — lookup properties, assessor parcels, insurance canary
5. `feature_engineer` — build prediction features
6. `predict` — score intent distribution
7. `explain` — human-readable prediction summary
8. `branch` — map intent to business lane
9. `act` — generate response/offer/next steps
10. `log` — persist final session
11. `feedback` — capture outcome for retraining
12. `retrain_trigger` — queue model update (stub)

Data-train bounds:
- **Minimum**: `intake → parse → enrich → predict → branch → act → log` (7 steps)
- **Maximum**: all 12 steps

## API process registry

`BACKEND/registry/api_process_registry.json` scopes the lyv hub + intake pipeline + onboarding pipeline with DCC, endpoints, and data-train bounds. It is the canonical contract for routing customer signup, questions/actions, prediction, and cross-sell.

## Seed data

Run from ATLAS root:

```bash
bin/lyv_seed
```

This drops Wakefield sample listings, a synthetic Wakefield assessor parcel, and a sample floor-plan blueprint.

## Proxy registration

`lyv_hub` is registered in `BACKEND/registry/proxy_matrix_registry.json` under the paths:
`/lyv`, `/api/lyv`, `/archviz`, `/api/archviz`, `/capture`, `/listing` → `http://127.0.0.1:7812`.

Start the proxy:

```bash
./launch proxy
```

Then route through the proxy:

```bash
curl -s http://127.0.0.1:7800/lyv/api/health
```

## Notes

- Assessor data is synthetic seed for development. Production path is to wire `assessor_ingest.py` from the lyv-realty-ai project when it is online.
- Blueprint `room_layout` is stored as JSON and surfaced as a structured object in API responses.
- Insurance canary is a local estimator. Real bind should call the Lennox/EZLynx rating engine; the canary's job is to capture the signal and emit it.
- Intake pipeline is deterministic and reversible: every step records `input_hash`/`output_hash` so sessions can be replayed laterally with new data or a new model.
- Onboarding workflow provisions a tenant_id and grants hub access (lyv/lennox/homerender3d) based on declared interests.
- DCC scopes `lyv_hub_intake_pipeline` and `lyv_hub_onboarding_pipeline` are claimed before editing shared artifacts; `BACKEND/registry/api_process_registry.json` is the canonical API-process contract.
- Runtime DCC: `intake_pipeline.py` posts `intent` (after `predict`) and `checkpoint` (after completion) as agent `lyv_hub_intake_pipeline`. `onboarding_pipeline.py` posts `intent` at `signup` and `checkpoint` at completion as agent `lyv_hub_onboarding_pipeline`. `dcc_bridge.py` auto-registers the agent on first claim via `bin/dcc register`.
- The schema is idempotent; `init_schema()` runs on every server start.
