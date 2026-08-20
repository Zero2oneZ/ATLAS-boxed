-- =============================================================================
-- ATLAS droplet ops_events · proxy_matrix + tenant hub schema
-- Owner: Tom Lee (Zero2oneZ) · IP Confidential
-- Applied to: droplet Postgres ops_events database
-- Purpose: canonical registry for proxy_matrix routing, tenant hubs, branded slugs,
--          ARCHVIZ listings, and Lennox insurance intake.
-- Doctrine: append-only where noted; soft deletes via status columns only.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- §1 · proxy_matrix registry (droplet source of truth)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS proxy_matrix_backends (
    backend_id      SERIAL PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    target          TEXT NOT NULL,              -- e.g. http://100.109.182.58:7800
    paths           TEXT[] NOT NULL DEFAULT '{}',
    description     TEXT,
    required        BOOLEAN NOT NULL DEFAULT FALSE,
    added_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_proxy_matrix_backends_name ON proxy_matrix_backends(name);

CREATE TABLE IF NOT EXISTS proxy_matrix_domains (
    domain_id       SERIAL PRIMARY KEY,
    domain          TEXT NOT NULL,
    path            TEXT NOT NULL DEFAULT '/',
    backend    TEXT NOT NULL REFERENCES proxy_matrix_backends(name) ON UPDATE CASCADE,
    hub             TEXT NOT NULL,              -- tenant hub slug
    role            TEXT NOT NULL,
    notes           TEXT,
    added_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    -- unique by domain+path enforced below
);
CREATE INDEX IF NOT EXISTS idx_proxy_matrix_domains_domain ON proxy_matrix_domains(domain);
CREATE INDEX IF NOT EXISTS idx_proxy_matrix_domains_hub ON proxy_matrix_domains(hub);

-- -----------------------------------------------------------------------------
-- §2 · profiles (canonical owner at nixstring.com)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS profiles (
    profile_id      SERIAL PRIMARY KEY,
    email           TEXT UNIQUE,
    phone           TEXT,
    display_name    TEXT,
    nixstring_slug  TEXT UNIQUE,                -- e.g. tomsrealest
    status          TEXT NOT NULL DEFAULT 'active',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_profiles_slug ON profiles(nixstring_slug);

-- -----------------------------------------------------------------------------
-- §3 · tenant hubs
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tenant_hubs (
    hub_id          SERIAL PRIMARY KEY,
    slug            TEXT NOT NULL UNIQUE,       -- e.g. nixstring, lennox, 3xonnel, homerender3d
    name            TEXT NOT NULL,
    domain          TEXT NOT NULL,
    role            TEXT NOT NULL,
    description     TEXT,
    owner_profile_id INTEGER REFERENCES profiles(profile_id) ON DELETE SET NULL,
    status          TEXT NOT NULL DEFAULT 'active',  -- active, paused, archived
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_tenant_hubs_slug ON tenant_hubs(slug);
CREATE INDEX IF NOT EXISTS idx_tenant_hubs_domain ON tenant_hubs(domain);

CREATE TABLE IF NOT EXISTS branded_slugs (
    slug_id         SERIAL PRIMARY KEY,
    profile_id      INTEGER NOT NULL REFERENCES profiles(profile_id) ON DELETE CASCADE,
    slug            TEXT NOT NULL UNIQUE,       -- e.g. tomsrealest
    hub             TEXT NOT NULL REFERENCES tenant_hubs(slug) ON UPDATE CASCADE,
    domain          TEXT NOT NULL,              -- public surface where it resolves
    path            TEXT NOT NULL DEFAULT '/',
    title           TEXT,
    description     TEXT,
    theme_json      JSONB,
    status          TEXT NOT NULL DEFAULT 'active',  -- active, reserved, suspended
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(domain, slug)
);
CREATE INDEX IF NOT EXISTS idx_branded_slugs_slug ON branded_slugs(slug);
CREATE INDEX IF NOT EXISTS idx_branded_slugs_profile ON branded_slugs(profile_id);
CREATE INDEX IF NOT EXISTS idx_branded_slugs_hub ON branded_slugs(hub);

-- -----------------------------------------------------------------------------
-- §4 · ARCHVIZ real-estate listings
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS archviz_listings (
    listing_id      TEXT PRIMARY KEY,           -- uuid short
    profile_id      INTEGER REFERENCES profiles(profile_id) ON DELETE SET NULL,
    branded_slug_id INTEGER REFERENCES branded_slugs(slug_id) ON DELETE SET NULL,
    property_slug   TEXT NOT NULL,
    address         TEXT NOT NULL,
    address_json    JSONB,
    price_cents     INTEGER,
    beds            INTEGER,
    baths           INTEGER,
    sqft            INTEGER,
    description     TEXT,
    status          TEXT NOT NULL DEFAULT 'draft',  -- draft, staging, live, sold, off_market
    workflow_cid    TEXT,
    workflow_name   TEXT,
    model_bb_path   TEXT,
    thumbnail_path  TEXT,
    sources_json    JSONB NOT NULL DEFAULT '[]',
    comps_json      JSONB,
    seo_json        JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_archviz_listings_slug ON archviz_listings(property_slug);
CREATE INDEX IF NOT EXISTS idx_archviz_listings_profile ON archviz_listings(profile_id);
CREATE INDEX IF NOT EXISTS idx_archviz_listings_status ON archviz_listings(status);

-- -----------------------------------------------------------------------------
-- §5 · Lennox insurance intake jobs
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS insurance_intake_jobs (
    job_id          TEXT PRIMARY KEY,
    source          TEXT NOT NULL,
    profile_id      INTEGER REFERENCES profiles(profile_id) ON DELETE SET NULL,
    step            TEXT NOT NULL DEFAULT 'doc_extract',
    step_index      INTEGER NOT NULL DEFAULT 0,
    attempt         INTEGER NOT NULL DEFAULT 1,
    docs_json       JSONB NOT NULL DEFAULT '[]',
    form_json       JSONB NOT NULL DEFAULT '{}',
    carrier_request_json JSONB NOT NULL DEFAULT '{}',
    draft_json      JSONB NOT NULL DEFAULT '{}',
    approval_json   JSONB NOT NULL DEFAULT '{}',
    transmission_json JSONB NOT NULL DEFAULT '{}',
    epic_sync_json  JSONB NOT NULL DEFAULT '{}',
    history_json    JSONB NOT NULL DEFAULT '[]',
    errors_json     JSONB NOT NULL DEFAULT '[]',
    status          TEXT NOT NULL DEFAULT 'open',  -- open, done, rejected, escalated
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_insurance_intake_jobs_status ON insurance_intake_jobs(status);
CREATE INDEX IF NOT EXISTS idx_insurance_intake_jobs_profile ON insurance_intake_jobs(profile_id);
CREATE INDEX IF NOT EXISTS idx_insurance_intake_jobs_step ON insurance_intake_jobs(step);

-- -----------------------------------------------------------------------------
-- §6 · 3xonnel insurance products + workflows
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS insurance_products (
    product_id      SERIAL PRIMARY KEY,
    hub             TEXT NOT NULL DEFAULT '3xonnel',
    sku             TEXT NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    description     TEXT,
    line            TEXT NOT NULL,              -- homeowners, auto, umbrella, etc.
    tier            TEXT NOT NULL DEFAULT 'starter',  -- starter, pro, unlimited
    price_cents_monthly INTEGER,
    workflow_cid    TEXT,
    gated_doc_cid   TEXT,
    metadata_json   JSONB NOT NULL DEFAULT '{}',
    status          TEXT NOT NULL DEFAULT 'active',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_insurance_products_hub ON insurance_products(hub);
CREATE INDEX IF NOT EXISTS idx_insurance_products_line ON insurance_products(line);

CREATE TABLE IF NOT EXISTS insurance_workflows (
    workflow_id     SERIAL PRIMARY KEY,
    hub             TEXT NOT NULL DEFAULT '3xonnel',
    slug            TEXT NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    description     TEXT,
    steps_json      JSONB NOT NULL DEFAULT '[]',
    product_skus    TEXT[] NOT NULL DEFAULT '{}',
    gated_doc_cid   TEXT,
    status          TEXT NOT NULL DEFAULT 'active',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_insurance_workflows_hub ON insurance_workflows(hub);

-- -----------------------------------------------------------------------------
-- §7 · append-only ops_events log (never delete rows)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ops_events (
    event_id        BIGSERIAL PRIMARY KEY,
    ts_iso          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    bin             TEXT NOT NULL,
    kind            TEXT NOT NULL,
    path            TEXT,
    cid             TEXT,
    session         TEXT,
    agent           TEXT,
    inputs_json     JSONB,
    meta_json       JSONB,
    dt_ms           INTEGER,
    bytes           INTEGER,
    ok              BOOLEAN DEFAULT TRUE,
    plan_id         TEXT,
    step_id         TEXT,
    chain_id        TEXT
);
CREATE INDEX IF NOT EXISTS idx_ops_events_ts ON ops_events(ts_iso);
CREATE INDEX IF NOT EXISTS idx_ops_events_bin ON ops_events(bin);
CREATE INDEX IF NOT EXISTS idx_ops_events_kind ON ops_events(kind);
CREATE INDEX IF NOT EXISTS idx_ops_events_session ON ops_events(session);
CREATE INDEX IF NOT EXISTS idx_ops_events_cid ON ops_events(cid);

-- -----------------------------------------------------------------------------
-- §8 · seed data — tenant hubs + proxy matrix domain mapping
-- -----------------------------------------------------------------------------
INSERT INTO tenant_hubs (slug, name, domain, role, description) VALUES
    ('nixstring', 'nixstring.com', 'nixstring.com', 'universal signup + profile + slug management portal', 'All user profiles and branded slugs are managed here.'),
    ('zNix', 'zNix app', 'local', 'downloaded chameleon dashboard', 'The actual product customers run locally.'),
    ('3xonnel', '3xonnel.com', '3xonnel.com', 'B2B insurance marketplace', 'Insurance workflows and products sold to insurance agencies.'),
    ('lennox', 'Lennox Insurance Group', 'lennoxrisk.com', 'private agency doghouse', 'Thomas Lee family agency two-sided dashboard. Placeholder until DNS/CNAME ready.'),
    ('homerender3d', 'homerender3d.com', 'homerender3d.com', 'realtor toolkit + ARCHVIZ distribution', 'What realtors pass around; branded slug pages onboard back to nixstring.com.'),
    ('trollz', 'trollz.fun', 'trollz.fun', 'Trollz product landing', 'Trollz consumer/community surface.'),
    ('zero2onez', 'zero2onez.io', 'zero2onez.io', 'ATLAS master showcase', 'Recursive proxy architecture landing and demo surfaces.')
ON CONFLICT (slug) DO UPDATE SET
    name = EXCLUDED.name,
    domain = EXCLUDED.domain,
    role = EXCLUDED.role,
    description = EXCLUDED.description,
    updated_at = NOW();

INSERT INTO proxy_matrix_backends (name, target, paths, description, required) VALUES
    ('home',              'http://100.109.182.58:7000', ARRAY['/'],              'ATLAS home engine — main GUI + APIs', true),
    ('nixstring_browser', 'http://100.109.182.58:7805', ARRAY['/gui','/browser','/gui/render','/gui/theme','/gui/component','/gui/inject','/gui/mcp'], 'NIXSTRING_BROWSER backend', true),
    ('lennox_hub',        'http://100.109.182.58:7800', ARRAY['/lennox','/api/lennox','/api/insurance'], 'Lennox insurance tenant hub', false),
    ('lyv_hub',           'http://100.109.182.58:7800', ARRAY['/lyv','/api/lyv','/capture','/listing'], 'Lyv Realty / capture hub', false),
    ('archviz_assets',    'http://100.109.182.58:7800', ARRAY['/archviz','/api/archviz','/api/3d'], 'ARCHVIZ 3D pipeline + pages', false)
ON CONFLICT (name) DO UPDATE SET
    target = EXCLUDED.target,
    paths = EXCLUDED.paths,
    description = EXCLUDED.description,
    required = EXCLUDED.required,
    updated_at = NOW();

INSERT INTO proxy_matrix_domains (domain, path, backend, hub, role, notes) VALUES
    ('nixstring.com',       '/',        'nixstring_browser', 'nixstring',     'universal signup + profile + slug management portal', 'All user profiles live here. Branded slugs managed and assigned here.'),
    ('3xonnel.com',           '/',        'home',              '3xonnel',       'B2B insurance marketplace', 'Insurance workflows + products sold to insurance agencies.'),
    ('3xonnel.com',           '/insurance','home',             '3xonnel',       'insurance workflows + products catalog', 'Specific insurance surface inside 3xonnel marketplace.'),
    ('lennoxrisk.com',        '/',        'home',              'lennox',        'Lennox Insurance Group parent doghouse (private)', 'Thomas Lee family agency two-sided dashboard. Placeholder until DNS/CNAME ready.'),
    ('lennoxrisk.com',        '/lennox',  'lennox_hub',        'lennox',        'Lennox agency terminal + intake', 'Admin/parent login to run the business.'),
    ('homerender3d.com',      '/',        'home',              'homerender3d',  'realtor toolkit + ARCHVIZ distribution', 'What realtors pass around. Branded slug pages onboard back to nixstring.com.'),
    ('homerender3d.com',      '/archviz', 'archviz_assets',    'homerender3d',  'realtor-facing ARCHVIZ hub', 'Generic realtor toolkit entrypoint; per-slug pages under /{slug}.'),
    ('trollz.fun',            '/',        'home',              'trollz',        'Trollz product landing', 'Trollz consumer/community surface.'),
    ('zero2onez.io',          '/',        'home',              'zero2onez',     'ATLAS master showcase + public landing', 'Recursive proxy architecture landing.'),
    ('zero2onez.io',          '/archviz', 'archviz_assets',    'zero2onez',     'ATLAS ARCHVIZ showcase', 'Demo/showcase archviz pages for ATLAS itself.')
ON CONFLICT (domain, path) DO UPDATE SET
    backend = EXCLUDED.backend,
    hub = EXCLUDED.hub,
    role = EXCLUDED.role,
    notes = EXCLUDED.notes,
    updated_at = NOW();
