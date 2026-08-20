# ATLAS droplet ops_events schema

**Owner:** Tom Lee (Zero2oneZ) · IP Confidential  
**Database:** `ops_events` Postgres on DigitalOcean droplet `159.89.181.146`  
**Purpose:** canonical source of truth for proxy_matrix routing, tenant hubs, branded slugs, ARCHVIZ listings, and Lennox insurance intake.

## Files

| File | Purpose |
|------|---------|
| `000_proxy_matrix_schema.sql` | Postgres schema: proxy_matrix + tenant hubs + listings + intake + products |
| `001_agentic_handoff_schema.sql` | Postgres schema: architecture_change_log + nixi_job_queue + session_presence |
| `seed.json` | JSON mirror of seed data (hubs, backends, domains) |
| `deploy_schema.py` | Apply schema to droplet DB via `DATABASE_URL` |
| `validate_schema.py` | Local structural validation across both SQL files |
| `sync_registry_to_db.py` | Push `r0/proxy_matrix_registry.json` into `ops_events` tables |
| `bin/agentic_change_router` | Classify changes → `cc` / `mm` / `nixi` + log to architecture_change_log |
| `docs/AGENTIC_HANDOFF_PROTOCOL_2026-07-27.md` | Human-readable protocol for Claude DEV ↔ Nixi handoff |

## Product topology (load-bearing)

| Domain | Role | Hub |
|--------|------|-----|
| `nixstring.com` | Universal signup + profile + slug management portal | `nixstring` |
| `zNix` | Downloaded chameleon dashboard app | `zNix` (local) |
| `3xonnel.com` | B2B insurance marketplace — workflows + products sold to agencies | `3xonnel` |
| `lennoxrisk.com` | Lennox Insurance Group parent doghouse (private, placeholder) | `lennox` |
| `homerender3d.com` | Realtor toolkit + ARCHVIZ distribution surface | `homerender3d` |
| `trollz.fun` | Trollz product landing | `trollz` |
| `zero2onez.io` | ATLAS master showcase + public landing | `zero2onez` |

Doctrine:
- All **profiles and slugs** live at `nixstring.com`.
- `homerender3d.com/{slug}` is what realtors pass around; it renders the branded page and onboards back to `nixstring.com`.
- `3xonnel.com` is the B2B insurance surface, not the private agency doghouse.
- `lennoxrisk.com` is Thomas Lee's private agency doghouse (surprise for parents); DNS/CNAME placeholder.

## Deploy

```bash
# From a shell with vault access
export DATABASE_URL=$(/data/Projects/ATLAS/bin/vault get ops_events_database_url)
python3 /data/Projects/ATLAS/BACKEND/db/ops_events/deploy_schema.py

# Or if the URL is in environment
export DATABASE_URL="postgresql://user:pass@159.89.181.146:5432/ops_events"
python3 /data/Projects/ATLAS/BACKEND/db/ops_events/deploy_schema.py
```

## Validate locally

```bash
python3 /data/Projects/ATLAS/BACKEND/db/ops_events/validate_schema.py
```

## Sync registry to DB

```bash
export DATABASE_URL=...
python3 /data/Projects/ATLAS/BACKEND/db/ops_events/sync_registry_to_db.py
```

## Tables

- `proxy_matrix_backends` — backend name, target URL, path prefixes
- `proxy_matrix_domains` — domain → backend + hub mapping
- `profiles` — canonical user profiles owned by nixstring.com
- `tenant_hubs` — hub registry (nixstring, 3xonnel, lennox, homerender3d, etc.)
- `branded_slugs` — slug → profile + hub + public domain mapping
- `archviz_listings` — real-estate 3D tour listings
- `insurance_intake_jobs` — Lennox 8-step `.bb` intake pipeline
- `insurance_products` — 3xonnel B2B insurance product catalog
- `insurance_workflows` — 3xonnel reusable insurance workflows
- `ops_events` — append-only event log (never delete rows)
- `architecture_change_log` — anti-zombie log of every architecture-affecting change
- `nixi_verbs` — canonical cold-code instruction verbs
- `nixi_job_queue` — deterministic replay queue
- `instruction_graph_cache` — warm/cold source for Nixi graphs
- `session_presence` — which agent is currently touching which scope
- `handoff_decisions` — training log for the cc/mm/nixi classifier
- `pending_architecture_changes` — view of changes not yet applied

## Agentic handoff

See `docs/AGENTIC_HANDOFF_PROTOCOL_2026-07-27.md` for the full protocol. Quick usage:

```bash
# Classify a change
bin/agentic_change_router classify --input '{"scope":"homerender3d.com/archviz","description":"Add branded slug page","affected_paths":["droplet/sites/homerender3d.com/archviz/index.html"],"user_intent":"copy template"}'

# Log an architecture change
export DATABASE_URL=...
bin/agentic_change_router log --session cc-main --kind caddy_config --scope homerender3d.com/archviz --rationale "Realtor toolkit needs /archviz route" --affected-files '["droplet/Caddyfile.homerender3d"]'

# Queue a Nixi graph for a change
bin/agentic_change_router emit-nixi --change-id <id> --graph-file graph.json --scope homerender3d.com
```
