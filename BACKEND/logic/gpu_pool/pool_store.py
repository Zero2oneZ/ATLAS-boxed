"""gpu_pool/pool_store.py — Decentralized GPU inference pool.

Tables:
  pool_nodes  — registered GPU workers (local or remote)
  pool_jobs   — inference jobs (queued | running | done | failed)
"""
from __future__ import annotations

import json, os, sqlite3, time, uuid

DB_PATH = os.environ.get("GPU_POOL_DB", "/data/Projects/ATLAS/stores/gpu_pool.sqlite")


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    return sqlite3.connect(DB_PATH)


def _rowdict(row):
    if not row:
        return None
    return {k: row[k] for k in row.keys()}


def _migrate_v2(db):
    """Add render-job columns if they don't exist (safe for existing DBs)."""
    cols = [r[1] for r in db.execute("PRAGMA table_info(pool_jobs)").fetchall()]
    if "job_type" not in cols:
        db.execute("ALTER TABLE pool_jobs ADD COLUMN job_type TEXT DEFAULT 'inference'")
    if "payload" not in cols:
        db.execute("ALTER TABLE pool_jobs ADD COLUMN payload TEXT")
    if "output_url" not in cols:
        db.execute("ALTER TABLE pool_jobs ADD COLUMN output_url TEXT")
    db.commit()


def _migrate_v3(db):
    """Add VRAM columns (safe for existing DBs)."""
    cols = [r[1] for r in db.execute("PRAGMA table_info(pool_jobs)").fetchall()]
    if "vram_estimate_mb" not in cols:
        db.execute("ALTER TABLE pool_jobs ADD COLUMN vram_estimate_mb INTEGER DEFAULT 0")
    if "vram_usage_mb" not in cols:
        db.execute("ALTER TABLE pool_jobs ADD COLUMN vram_usage_mb INTEGER DEFAULT 0")
    ncols = [r[1] for r in db.execute("PRAGMA table_info(pool_nodes)").fetchall()]
    if "vram_free_mb" not in ncols:
        db.execute("ALTER TABLE pool_nodes ADD COLUMN vram_free_mb INTEGER DEFAULT 0")
    if "vram_total_mb" not in ncols:
        db.execute("ALTER TABLE pool_nodes ADD COLUMN vram_total_mb INTEGER DEFAULT 0")
    db.commit()


def _migrate_v4(db):
    """Add device identity + trust columns (safe for existing DBs)."""
    ncols = [r[1] for r in db.execute("PRAGMA table_info(pool_nodes)").fetchall()]
    if "device_hash" not in ncols:
        db.execute("ALTER TABLE pool_nodes ADD COLUMN device_hash TEXT")
    if "genesis_hash" not in ncols:
        db.execute("ALTER TABLE pool_nodes ADD COLUMN genesis_hash TEXT")
    if "trust_score" not in ncols:
        db.execute("ALTER TABLE pool_nodes ADD COLUMN trust_score INTEGER DEFAULT 100")
    if "last_chain_hash" not in ncols:
        db.execute("ALTER TABLE pool_nodes ADD COLUMN last_chain_hash TEXT")
    # earnings table
    db.execute("""
    CREATE TABLE IF NOT EXISTS node_earnings (
        node_id      TEXT NOT NULL,
        job_id       TEXT NOT NULL,
        znixz_amount REAL DEFAULT 0,
        vram_seconds REAL DEFAULT 0,
        earned_at    INTEGER,
        PRIMARY KEY (node_id, job_id)
    )
    """)
    db.commit()


def init_schema():
    with _conn() as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
        CREATE TABLE IF NOT EXISTS pool_nodes (
            node_id      TEXT PRIMARY KEY,
            name         TEXT NOT NULL,
            host         TEXT NOT NULL,
            port         INTEGER DEFAULT 11434,
            gpu_type     TEXT,                   -- e.g. "RTX 3090 Ti"
            vram_gb      INTEGER DEFAULT 0,
            vram_total_mb INTEGER DEFAULT 0,    -- total VRAM in MiB
            vram_free_mb  INTEGER DEFAULT 0,    -- currently free VRAM in MiB
            status       TEXT DEFAULT 'active',  -- active | busy | offline | drained
            last_seen    INTEGER,
            created_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_nodes_status ON pool_nodes(status);

        CREATE TABLE IF NOT EXISTS pool_jobs (
            job_id       TEXT PRIMARY KEY,
            node_id      TEXT,
            job_type     TEXT DEFAULT 'inference', -- inference | comfyui | blender
            model_id     TEXT,
            prompt       TEXT,
            system_prompt TEXT,
            max_tokens   INTEGER DEFAULT 512,
            temperature  REAL DEFAULT 0.7,
            payload      TEXT,                   -- JSON workflow/scene for render jobs
            output_url   TEXT,                   -- path to generated file
            status       TEXT DEFAULT 'queued',  -- queued | running | done | failed | cancelled
            result_json  TEXT,                   -- JSON {text, tokens, duration_ms} or {outputs}
            error        TEXT,
            created_at   INTEGER,
            started_at   INTEGER,
            finished_at  INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_status ON pool_jobs(status);
        CREATE INDEX IF NOT EXISTS idx_jobs_node  ON pool_jobs(node_id);
        CREATE INDEX IF NOT EXISTS idx_jobs_type  ON pool_jobs(job_type);
        """)
        db.commit()
        _migrate_v2(db)
        _migrate_v3(db)
        _migrate_v4(db)
        _migrate_trust_v2(db)


def _vram_map() -> dict:
    """VRAM estimates (MiB) for known model families."""
    return {
        "qwen3.5:0.8b": 512,
        "qwen3.5:14b": 8192,
        "qwen3.5:27b": 16384,
        "qwen3.5:32b": 24576,
        "qwen2.5:7b": 4096,
        "qwen2.5:14b": 8192,
        "qwen2.5:32b": 24576,
        "llama3.2:latest": 4096,
        "llama3.2:3b": 2048,
        "llama3.1:8b": 6144,
        "llama3.1:70b": 43008,
        "deepseek-r1:14b": 8192,
        "nomic-embed-text": 256,
    }


def estimate_vram(model_id: str, job_type: str = "inference", payload: dict = None) -> int:
    """Return estimated VRAM (MiB) for a model + job type."""
    vmap = _vram_map()
    # Exact match
    if model_id in vmap:
        return vmap[model_id]
    # Prefix match
    for k, v in vmap.items():
        if model_id.startswith(k.replace(":latest", "").split(":")[0]):
            return v
    # Render job payload → estimate from resolution / nodes
    if job_type in ("comfyui", "blender") and payload:
        w = payload.get("width", 512)
        h = payload.get("height", 512)
        steps = payload.get("steps", 20)
        est = int((w * h * steps) / (512 * 512 * 20) * 8192)  # baseline 8GB at 512x512/20
        return min(est, 45000)
    return 4096  # default inference baseline




def _migrate_trust_v2(db):
    """Foreign-node trust layer (2026-08-18): node keys + foreign flags."""
    cols = {r[1] for r in db.execute("PRAGMA table_info(pool_nodes)").fetchall()}
    if "api_key" not in cols:
        db.execute("ALTER TABLE pool_nodes ADD COLUMN api_key TEXT")
    if "is_foreign" not in cols:
        # "foreign" is a SQLite reserved word — the column is is_foreign.
        db.execute("ALTER TABLE pool_nodes ADD COLUMN is_foreign INTEGER DEFAULT 0")
    db.execute("""CREATE TABLE IF NOT EXISTS pool_node_keys (
        key         TEXT PRIMARY KEY,
        label       TEXT,
        created_at  INTEGER,
        revoked     INTEGER DEFAULT 0
    )""")
    db.commit()

def register_node(name, host, port=11434, gpu_type="", vram_gb=0, vram_total_mb=0, vram_free_mb=0,
                   api_key=None, is_foreign=False, device_hash=None, genesis_hash=None, trust_score=100):
    init_schema()
    now = int(time.time())
    nid = "node-" + uuid.uuid4().hex[:8]
    vtot = vram_total_mb or (vram_gb * 1024)
    vfree = vram_free_mb or vtot
    with _conn() as db:
        cols = {r[1] for r in db.execute("PRAGMA table_info(pool_nodes)").fetchall()}
        # Build dynamic insert to handle missing columns gracefully
        fields = ["node_id","name","host","port","gpu_type","vram_gb","vram_total_mb","vram_free_mb","last_seen","created_at"]
        values = [nid, name, host, port, gpu_type, vram_gb, vtot, vfree, now, now]
        if "api_key" in cols:
            fields += ["api_key","is_foreign"]
            values += [api_key, 1 if is_foreign else 0]
        if "device_hash" in cols and device_hash:
            fields += ["device_hash","genesis_hash","trust_score"]
            values += [device_hash, genesis_hash, trust_score]
        sql = f"INSERT INTO pool_nodes ({','.join(fields)}) VALUES ({','.join(['?']*len(fields))})"
        db.execute(sql, values)
        db.commit()
    return nid


def update_node_vram(node_id, free_mb=None, total_mb=None):
    """Heartbeat caller reports current VRAM availability."""
    init_schema()
    with _conn() as db:
        if total_mb is not None:
            db.execute("UPDATE pool_nodes SET vram_total_mb=?, vram_free_mb=? WHERE node_id=?",
                       (total_mb, free_mb, node_id))
        elif free_mb is not None:
            db.execute("UPDATE pool_nodes SET vram_free_mb=? WHERE node_id=?", (free_mb, node_id))
        db.commit()


def list_nodes_with_vram(status=None):
    """List nodes with a vram_util_pct field computed on the fly."""
    init_schema()
    rows = list_nodes(status)
    for r in rows:
        tot = r.get("vram_total_mb") or 1
        free = r.get("vram_free_mb") or 0
        r["vram_util_pct"] = round((1 - free / tot) * 100, 1)
    return rows


def _best_node_for(vram_need_mb: int):
    """Pick the active node with most free VRAM that satisfies the requirement."""
    with _conn() as db:
        db.row_factory = sqlite3.Row
        row = db.execute("""
            SELECT * FROM pool_nodes
            WHERE status='active' AND vram_free_mb >= ?
            ORDER BY vram_free_mb DESC LIMIT 1
        """, (vram_need_mb,)).fetchone()
        return _rowdict(row) if row else None


def list_nodes(status=None):
    init_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        q = "SELECT * FROM pool_nodes"
        args = []
        if status:
            q += " WHERE status=?"
            args.append(status)
        q += " ORDER BY created_at DESC"
        rows = db.execute(q, args).fetchall()
        return [_rowdict(r) for r in rows]


def heartbeat_node(node_id, last_chain_hash=None, vram_free_mb=None):
    init_schema()
    now = int(time.time())
    with _conn() as db:
        if last_chain_hash is not None and vram_free_mb is not None:
            db.execute(
                "UPDATE pool_nodes SET last_seen=?, status='active', last_chain_hash=?, vram_free_mb=? WHERE node_id=?",
                (now, last_chain_hash, vram_free_mb, node_id)
            )
        elif last_chain_hash is not None:
            db.execute(
                "UPDATE pool_nodes SET last_seen=?, status='active', last_chain_hash=? WHERE node_id=?",
                (now, last_chain_hash, node_id)
            )
        else:
            db.execute(
                "UPDATE pool_nodes SET last_seen=?, status='active' WHERE node_id=?",
                (now, node_id)
            )
        db.commit()


def set_node_status(node_id, status):
    init_schema()
    with _conn() as db:
        db.execute("UPDATE pool_nodes SET status=? WHERE node_id=?", (status, node_id))
        db.commit()


def submit_job(model_id, prompt, system_prompt="", max_tokens=512, temperature=0.7):
    init_schema()
    now = int(time.time())
    jid = "job-" + uuid.uuid4().hex[:10]
    vram = estimate_vram(model_id, "inference")
    with _conn() as db:
        db.execute("""
            INSERT INTO pool_jobs (job_id, job_type, model_id, prompt, system_prompt, max_tokens, temperature,
                                   vram_estimate_mb, status, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
        """, (jid, "inference", model_id, prompt, system_prompt, max_tokens, temperature, vram, "queued", now))
        db.commit()
    return jid


def submit_render_job(job_type, payload, model_id=""):
    """Submit a ComfyUI or Blender render job.
    job_type: 'comfyui' | 'blender'
    payload: JSON dict (ComfyUI workflow or Blender scene spec)
    """
    init_schema()
    now = int(time.time())
    jid = "job-" + uuid.uuid4().hex[:10]
    payload_json = json.dumps(payload) if isinstance(payload, dict) else str(payload)
    vram = estimate_vram(model_id or "", job_type, payload)
    with _conn() as db:
        db.execute("""
            INSERT INTO pool_jobs (job_id, job_type, model_id, payload, vram_estimate_mb, status, created_at)
            VALUES (?,?,?,?,?,?,?)
        """, (jid, job_type, model_id, payload_json, vram, "queued", now))
        db.commit()
    return jid


def schedule_job(job_id):
    """Pick the best node for a queued job, assign it, and return the node."""
    init_schema()
    job = get_job(job_id)
    if not job or job["status"] != "queued":
        return None
    need = job.get("vram_estimate_mb") or 4096
    node = _best_node_for(need)
    if not node:
        return None
    now = int(time.time())
    with _conn() as db:
        db.execute("UPDATE pool_jobs SET node_id=?, status='running', started_at=? WHERE job_id=?",
                   (node["node_id"], now, job_id))
        db.execute("UPDATE pool_nodes SET status='busy', vram_free_mb=max(0,vram_free_mb-?) WHERE node_id=?",
                   (need, node["node_id"]))
        db.commit()
    return node


def claim_job(node_id):
    """Worker calls this to grab the oldest queued job."""
    init_schema()
    now = int(time.time())
    with _conn() as db:
        db.row_factory = sqlite3.Row
        # Pick oldest queued job
        row = db.execute(
            "SELECT * FROM pool_jobs WHERE status='queued' ORDER BY created_at ASC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        job = _rowdict(row)
        db.execute("UPDATE pool_jobs SET node_id=?, status='running', started_at=? WHERE job_id=?",
                   (node_id, now, job["job_id"]))
        db.execute("UPDATE pool_nodes SET status='busy' WHERE node_id=?", (node_id,))
        db.commit()
        return job


def complete_job(job_id, result_json=None, error=None):
    init_schema()
    now = int(time.time())
    with _conn() as db:
        db.execute("UPDATE pool_jobs SET status=?, result_json=?, error=?, finished_at=? WHERE job_id=?",
                   ("done" if not error else "failed", result_json, error, now, job_id))
        # Free node
        row = db.execute("SELECT node_id FROM pool_jobs WHERE job_id=?", (job_id,)).fetchone()
        if row and row[0]:
            db.execute("UPDATE pool_nodes SET status='active' WHERE node_id=?", (row[0],))
        db.commit()


def get_job(job_id):
    init_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM pool_jobs WHERE job_id=?", (job_id,)).fetchone()
        return _rowdict(row) if row else None


def list_jobs(status=None, limit=50, offset=0):
    init_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        q = "SELECT * FROM pool_jobs"
        args = []
        if status:
            q += " WHERE status=?"
            args.append(status)
        q += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        args.extend([limit, offset])
        rows = db.execute(q, args).fetchall()
        return [_rowdict(r) for r in rows]


def seed_demo():
    init_schema()
    if list_nodes():
        return
    n1 = register_node("z21-local-3090ti", "127.0.0.1", 11434, gpu_type="NVIDIA RTX 3090 Ti", vram_gb=24, vram_total_mb=24576, vram_free_mb=16384)
    n2 = register_node("z21-local-3090ti-2", "127.0.0.1", 11435, gpu_type="NVIDIA RTX 3090 Ti", vram_gb=24, vram_total_mb=24576, vram_free_mb=20480)
    submit_job("qwen2.5:7b", "Explain the concept of recursive scope architecture in one paragraph.")
    submit_job("llama3.2:latest", "Write a haiku about GPU pools.")
    print("Seeded GPU pool:", len(list_nodes()), "nodes,", len(list_jobs()), "jobs.")


if __name__ == "__main__":
    seed_demo()


# ── Foreign-node trust layer (2026-08-18) ───────────────────────────────────

def issue_node_key(label=""):
    """Issue a node key. Once any key exists, foreign registration REQUIRES one —
    the pool closes to keyless outsiders the moment the first key is issued."""
    init_schema()
    key = "nk-" + uuid.uuid4().hex + uuid.uuid4().hex[:8]
    with _conn() as db:
        db.execute("INSERT INTO pool_node_keys (key, label, created_at) VALUES (?,?,?)",
                   (key, label, int(time.time())))
        db.commit()
    return {"ok": True, "key": key, "label": label}


def validate_node_key(key):
    if not key:
        return False
    init_schema()
    with _conn() as db:
        r = db.execute("SELECT 1 FROM pool_node_keys WHERE key=? AND revoked=0", (key,)).fetchone()
        return bool(r)


def keys_exist():
    init_schema()
    with _conn() as db:
        return bool(db.execute("SELECT 1 FROM pool_node_keys WHERE revoked=0 LIMIT 1").fetchone())
