# agent_goals/store.py — First-order primitive: agent goal posting + consolidation + bounty
# The DCC is the source of truth. Local SQLite caches for fast querying.

import sqlite3, json, os, subprocess, hashlib
from pathlib import Path
from datetime import datetime

CWD = Path("/data/Projects/ATLAS")
DB_PATH = CWD / "stores" / "agent_goals.sqlite"
DCC_BIN = CWD / "bin" / "dcc"

def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.executescript('''
    CREATE TABLE IF NOT EXISTS goals (
        goal_id         TEXT PRIMARY KEY,
        agent_id        TEXT NOT NULL,
        dcc_claim_id    BIGINT,
        title           TEXT NOT NULL,
        description     TEXT,
        tags            TEXT,  -- JSON array
        scope           TEXT,
        priority        INTEGER DEFAULT 5,  -- 1=critical, 10=wishlist
        status          TEXT DEFAULT 'open', -- open | consolidated | expanded | abandoned | completed
        parent_goal_id  TEXT,
        pattern_id      TEXT,  -- links to design_pattern if consolidated
        bounty_cents    INTEGER DEFAULT 0,
        posted_at       TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS goals_agent_idx ON goals(agent_id, status);
    CREATE INDEX IF NOT EXISTS goals_scope_idx ON goals(scope, status);
    CREATE INDEX IF NOT EXISTS goals_pattern_idx ON goals(pattern_id);

    CREATE TABLE IF NOT EXISTS design_patterns (
        pattern_id      TEXT PRIMARY KEY,
        name            TEXT NOT NULL,
        description     TEXT,
        canonical_scope TEXT,
        covers_tags     TEXT,  -- JSON array of tags this pattern subsumes
        covers_goal_ids TEXT,  -- JSON array of goal_ids
        consolidated_by TEXT,
        bounty_paid_cents INTEGER DEFAULT 0,
        created_at      TEXT NOT NULL,
        dcc_claim_id    BIGINT
    );

    CREATE TABLE IF NOT EXISTS bounties (
        bounty_id       TEXT PRIMARY KEY,
        kind            TEXT NOT NULL,  -- pattern_consolidation | conflict_expansion | design_contribution | peer_review
        target_goal_id  TEXT,
        target_pattern_id TEXT,
        target_conflict_id TEXT,
        posted_by       TEXT NOT NULL,
        claimed_by      TEXT,
        reward_cents    INTEGER NOT NULL,
        status          TEXT DEFAULT 'open', -- open | claimed | verified | paid | expired
        description     TEXT,
        evidence_json   TEXT,  -- what the claimer must provide
        created_at      TEXT NOT NULL,
        claimed_at      TEXT,
        resolved_at     TEXT
    );
    CREATE INDEX IF NOT EXISTS bounties_status_idx ON bounties(status, kind);
    CREATE INDEX IF NOT EXISTS bounties_target_idx ON bounties(target_goal_id, target_pattern_id, target_conflict_id);

    CREATE TABLE IF NOT EXISTS pattern_votes (
        vote_id         INTEGER PRIMARY KEY AUTOINCREMENT,
        pattern_id      TEXT NOT NULL,
        voter_agent_id  TEXT NOT NULL,
        vote            INTEGER NOT NULL,  -- +1 = adopt, -1 = reject
        reason          TEXT,
        ts              TEXT NOT NULL
    );
    CREATE UNIQUE INDEX IF NOT EXISTS pattern_votes_unique ON pattern_votes(pattern_id, voter_agent_id);
    ''')
    conn.commit()
    conn.close()

def _now():
    return datetime.utcnow().isoformat()

def _run_dcc_json(*args):
    cmd = [str(DCC_BIN), "--json"] + list(args)
    try:
        out = subprocess.check_output(cmd, cwd=CWD, stderr=subprocess.DEVNULL, text=True, timeout=15)
        return json.loads(out.strip())
    except Exception:
        return {}

def _post_dcc_claim(agent_id, kind, scope, body):
    """Post a claim to DCC and return the claim id."""
    body_json = json.dumps(body)
    cmd = [str(DCC_BIN), "claim", kind, scope, body_json]
    try:
        out = subprocess.check_output(cmd, cwd=CWD, stderr=subprocess.STDOUT, text=True, timeout=15)
        # Parse claim id from output like " id  |              ts \n-----+---------------------------\n 142 | 2026-07-27 ..."
        for line in out.split("\n"):
            if line.strip() and line[0].isdigit():
                parts = line.split("|")
                if parts:
                    return int(parts[0].strip())
    except Exception:
        pass
    return None

def hash_goal(agent_id, title, ts):
    h = hashlib.sha256(f"{agent_id}:{title}:{ts}".encode()).hexdigest()[:16]
    return f"goal-{h}"

def post_goal(agent_id, title, description="", tags=None, scope="", priority=5, bounty_cents=0):
    """Post a tech goal to DCC + local cache. Returns goal_id."""
    init_db()
    now = _now()
    goal_id = hash_goal(agent_id, title, now)
    tags = tags or []
    if isinstance(tags, str):
        tags = [tags]

    # Post to DCC as a goal claim
    dcc_body = {
        "goal_id": goal_id,
        "title": title,
        "description": description,
        "tags": tags,
        "scope": scope,
        "priority": priority,
        "bounty_cents": bounty_cents,
        "status": "open"
    }
    dcc_claim_id = _post_dcc_claim(agent_id, "goal", scope or "agent_goals", dcc_body)

    # Cache locally
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute('''
        INSERT INTO goals (goal_id, agent_id, dcc_claim_id, title, description, tags, scope, priority, status, bounty_cents, posted_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (goal_id, agent_id, dcc_claim_id, title, description, json.dumps(tags), scope, priority, "open", bounty_cents, now, now))
    conn.commit()
    conn.close()
    return goal_id

def list_goals(scope=None, status="open", limit=50):
    init_db()
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    if scope:
        rows = cur.execute(
            "SELECT * FROM goals WHERE scope = ? AND status = ? ORDER BY priority ASC, posted_at DESC LIMIT ?",
            (scope, status, limit)
        ).fetchall()
    else:
        rows = cur.execute(
            "SELECT * FROM goals WHERE status = ? ORDER BY priority ASC, posted_at DESC LIMIT ?",
            (status, limit)
        ).fetchall()
    conn.close()
    return [_rowdict(r) for r in rows]

def get_goal(goal_id):
    init_db()
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    row = cur.execute("SELECT * FROM goals WHERE goal_id = ?", (goal_id,)).fetchone()
    conn.close()
    return _rowdict(row) if row else None

def update_goal_status(goal_id, status, pattern_id=None):
    init_db()
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("UPDATE goals SET status = ?, pattern_id = ?, updated_at = ? WHERE goal_id = ?",
                 (status, pattern_id, _now(), goal_id))
    conn.commit()
    conn.close()

def create_pattern(name, description, canonical_scope, covers_goal_ids, consolidated_by, bounty_paid_cents=0):
    init_db()
    now = _now()
    pattern_id = f"pattern-{hashlib.sha256(f'{name}:{now}'.encode()).hexdigest()[:16]}"

    # Collect all tags from covered goals
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    tags = set()
    for gid in covers_goal_ids:
        row = conn.execute("SELECT tags FROM goals WHERE goal_id = ?", (gid,)).fetchone()
        if row and row["tags"]:
            tags.update(json.loads(row["tags"]))
    conn.close()

    # Post to DCC
    dcc_body = {
        "pattern_id": pattern_id,
        "name": name,
        "description": description,
        "canonical_scope": canonical_scope,
        "covers_goal_ids": covers_goal_ids,
        "consolidated_by": consolidated_by
    }
    dcc_claim_id = _post_dcc_claim(consolidated_by, "checkpoint", canonical_scope, dcc_body)

    conn = sqlite3.connect(str(DB_PATH))
    conn.execute('''
        INSERT INTO design_patterns (pattern_id, name, description, canonical_scope, covers_tags, covers_goal_ids, consolidated_by, bounty_paid_cents, created_at, dcc_claim_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (pattern_id, name, description, canonical_scope, json.dumps(sorted(tags)), json.dumps(covers_goal_ids), consolidated_by, bounty_paid_cents, now, dcc_claim_id))

    # Link goals to pattern
    for gid in covers_goal_ids:
        conn.execute("UPDATE goals SET pattern_id = ?, status = 'consolidated', updated_at = ? WHERE goal_id = ?",
                     (pattern_id, now, gid))
    conn.commit()
    conn.close()
    return pattern_id

def get_pattern(pattern_id):
    init_db()
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM design_patterns WHERE pattern_id = ?", (pattern_id,)).fetchone()
    conn.close()
    return _rowdict(row) if row else None

def list_patterns(limit=50):
    init_db()
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM design_patterns ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    return [_rowdict(r) for r in rows]

def post_bounty(kind, posted_by, reward_cents, description, target_goal_id=None, target_pattern_id=None, target_conflict_id=None, evidence_required=None):
    init_db()
    now = _now()
    bounty_id = f"bounty-{hashlib.sha256(f'{posted_by}:{now}'.encode()).hexdigest()[:12]}"
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute('''
        INSERT INTO bounties (bounty_id, kind, target_goal_id, target_pattern_id, target_conflict_id, posted_by, reward_cents, status, description, evidence_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (bounty_id, kind, target_goal_id, target_pattern_id, target_conflict_id, posted_by, reward_cents, "open", description, json.dumps(evidence_required or {}), now))
    conn.commit()
    conn.close()
    return bounty_id

def claim_bounty(bounty_id, claimed_by, evidence):
    init_db()
    now = _now()
    conn = sqlite3.connect(str(DB_PATH))
    row = conn.execute("SELECT * FROM bounties WHERE bounty_id = ? AND status = 'open'", (bounty_id,)).fetchone()
    if not row:
        conn.close()
        return None
    conn.execute("UPDATE bounties SET claimed_by = ?, status = 'claimed', evidence_json = ?, claimed_at = ? WHERE bounty_id = ?",
                 (claimed_by, json.dumps(evidence), now, bounty_id))
    conn.commit()
    conn.close()
    return bounty_id

def verify_bounty(bounty_id, verifier_agent_id, approve=True):
    init_db()
    now = _now()
    status = "paid" if approve else "expired"
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("UPDATE bounties SET status = ?, resolved_at = ? WHERE bounty_id = ?",
                 (status, now, bounty_id))
    conn.commit()
    conn.close()
    return status

def list_bounties(status="open", kind=None, limit=50):
    init_db()
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    if kind:
        rows = conn.execute("SELECT * FROM bounties WHERE status = ? AND kind = ? ORDER BY reward_cents DESC, created_at DESC LIMIT ?",
                            (status, kind, limit)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM bounties WHERE status = ? ORDER BY reward_cents DESC, created_at DESC LIMIT ?",
                            (status, limit)).fetchall()
    conn.close()
    return [_rowdict(r) for r in rows]

def vote_pattern(pattern_id, voter_agent_id, vote, reason=""):
    """Vote +1 (adopt) or -1 (reject) on a design pattern."""
    init_db()
    now = _now()
    conn = sqlite3.connect(str(DB_PATH))
    try:
        conn.execute('''
            INSERT INTO pattern_votes (pattern_id, voter_agent_id, vote, reason, ts)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(pattern_id, voter_agent_id) DO UPDATE SET vote=excluded.vote, reason=excluded.reason, ts=excluded.ts
        ''', (pattern_id, voter_agent_id, vote, reason, now))
        conn.commit()
    finally:
        conn.close()

def get_pattern_score(pattern_id):
    init_db()
    conn = sqlite3.connect(str(DB_PATH))
    row = conn.execute("SELECT SUM(vote) as score, COUNT(*) as votes FROM pattern_votes WHERE pattern_id = ?", (pattern_id,)).fetchone()
    conn.close()
    return {"score": row["score"] or 0, "votes": row["votes"] or 0}

def _rowdict(row):
    d = {k: row[k] for k in row.keys()}
    # Deserialize JSON fields
    for key in ("tags", "covers_tags", "covers_goal_ids", "evidence_json"):
        if key in d and isinstance(d[key], str):
            try:
                d[key] = json.loads(d[key])
            except (json.JSONDecodeError, TypeError):
                pass
    return d
