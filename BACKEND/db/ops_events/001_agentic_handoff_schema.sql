-- =============================================================================
-- ATLAS droplet ops_events · agentic handoff + multi-session sync schema
-- Owner: Tom Lee (Zero2oneZ) · IP Confidential
-- Applied to: droplet Postgres ops_events database
-- Purpose: deterministic handoff between Claude DEV, MASTERMIND mm, and Nixi workers;
--          architecture-change tracking to prevent zombie changes.
-- Doctrine: append-only where noted; soft deletes via status columns only.
-- Depends: 000_proxy_matrix_schema.sql
-- =============================================================================

-- -----------------------------------------------------------------------------
-- §11 · architecture change log (the anti-zombie mechanism)
-- Every architecture-affecting change is recorded before/during/after apply.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS architecture_change_log (
    change_id       TEXT PRIMARY KEY,           -- sha256(cid-of-diff) or uuid
    session_cid     TEXT NOT NULL,              -- originating cc session, e.g. cc-<name>
    kind            TEXT NOT NULL,              -- proxy_matrix_routing|schema|tenant_page|api_contract|caddy_config|nixi_graph|other
    scope           TEXT NOT NULL,              -- affected domain/path/tenant
    decision        TEXT NOT NULL DEFAULT 'proposed', -- proposed|approved|rejected|applied|failed|superseded
    rationale       TEXT NOT NULL,              -- why this change exists
    affected_files  TEXT[] NOT NULL DEFAULT '{}',
    nixi_graph_id   TEXT,                       -- references nixi_job_queue.graph_id
    verified_in     TEXT,                       -- staging worktree/path where graph dry-ran
    status          TEXT NOT NULL DEFAULT 'proposed', -- queued|running|applied|failed|superseded
    superseded_by   TEXT REFERENCES architecture_change_log(change_id) ON DELETE SET NULL,
    ts_iso          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_arch_change_kind   ON architecture_change_log(kind);
CREATE INDEX IF NOT EXISTS idx_arch_change_scope  ON architecture_change_log(scope);
CREATE INDEX IF NOT EXISTS idx_arch_change_status ON architecture_change_log(status);
CREATE INDEX IF NOT EXISTS idx_arch_change_session ON architecture_change_log(session_cid);
CREATE INDEX IF NOT EXISTS idx_arch_change_ts     ON architecture_change_log(ts_iso);

-- -----------------------------------------------------------------------------
-- §12 · Nixi verb registry (canonical cold-code verbs)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS nixi_verbs (
    verb            TEXT PRIMARY KEY,
    kind            TEXT NOT NULL,              -- file|test|db|git|notify|shell|validate
    description     TEXT NOT NULL,
    required_args   TEXT[] NOT NULL DEFAULT '{}', -- argument keys that must be present
    optional_args   TEXT[] NOT NULL DEFAULT '{}',
    dry_run_safe    BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Seed canonical cold-code verbs
INSERT INTO nixi_verbs (verb, kind, description, required_args, optional_args, dry_run_safe) VALUES
    ('git.ensure_clean',     'git',     'Verify target worktree has no uncommitted changes', ARRAY['scope'], ARRAY[], TRUE),
    ('file.patch',           'file',    'Apply a content-addressed patch to a file', ARRAY['path','patch_cid'], ARRAY['backup'], FALSE),
    ('file.copy_template',   'file',    'Copy a template file to a target path', ARRAY['src','dst'], ARRAY['mkdir'], FALSE),
    ('file.render',          'file',    'Render a Jinja-style template with data', ARRAY['template_path','dst','data_json'], ARRAY[], FALSE),
    ('test.curl',            'test',    'HTTP smoke test with expected status', ARRAY['url'], ARRAY['host','method','expected_status','body_json'], TRUE),
    ('test.py_compile',      'test',    'Run python3 -m py_compile on a file', ARRAY['path'], ARRAY[], TRUE),
    ('test.json_schema',     'test',    'Validate JSON against schema', ARRAY['path','schema_json'], ARRAY[], TRUE),
    ('db.sync',              'db',      'Sync a JSON registry slice into a Postgres table', ARRAY['table','source_json_path'], ARRAY['upsert_key'], FALSE),
    ('db.migrate_apply',     'db',      'Apply a named SQL migration file', ARRAY['sql_path'], ARRAY['dry_run'], FALSE),
    ('shell.exec',           'shell',   'Run a bounded shell command', ARRAY['cmd'], ARRAY['cwd','timeout','expected_rc'], TRUE),
    ('service.restart',        'shell',   'Restart a local systemd/nohup service', ARRAY['service_name'], ARRAY['port','health_url'], FALSE),
    ('notify.broadcast',     'notify',  'Emit notification to subscribed agents', ARRAY['channels'], ARRAY['payload_json'], FALSE),
    ('validate.registry',    'validate','Validate proxy_matrix_registry.json syntax', ARRAY['path'], ARRAY[], TRUE),
    ('validate.caddyfile',   'validate','Validate Caddyfile via caddy validate', ARRAY['path'], ARRAY[], TRUE)
ON CONFLICT (verb) DO UPDATE SET
    kind = EXCLUDED.kind,
    description = EXCLUDED.description,
    required_args = EXCLUDED.required_args,
    optional_args = EXCLUDED.optional_args,
    dry_run_safe = EXCLUDED.dry_run_safe;

-- -----------------------------------------------------------------------------
-- §13 · Nixi job queue (cold-code deterministic replay)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS nixi_job_queue (
    job_id          TEXT PRIMARY KEY,
    change_id       TEXT REFERENCES architecture_change_log(change_id) ON DELETE SET NULL,
    source_agent    TEXT NOT NULL,              -- cc-<session> | mm | user-app
    priority        INTEGER NOT NULL DEFAULT 1, -- lower = higher priority
    status          TEXT NOT NULL DEFAULT 'queued', -- queued|running|done|failed|paused
    claimed_by      TEXT,                       -- agent/worker id when running
    graph_id        TEXT NOT NULL UNIQUE,        -- references instruction_graph_cache
    scope           TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_nixi_status    ON nixi_job_queue(status);
CREATE INDEX IF NOT EXISTS idx_nixi_scope   ON nixi_job_queue(scope);
CREATE INDEX IF NOT EXISTS idx_nixi_change  ON nixi_job_queue(change_id);
CREATE INDEX IF NOT EXISTS idx_nixi_priority ON nixi_job_queue(priority, created_at);

-- -----------------------------------------------------------------------------
-- §14 · instruction graph cache (warm + cold source for Nixi replay)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS instruction_graph_cache (
    graph_id        TEXT PRIMARY KEY,
    source_nixi     TEXT NOT NULL DEFAULT 'nixi_instructions',
    instructions_json JSONB NOT NULL,           -- list of {id, verb, args, deps}
    sandbox_json    JSONB NOT NULL DEFAULT '{}', -- {origin_whitelist, max_runtime_ms, dry_run_first}
    verified_against TEXT,                      -- e.g. worktree path or snapshot cid
    status          TEXT NOT NULL DEFAULT 'draft', -- draft|verified|deprecated
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_graph_status ON instruction_graph_cache(status);
CREATE INDEX IF NOT EXISTS idx_graph_source ON instruction_graph_cache(source_nixi);

-- -----------------------------------------------------------------------------
-- §15 · session presence (who is currently building what)
-- Prevents collisions between Claude DEV sessions working on the same scope.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS session_presence (
    session_cid     TEXT PRIMARY KEY,
    agent_type      TEXT NOT NULL,              -- cc | mm | nixi | app-user
    scope           TEXT NOT NULL,                -- file/path/domain they are touching
    focus_path      TEXT,                         -- current file/dir focus
    status          TEXT NOT NULL DEFAULT 'idle', -- idle|reading|editing|running
    heartbeat_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_presence_scope ON session_presence(scope);
CREATE INDEX IF NOT EXISTS idx_presence_status ON session_presence(status);
CREATE INDEX IF NOT EXISTS idx_presence_heartbeat ON session_presence(heartbeat_at);

-- -----------------------------------------------------------------------------
-- §16 · agentic handoff classifier training log
-- Records how changes were routed so the classifier improves over time.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS handoff_decisions (
    decision_id     BIGSERIAL PRIMARY KEY,
    ts_iso          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    input_json      JSONB NOT NULL,               -- {scope, description, affected_paths, user_intent}
    routed_to       TEXT NOT NULL,                -- cc | mm | nixi
    confidence      REAL NOT NULL,                -- 0.0-1.0
    change_id       TEXT REFERENCES architecture_change_log(change_id) ON DELETE SET NULL,
    reviewer        TEXT,                         -- human or cc session that confirmed
    notes           TEXT
);
CREATE INDEX IF NOT EXISTS idx_handoff_routed ON handoff_decisions(routed_to);
CREATE INDEX IF NOT EXISTS idx_handoff_change ON handoff_decisions(change_id);

-- -----------------------------------------------------------------------------
-- §17 · view: pending architecture changes (human-readable)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW pending_architecture_changes AS
SELECT
    c.change_id,
    c.kind,
    c.scope,
    c.status,
    c.session_cid,
    c.ts_iso,
    j.job_id,
    j.priority
FROM architecture_change_log c
LEFT JOIN nixi_job_queue j ON j.change_id = c.change_id
WHERE c.status NOT IN ('applied', 'superseded')
ORDER BY j.priority ASC NULLS LAST, c.ts_iso ASC;

-- -----------------------------------------------------------------------------
-- §18 · architecture_change_log additions for Nixi-as-app protocol
-- -----------------------------------------------------------------------------
ALTER TABLE architecture_change_log
    ADD COLUMN IF NOT EXISTS requested_by TEXT,
    ADD COLUMN IF NOT EXISTS designed_by  TEXT,
    ADD COLUMN IF NOT EXISTS executed_by  TEXT;

CREATE INDEX IF NOT EXISTS idx_arch_change_requested_by ON architecture_change_log(requested_by);
CREATE INDEX IF NOT EXISTS idx_arch_change_designed_by  ON architecture_change_log(designed_by);

-- -----------------------------------------------------------------------------
-- §19 · roadmap / master plan registry
-- The canonical source of build priorities. Every roadmap item maps to build_steps.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS roadmap (
    roadmap_id      SERIAL PRIMARY KEY,
    slug            TEXT NOT NULL UNIQUE,       -- e.g. archviz-hubs-2026-07-27
    title           TEXT NOT NULL,
    description     TEXT,
    jurisdiction    TEXT NOT NULL,              -- which hub/domain owns it
    priority        INTEGER NOT NULL DEFAULT 1, -- lower = higher
    status          TEXT NOT NULL DEFAULT 'draft', -- draft|ready|active|blocked|done|deferred
    blocked_by      TEXT[],                      -- list of roadmap slugs
    cc_session      TEXT,                        -- Claude DEV session that owns this
    nixi_graph_id   TEXT REFERENCES instruction_graph_cache(graph_id) ON DELETE SET NULL,
    meta_json       JSONB NOT NULL DEFAULT '{}',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_roadmap_jurisdiction ON roadmap(jurisdiction);
CREATE INDEX IF NOT EXISTS idx_roadmap_status ON roadmap(status);
CREATE INDEX IF NOT EXISTS idx_roadmap_priority ON roadmap(priority, status);

-- Seed current ATLAS roadmap items
INSERT INTO roadmap (slug, title, jurisdiction, priority, status, description, cc_session) VALUES
    ('proxy-matrix-topology', 'Proxy matrix + domain topology frozen', 'ATLAS core', 1, 'active', 'Host-header routing, registry, Caddy configs, droplet deploy', 'cc-main'),
    ('ops-events-schema', 'Droplet ops_events canonical schema', 'ATLAS core', 1, 'active', 'Postgres tables for proxy_matrix, tenant hubs, listings, intake, Nixi jobs', 'cc-main'),
    ('agentic-handoff', 'Claude DEV ↔ Nixi handoff protocol wired', 'ATLAS core', 1, 'active', 'architecture_change_log, agentic_change_router, session broadcast', 'cc-main'),
    ('archviz-listings', 'ARCHVIZ HUB listing pages + pipeline', 'homerender3d.com', 2, 'active', 'index/explore/property/agent pages + upload + pipeline API', 'cc-main'),
    ('lennox-intake-ui', 'Lennox insurance intake UI + API', 'lennoxrisk.com', 2, 'active', '8-step .bb intake + terminal UI + approve gate', 'cc-main'),
    ('3xonnel-marketplace', '3xonnel B2B insurance marketplace', '3xonnel.com', 3, 'draft', 'Insurance products + workflows catalog sold to agencies', 'cc-main'),
    ('slug-management', 'nixstring.com slug + profile management', 'nixstring.com', 2, 'draft', 'Claim branded slugs, map to tenant domains', 'cc-main'),
    ('comfyui-cuda', 'Enable real 3D mesh generation in ComfyUI', 'homerender3d.com', 2, 'blocked', 'Resolve CUDA PyTorch for Trellis2/Pixal3D in active ComfyUI venv', 'cc-main'),
    ('droplet-deploy', 'Deploy Caddy + DB schema to droplet', 'ATLAS core', 1, 'blocked', 'SSH/fail2ban + DNS + DATABASE_URL', 'cc-main'),
    ('nixi-browser-last', 'NIXSTRING_BROWSER rearrangement', 'ATLAS core', 9, 'deferred', 'Rearrange browser LAST after architecture frozen; multi-tabs easy then', 'cc-main')
ON CONFLICT (slug) DO UPDATE SET
    title = EXCLUDED.title,
    jurisdiction = EXCLUDED.jurisdiction,
    priority = EXCLUDED.priority,
    status = EXCLUDED.status,
    description = EXCLUDED.description,
    cc_session = EXCLUDED.cc_session,
    updated_at = NOW();

-- -----------------------------------------------------------------------------
-- §20 · build_steps · executable steps per roadmap item
-- Each step is a Nixi-ready instruction or a cc reasoning checkpoint.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS build_steps (
    step_id         SERIAL PRIMARY KEY,
    roadmap_slug    TEXT NOT NULL REFERENCES roadmap(slug) ON UPDATE CASCADE ON DELETE CASCADE,
    seq             INTEGER NOT NULL,
    title           TEXT NOT NULL,
    description     TEXT,
    lane            TEXT NOT NULL DEFAULT 'cc', -- cc | mm | nixi
    status          TEXT NOT NULL DEFAULT 'pending', -- pending|ready|running|done|blocked|skipped
    blocked_by      TEXT[],
    nixi_graph_id   TEXT REFERENCES instruction_graph_cache(graph_id) ON DELETE SET NULL,
    output_spec     TEXT,                        -- what "done" looks like
    verified_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(roadmap_slug, seq)
);
CREATE INDEX IF NOT EXISTS idx_build_steps_roadmap ON build_steps(roadmap_slug);
CREATE INDEX IF NOT EXISTS idx_build_steps_status ON build_steps(status);
CREATE INDEX IF NOT EXISTS idx_build_steps_lane ON build_steps(lane);

-- Seed steps for currently active items
INSERT INTO build_steps (roadmap_slug, seq, title, lane, status, output_spec) VALUES
    ('proxy-matrix-topology', 1, 'Registry domains relabeled for product topology', 'cc', 'done', 'r0/proxy_matrix_registry.json has 10 domain entries with roles'),
    ('proxy-matrix-topology', 2, 'Caddy configs updated for nixstring/3xonnel/homerender3d/zero2onez/lennox', 'cc', 'done', 'droplet/Caddyfile.* reflect /archviz /insurance /lennox routes'),
    ('proxy-matrix-topology', 3, 'Deploy Caddy configs to droplet', 'nixi', 'blocked', 'caddy validate passes on droplet and sites resolve'),

    ('ops-events-schema', 1, 'Create 000_proxy_matrix_schema.sql', 'cc', 'done', 'Validated 36 statements, 10 tables'),
    ('ops-events-schema', 2, 'Create 001_agentic_handoff_schema.sql', 'cc', 'done', 'Validated 24 statements, handoff tables'),
    ('ops-events-schema', 3, 'Apply schema to droplet Postgres', 'nixi', 'blocked', 'psql \d shows all tables'),

    ('agentic-handoff', 1, 'Write AGENTIC_HANDOFF_PROTOCOL spec', 'cc', 'done', 'docs/AGENTIC_HANDOFF_PROTOCOL_2026-07-27.md'),
    ('agentic-handoff', 2, 'Build agentic_change_router classifier', 'cc', 'done', 'bin/agentic_change_router classify/log/emit-nixi'),
    ('agentic-handoff', 3, 'Add session_presence + broadcast tables', 'cc', 'done', 'session_presence, handoff_decisions, pending view'),
    ('agentic-handoff', 4, 'Build claude_dev_ping broadcast tool', 'cc', 'done', 'bin/claude_dev_ping broadcasts to all live cc sessions'),
    ('agentic-handoff', 5, 'Build roadmap + build_steps tables', 'cc', 'done', 'Jurisdiction-aware build plan in ops_events'),

    ('archviz-listings', 1, 'Create archviz HUB pages', 'cc', 'done', 'index/explore/property/agent.html under droplet/sites/zero2onez.io/archviz/'),
    ('archviz-listings', 2, 'Create LYV capture upload page', 'cc', 'done', 'lyv/studio/capture/upload.html wired to /api/studio/upload + /api/archviz/listing'),
    ('archviz-listings', 3, 'Wire /archviz/* and /lyv/* static routes in bin/home', 'cc', 'done', 'curl with Host: zero2onez.io returns pages'),
    ('archviz-listings', 4, 'Enable real 3D mesh output', 'nixi', 'blocked', 'scene_to_mesh_gguf --diag reports Trellis2 nodes loaded'),

    ('lennox-intake-ui', 1, 'Wire /api/lennox/intake CRUD in bin/home', 'cc', 'done', 'Full 8-step flow tested'),
    ('lennox-intake-ui', 2, 'Update lennox_terminal.html with intake card', 'cc', 'done', 'Create/advance/approve/reject buttons in UI'),
    ('lennox-intake-ui', 3, 'Update Caddyfile.lennox and deploy', 'nixi', 'blocked', 'lennoxrisk.com/lennox reachable via droplet'),

    ('nixi-browser-last', 1, 'Freeze architecture before browser rearrangement', 'cc', 'deferred', 'Proxy matrix + tenant hubs + Nixi service all stable')
ON CONFLICT (roadmap_slug, seq) DO UPDATE SET
    title = EXCLUDED.title,
    lane = EXCLUDED.lane,
    status = EXCLUDED.status,
    output_spec = EXCLUDED.output_spec,
    updated_at = NOW();

-- -----------------------------------------------------------------------------
-- §21 · jurisdiction registry
-- Identifies who owns what scope across ATLAS.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS jurisdiction (
    jurisdiction_id SERIAL PRIMARY KEY,
    scope           TEXT NOT NULL UNIQUE,        -- file path, domain, or hub slug
    owner           TEXT NOT NULL,               -- cc-<session> | nixi-<service> | mm | human
    owner_type      TEXT NOT NULL,               -- cc | nixi | mm | human
    description     TEXT,
    can_be_claimed  BOOLEAN NOT NULL DEFAULT TRUE,
    claimed_at      TIMESTAMPTZ,
    claimed_session TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_jurisdiction_owner ON jurisdiction(owner);
CREATE INDEX IF NOT EXISTS idx_jurisdiction_claimed ON jurisdiction(claimed_session);

-- Seed jurisdiction
INSERT INTO jurisdiction (scope, owner, owner_type, description, can_be_claimed) VALUES
    ('r0/proxy_matrix_registry.json', 'cc-main', 'cc', 'Domain → backend topology', FALSE),
    ('BACKEND/db/ops_events/', 'cc-main', 'cc', 'Droplet canonical schema', FALSE),
    ('docs/AGENTIC_HANDOFF_PROTOCOL_2026-07-27.md', 'cc-main', 'cc', 'Handoff protocol spec', FALSE),
    ('bin/agentic_change_router', 'cc-main', 'cc', 'Change classifier', FALSE),
    ('droplet/Caddyfile.nixstring', 'cc-main', 'cc', 'nixstring.com Caddy config', TRUE),
    ('droplet/Caddyfile.3xonnel', 'cc-main', 'cc', '3xonnel.com Caddy config', TRUE),
    ('droplet/Caddyfile.homerender3d', 'cc-main', 'cc', 'homerender3d.com Caddy config', TRUE),
    ('droplet/Caddyfile.zero2onez', 'cc-main', 'cc', 'zero2onez.io Caddy config', TRUE),
    ('droplet/Caddyfile.lennox', 'cc-main', 'cc', 'lennoxrisk.com Caddy config', TRUE),
    ('_NIXSTRING_BROWSER/', 'cc-main', 'cc', 'Browser core — rearranged LAST', TRUE),
    ('homerender3d.com/archviz', 'nixi-app-homerender3d', 'nixi', 'Runtime surface for ARCHVIZ', TRUE),
    ('lennoxrisk.com/lennox', 'nixi-app-lennox', 'nixi', 'Runtime surface for Lennox intake', TRUE),
    ('3xonnel.com/insurance', 'nixi-app-3xonnel', 'nixi', 'Runtime surface for insurance marketplace', TRUE)
ON CONFLICT (scope) DO UPDATE SET
    owner = EXCLUDED.owner,
    owner_type = EXCLUDED.owner_type,
    description = EXCLUDED.description,
    can_be_claimed = EXCLUDED.can_be_claimed,
    updated_at = NOW();

-- -----------------------------------------------------------------------------
-- §22 · views: active roadmap + next ready steps
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW active_roadmap AS
SELECT * FROM roadmap
WHERE status NOT IN ('done', 'deferred', 'superseded')
ORDER BY priority ASC, updated_at DESC;

CREATE OR REPLACE VIEW next_ready_steps AS
SELECT
    s.*,
    r.title AS roadmap_title,
    r.jurisdiction,
    r.priority AS roadmap_priority
FROM build_steps s
JOIN roadmap r ON r.slug = s.roadmap_slug
WHERE s.status = 'ready'
   OR (s.status = 'pending' AND NOT EXISTS (
        SELECT 1 FROM build_steps b
        WHERE b.roadmap_slug = s.roadmap_slug
          AND b.seq < s.seq
          AND b.status NOT IN ('done', 'skipped')
   ))
ORDER BY r.priority ASC, s.seq ASC;
