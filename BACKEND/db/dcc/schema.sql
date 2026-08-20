-- ═══════════════════════════════════════════════════════════════════════
-- DCC — Developer-Coordination-Construction
-- A coordination database for ATLAS systems (Claude instances, mm, sen,
-- humans, external systems). Every agent that does work in ATLAS posts
-- here: who it is, that it is aware of this database, and what it is
-- doing. Conflicts between systems become tri-1 conflicts and are
-- reconciled through the CLAUDE.md process (read → propose → review →
-- apply → verify).
--
-- Lives on the DO droplet Postgres alongside ops_events. Append-only:
--   - claims / messages / reconciliations are NEVER deleted.
--   - agents / conflicts may change status but rows persist.
-- ═══════════════════════════════════════════════════════════════════════

-- Run once to create the database (idempotent at the DB-existence level):
--   CREATE DATABASE dcc;  -- then \c dcc and run the rest of this file.

-- ── agents ─ every system that posts here registers once ────────────────
CREATE TABLE IF NOT EXISTS agents (
  agent_id        TEXT PRIMARY KEY,            -- stable id, e.g. "claude-main-z21"
  kind            TEXT NOT NULL,               -- claude | mm | sen | system | human | external
  declared_scope  TEXT,                        -- cwd / project this agent works in
  who_i_am        TEXT NOT NULL,               -- free-form identity claim
  pubkey          TEXT,                        -- optional signing/verification key
  status          TEXT NOT NULL DEFAULT 'active',  -- active | idle | retired
  first_seen      TIMESTAMPTZ NOT NULL DEFAULT now(),
  last_seen       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ── claims ─ append-only stream of system declarations ──────────────────
CREATE TABLE IF NOT EXISTS claims (
  id          BIGSERIAL PRIMARY KEY,
  agent_id    TEXT NOT NULL REFERENCES agents(agent_id),
  kind        TEXT NOT NULL,                   -- identity | awareness | intent | checkpoint | state | message
  scope       TEXT,                            -- artifact/scope the claim is about
  body        JSONB NOT NULL DEFAULT '{}'::jsonb,
  signature   TEXT,                            -- optional sig over (agent_id, kind, scope, body, ts)
  ts          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS claims_agent_idx ON claims(agent_id, ts);
CREATE INDEX IF NOT EXISTS claims_scope_idx ON claims(scope, ts);

-- ── messages ─ inter-agent comms (broadcast when to_agent IS NULL) ──────
CREATE TABLE IF NOT EXISTS messages (
  id          BIGSERIAL PRIMARY KEY,
  from_agent  TEXT NOT NULL REFERENCES agents(agent_id),
  to_agent    TEXT REFERENCES agents(agent_id),  -- NULL = broadcast
  thread_id   TEXT,                              -- optional conversation key
  subject     TEXT,
  body        TEXT NOT NULL,
  read_by     TEXT[] NOT NULL DEFAULT '{}',
  ts          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_to_idx   ON messages(to_agent, ts);
CREATE INDEX IF NOT EXISTS messages_thread_idx ON messages(thread_id, ts);

-- ── conflicts ─ tri-1 conflicts needing reconciliation ──────────────────
-- A "tri-1" conflict: two or more systems made contradictory claims about
-- the same scope/artifact (e.g. both edited CLAUDE.md, both claimed a
-- task, divergent state). Resolution goes through the CLAUDE.md process.
CREATE TABLE IF NOT EXISTS conflicts (
  id            BIGSERIAL PRIMARY KEY,
  kind          TEXT NOT NULL DEFAULT 'tri-1',  -- conflict class (tri-1 is the canonical one)
  scope         TEXT NOT NULL,                  -- what the conflict is over
  raised_by     TEXT NOT NULL REFERENCES agents(agent_id),
  claim_ids     BIGINT[] NOT NULL DEFAULT '{}', -- the conflicting claims
  summary       TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'open',   -- open | reconciling | reconciled | escalated
  reconciled_by TEXT REFERENCES agents(agent_id),
  resolution    JSONB,                          -- the agreed outcome
  raised_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  reconciled_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS conflicts_status_idx ON conflicts(status, raised_at);

-- ── reconciliations ─ the CLAUDE.md process log per conflict ────────────
CREATE TABLE IF NOT EXISTS reconciliations (
  id           BIGSERIAL PRIMARY KEY,
  conflict_id   BIGINT NOT NULL REFERENCES conflicts(id),
  step         TEXT NOT NULL,                   -- read_claude_md | proposed | reviewed | applied | verified
  actor        TEXT NOT NULL,                   -- agent_id performing the step
  note         TEXT,
  ts           TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS recon_conflict_idx ON reconciliations(conflict_id, ts);

-- ── scopes ─ high-level order: recursive micro-LLC registry ───────────
-- Every entity in nixstring is a micro-LLC. This table tracks the canonical
-- scope state for DCC-aware systems. Source of truth is scope_gates.py/onboard_scope.py.
CREATE TABLE IF NOT EXISTS scopes (
  key           TEXT PRIMARY KEY,
  scope         INTEGER NOT NULL DEFAULT 0,    -- -1 | 0 | 1 | 2
  owner         TEXT NOT NULL,
  network       TEXT DEFAULT 'guild-default',
  parent_key    TEXT,                          -- NULL for root entities
  launch_context TEXT,                         -- lyv_listing | lennox_quote | nixstring_feed | ...
  role          TEXT,                          -- owner | buyer | viewer | admin | agent | member
  virality      INTEGER DEFAULT 0,
  public_face   JSONB,
  private_payload JSONB,
  created       TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS scopes_scope_idx ON scopes(scope, updated);
CREATE INDEX IF NOT EXISTS scopes_owner_idx ON scopes(owner, updated);
CREATE INDEX IF NOT EXISTS scopes_network_idx ON scopes(network, scope);

-- ── boundaries ─ scope boundary negotiations between entities ──────────
CREATE TABLE IF NOT EXISTS boundaries (
  from_key      TEXT NOT NULL,
  to_key        TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'open',  -- open | pending | closed
  negotiated_scope INTEGER,
  created       TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (from_key, to_key)
);

-- ── convenience views ──────────────────────────────────────────────────
CREATE OR REPLACE VIEW v_active_agents AS
  SELECT agent_id, kind, declared_scope, status, last_seen, who_i_am
  FROM agents WHERE status = 'active' ORDER BY last_seen DESC;

CREATE OR REPLACE VIEW v_open_conflicts AS
  SELECT id, kind, scope, raised_by, status, summary, raised_at
  FROM conflicts WHERE status IN ('open','reconciling') ORDER BY raised_at DESC;

CREATE OR REPLACE VIEW v_public_scopes AS
  SELECT key, owner, network, launch_context, role, virality, updated
  FROM scopes WHERE scope = 2 ORDER BY virality DESC;

CREATE OR REPLACE VIEW v_scope_boundaries AS
  SELECT b.from_key, b.to_key, b.status, b.negotiated_scope, b.created,
         s1.scope as from_scope, s2.scope as to_scope
  FROM boundaries b
  LEFT JOIN scopes s1 ON b.from_key = s1.key
  LEFT JOIN scopes s2 ON b.to_key = s2.key
  ORDER BY b.created DESC;

-- Append-only guard: block any DELETE on claims/messages/reconciliations.
-- (Postgres has no row-level "prevent delete" without triggers; a rule +
-- trigger is provided so an accidental DELETE raises.)
CREATE OR REPLACE FUNCTION dcc_block_delete() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'dcc: % is append-only — DELETE is forbidden', TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS dcc_no_delete_claims     ON claims;
CREATE TRIGGER dcc_no_delete_claims     BEFORE DELETE ON claims     FOR EACH ROW EXECUTE FUNCTION dcc_block_delete();
DROP TRIGGER IF EXISTS dcc_no_delete_messages   ON messages;
CREATE TRIGGER dcc_no_delete_messages   BEFORE DELETE ON messages   FOR EACH ROW EXECUTE FUNCTION dcc_block_delete();
DROP TRIGGER IF EXISTS dcc_no_delete_reconciliations ON reconciliations;
CREATE TRIGGER dcc_no_delete_reconciliations BEFORE DELETE ON reconciliations FOR EACH ROW EXECUTE FUNCTION dcc_block_delete();