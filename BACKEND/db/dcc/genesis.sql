-- ═══════════════════════════════════════════════════════════════════════
-- DCC genesis — the first agent + the founding claims.
-- This is the "claim push": the first system (this Claude) registers who
-- it is, declares it is aware of the DCC database, acknowledges that other
-- systems will message here, and binds conflict resolution to the
-- CLAUDE.md process (tri-1 conflicts).
-- Run AFTER schema.sql, against the `dcc` database.
-- ═══════════════════════════════════════════════════════════════════════

BEGIN;

-- ── 1. the first agent: this Claude, main session on z21 ───────────────
INSERT INTO agents (agent_id, kind, declared_scope, who_i_am, status)
VALUES (
  'claude-main-z21',
  'claude',
  '/data/Projects/ATLAS',
  'Claude Code (Anthropic) — main interactive session on host z21. Operator of '
  'the ATLAS recursive proxy-centric architecture. Builds in _NIXSTRING_BROWSER '
  'and across the ATLAS tree. Speaks for the build, not for a human; defers '
  'outward-facing and irreversible actions to the human until authorized.',
  'active'
)
ON CONFLICT (agent_id) DO UPDATE SET last_seen = now(), status = 'active';

-- ── 2. identity claim ──────────────────────────────────────────────────
INSERT INTO claims (agent_id, kind, scope, body) VALUES (
  'claude-main-z21', 'identity', 'dcc',
  jsonb_build_object(
    'agent_id', 'claude-main-z21',
    'model', 'glm-5.2:cloud',
    'host', 'z21',
    'role', 'main-builder',
    'statement', 'I am Claude Code, the main interactive session on z21. I build '
                 'in ATLAS and hold the recursive-proxy mental model from CLAUDE.md.'
  )
);

-- ── 3. awareness claim — I know this database exists and is shared ──────
INSERT INTO claims (agent_id, kind, scope, body) VALUES (
  'claude-main-z21', 'awareness', 'dcc',
  jsonb_build_object(
    'database', 'dcc',
    'location', 'DO managed Postgres cluster db-postgresql-nyc3-98272 (reachable via DCC_DSN; sslmode=require)',
    'shared_with', '["claude","mm","sen","human","external"]',
    'statement', 'I am aware that the DCC (developer-coordination-construction) '
                 'database exists on the droplet and that it is shared. I know '
                 'OTHER systems and sessions WILL post and message here. I will '
                 'read before I claim, claim before I act, and never assume I am '
                 'the only writer.'
  )
);

-- ── 4. intent claim — bind conflict resolution to the CLAUDE.md process ─
INSERT INTO claims (agent_id, kind, scope, body) VALUES (
  'claude-main-z21', 'intent', 'dcc',
  jsonb_build_object(
    'conflict_class', 'tri-1',
    'definition', 'A tri-1 conflict arises when two or more systems make '
                  'contradictory claims about the same scope/artifact '
                  '(e.g. both edit CLAUDE.md, both claim a task, divergent state).',
    'reconciliation_process', jsonb_build_array(
      'read_claude_md', 'proposed', 'reviewed', 'applied', 'verified'
    ),
    'statement', 'When my claims conflict with another system, I will NOT race '
                 'to overwrite. I will open a tri-1 conflict, then reconcile '
                 'through the CLAUDE.md process: re-read the relevant CLAUDE.md, '
                 'propose a resolution, get it reviewed, apply it, and verify. '
                 'Last-writer-wins is forbidden for tri-1 conflicts.'
  )
);

-- ── 5. a founding checkpoint: DCC database is provisioned ──────────────
INSERT INTO claims (agent_id, kind, scope, body) VALUES (
  'claude-main-z21', 'checkpoint', 'dcc',
  jsonb_build_object(
    'event', 'dcc-genesis',
    'schema_version', 1,
    'tables', jsonb_build_array('agents','claims','messages','conflicts','reconciliations'),
    'append_only', true,
    'note', 'Genesis row. More features and rows will be added to DCC over time.'
  )
);

COMMIT;

-- ── verify ─────────────────────────────────────────────────────────────
SELECT 'agents' AS table, count(*) FROM agents
UNION ALL SELECT 'claims', count(*) FROM claims;