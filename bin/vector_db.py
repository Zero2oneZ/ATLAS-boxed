#!/usr/bin/env python3
"""ATLAS vector_db — per-folder sqlite-vec store + sentence-transformer embeddings.

Phase 9 (PLAN_presentation_layer.md): each folder gets a private vector index at
/data/atlas-vector/<tenant>/<folder_id>.sqlite. Chunks are 1000-char windows w/
200-char overlap pulled from artifact.extracted.text. Embeddings via
sentence-transformers (all-MiniLM-L6-v2, 384-dim, ~80 MB on first download).

Graceful degradation: if either dep is unavailable, vector_query returns empty +
a warning, and vector_index silently no-ops. The rest of ATLAS is unaffected.
"""
import glob, hashlib, json, os, sqlite3, struct, threading, time

# Where the per-tier sqlite files live.
#   Project tier: /data/atlas-vector/<tenant>/project/<folder_id>.sqlite
#   Chat tier:    /data/atlas-vector/<tenant>/chat/<chat_name>.sqlite
#   Agent tier:   /data/atlas-vector/<tenant>/agent/<agent_id>.sqlite
#
# Week 3 Task 10 (2026-06-17): scope-keyspace extension — nested vector stores
# `project : chat : agent` per atlas-tiered-rag.md. Retrieval cascades
# narrowest-first (agent → chat → project). Backward compat: legacy
# `vector_open(folder_id)` still works (routes through `vector_open_scope`
# with scope='project').
VECTOR_ROOT = "/data/atlas-vector"
_VEC_LOCK = threading.RLock()
_VEC_CONNS = {}            # (tenant, scope, scope_id) -> sqlite3.Connection

# Tier vocabulary — keep tight so retrieval cascade is deterministic.
SCOPE_PROJECT = "project"  # per-folder (legacy = folder_id)
SCOPE_CHAT    = "chat"     # per-chat scratchpad
SCOPE_AGENT   = "agent"    # per-spawned-agent scratchpad
VALID_SCOPES  = (SCOPE_PROJECT, SCOPE_CHAT, SCOPE_AGENT)
_MODEL = None              # sentence-transformers model (lazy-loaded)
_MODEL_NAME = "all-MiniLM-L6-v2"
_DIM = 384
_MODEL_LOCK = threading.Lock()

# ─── dep probes (don't import at module load; defer to first call so server.py
# survives even if these libs aren't installed) ─────────────────────────────
def _have_sqlite_vec():
    try:
        import sqlite_vec  # noqa: F401
        return True
    except Exception:
        return False

def _have_sentence_transformers():
    try:
        import sentence_transformers  # noqa: F401
        return True
    except Exception:
        return False


def _atlas_root():
    """Match server.py's ATLAS constant without importing it (circular-import-safe)."""
    return "/data/Projects/ATLAS"

def _artifact_load(aid):
    """Read an artifact JSON without depending on server.py."""
    p = f"{_atlas_root()}/artifacts/{aid}.json"
    try:
        with open(p) as g: return json.load(g)
    except Exception:
        return None

def _artifact_update(aid, fn):
    p = f"{_atlas_root()}/artifacts/{aid}.json"
    try:
        with open(p) as g: a = json.load(g)
    except Exception: return None
    fn(a)
    a["updated_at"] = int(time.time())
    tmp = p + ".tmp"
    with open(tmp, "w") as g: g.write(json.dumps(a, indent=2, default=str))
    os.replace(tmp, p)
    return a

def _folder_tenant(folder_id):
    """Resolve folder.tenant for the path layout. Falls back to 'main'."""
    p = f"{_atlas_root()}/folders/{folder_id}.json"
    try:
        with open(p) as g: return (json.load(g).get("tenant") or "main")
    except Exception:
        return "main"

def _safe(s, default="x"):
    s = "".join(ch for ch in (s or "") if ch.isalnum() or ch in "-_")[:40]
    return s or default

def _db_path(folder_id):
    """Legacy per-folder path. Routes through the new scope-keyed layout.
    Kept for backward compat with vector_open(folder_id) callers."""
    tenant = _safe(_folder_tenant(folder_id), "main")
    return _db_path_scope(tenant, SCOPE_PROJECT, folder_id)

def _db_path_scope(tenant, scope, scope_id):
    """Scope-aware DB path: /data/atlas-vector/<tenant>/<scope>/<scope_id>.sqlite"""
    t = _safe(tenant, "main")
    s = scope if scope in VALID_SCOPES else SCOPE_PROJECT
    sid = _safe(scope_id, s)
    d = f"{VECTOR_ROOT}/{t}/{s}"
    os.makedirs(d, exist_ok=True)
    return f"{d}/{sid}.sqlite"

# ─── model lazy-load ───────────────────────────────────────────────────────
def _model():
    global _MODEL
    with _MODEL_LOCK:
        if _MODEL is not None: return _MODEL
        if not _have_sentence_transformers(): return None
        try:
            from sentence_transformers import SentenceTransformer
            _MODEL = SentenceTransformer(_MODEL_NAME)
            return _MODEL
        except Exception as e:
            print(f"[vector_db] model load failed: {e}")
            return None

def _embed(texts):
    """List[str] -> List[List[float]] of length _DIM. None if model unavailable."""
    m = _model()
    if m is None: return None
    try:
        v = m.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        # ensure plain python lists for sqlite blob serialization
        return [list(map(float, row)) for row in v]
    except Exception as e:
        print(f"[vector_db] embed failed: {e}")
        return None

def _vec_to_blob(v):
    """sqlite-vec accepts raw little-endian float32 blobs OR JSON strings."""
    return struct.pack(f"{_DIM}f", *v)

# ─── connection management ────────────────────────────────────────────────
def vector_open(folder_id):
    """Open/create the per-folder sqlite-vec DB. Backward-compat wrapper —
    routes through vector_open_scope with scope=project. Returns the
    connection or None."""
    tenant = _folder_tenant(folder_id)
    return vector_open_scope(tenant, SCOPE_PROJECT, folder_id)

def vector_open_scope(tenant, scope, scope_id):
    """Open/create the sqlite-vec DB for a (tenant, scope, scope_id) keyspace.
    Returns the connection or None on dep failure. Tier-aware:
      scope=project → per-folder (legacy semantics)
      scope=chat    → per-chat scratchpad (Week 3 Task 10 addition)
      scope=agent   → per-spawned-agent scratchpad (Week 3 Task 10 addition)
    """
    if not _have_sqlite_vec(): return None
    if scope not in VALID_SCOPES: scope = SCOPE_PROJECT
    key = (_safe(tenant, "main"), scope, _safe(scope_id, scope))
    with _VEC_LOCK:
        c = _VEC_CONNS.get(key)
        if c is not None: return c
        import sqlite_vec
        path = _db_path_scope(tenant, scope, scope_id)
        con = sqlite3.connect(path, check_same_thread=False)
        con.enable_load_extension(True)
        try:
            sqlite_vec.load(con)
        except Exception as e:
            print(f"[vector_db] failed to load sqlite-vec extension: {e}")
            try: con.close()
            except Exception: pass
            return None
        con.enable_load_extension(False)
        # vec0 virtual table for vectors + a sidecar metadata table.
        # `artifact_id` doubles as a generic source key — for chat/agent tiers
        # the format is "chat:<chat_name>:<turn_idx>" / "agent:<agent_id>:<turn_idx>"
        # so a single schema works across all tiers.
        con.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING vec0(embedding float[{_DIM}])")
        con.execute("""CREATE TABLE IF NOT EXISTS chunk_meta(
            rowid INTEGER PRIMARY KEY,
            artifact_id TEXT,
            chunk_idx INTEGER,
            source_path TEXT,
            text TEXT,
            ts INTEGER)""")
        con.execute("CREATE INDEX IF NOT EXISTS chunk_meta_aid ON chunk_meta(artifact_id)")
        con.commit()
        _VEC_CONNS[key] = con
        return con

# ─── chunking ──────────────────────────────────────────────────────────────
def _chunk_text(text, window=1000, overlap=200):
    text = text or ""
    if not text: return []
    out = []; i = 0; n = len(text)
    step = max(1, window - overlap)
    while i < n:
        out.append(text[i:i+window])
        if i + window >= n: break
        i += step
    return out

# ─── public API ────────────────────────────────────────────────────────────
def vector_index(folder_id, artifact_id):
    """Chunk + embed + upsert one artifact into the folder's vec index.
    Returns {ok, chunks, reason?}.
    """
    if not _have_sqlite_vec():
        return {"ok": False, "chunks": 0, "reason": "sqlite-vec not installed"}
    a = _artifact_load(artifact_id)
    if not a:
        return {"ok": False, "chunks": 0, "reason": "artifact not found"}
    text = ((a.get("extracted") or {}).get("text") or "")
    if not text.strip():
        return {"ok": False, "chunks": 0, "reason": "no extracted text"}
    con = vector_open(folder_id)
    if con is None:
        return {"ok": False, "chunks": 0, "reason": "could not open vector db"}
    chunks = _chunk_text(text)
    if not chunks:
        return {"ok": False, "chunks": 0, "reason": "no chunks"}
    embeds = _embed(chunks)
    if embeds is None:
        return {"ok": False, "chunks": 0, "reason": "embedding model unavailable"}
    src_path = a.get("path") or ""
    now = int(time.time())
    with _VEC_LOCK:
        # remove prior chunks for this artifact (re-index idempotency)
        rows = con.execute("SELECT rowid FROM chunk_meta WHERE artifact_id=?",
                           (artifact_id,)).fetchall()
        for (rid,) in rows:
            con.execute("DELETE FROM chunks WHERE rowid=?", (rid,))
            con.execute("DELETE FROM chunk_meta WHERE rowid=?", (rid,))
        # insert new
        for idx, (chunk, vec) in enumerate(zip(chunks, embeds)):
            cur = con.execute("INSERT INTO chunk_meta(artifact_id, chunk_idx, source_path, text, ts) VALUES (?,?,?,?,?)",
                              (artifact_id, idx, src_path, chunk, now))
            rid = cur.lastrowid
            con.execute("INSERT INTO chunks(rowid, embedding) VALUES (?, ?)",
                        (rid, _vec_to_blob(vec)))
        con.commit()
    # stamp the artifact with its embedding_ref
    def _put(art):
        art["embedding_ref"] = f"vector:{folder_id}:{artifact_id}"
        art.setdefault("events", []).append(
            {"ts": now, "kind": "vector_indexed", "chunks": len(chunks),
             "folder": folder_id})
    _artifact_update(artifact_id, _put)
    return {"ok": True, "chunks": len(chunks)}

def vector_query(folder_id, query, top_k=5, scope="local", tenant=None):
    """Embed `query`, run cosine top-k on the folder's vec0 table.
    scope='global' currently behaves as 'local' (Phase 11+ will pool across folders).
    Returns {hits:[{artifact_id, chunk_idx, text, score, source_path}], scope, warning?}.

    Week 3 tenant audit (2026-06-17): accepts `tenant` for audit-trail metadata.
    Semantic enforcement (verify the caller's tenant owns the folder) happens
    in the server.py wrapper via `_assert_folder_in_tenant()`. Trollz fork
    (Week 5B) adds Postgres RLS that makes this defense-in-depth.
    """
    if not _have_sqlite_vec():
        return {"hits": [], "scope": scope, "warning": "sqlite-vec not installed"}
    con = vector_open(folder_id)
    if con is None:
        return {"hits": [], "scope": scope, "warning": "vector db unavailable"}
    embeds = _embed([query or ""])
    if embeds is None:
        return {"hits": [], "scope": scope, "warning": "embedding model unavailable"}
    qvec = _vec_to_blob(embeds[0])
    top_k = max(1, min(int(top_k or 5), 50))
    try:
        with _VEC_LOCK:
            rows = con.execute(
                "SELECT chunks.rowid, distance FROM chunks "
                "WHERE embedding MATCH ? AND k = ? ORDER BY distance",
                (qvec, top_k)).fetchall()
    except Exception as e:
        return {"hits": [], "scope": scope, "warning": f"vec match failed: {e}"}
    hits = []
    for rid, dist in rows:
        meta = con.execute("SELECT artifact_id, chunk_idx, source_path, text FROM chunk_meta WHERE rowid=?",
                           (rid,)).fetchone()
        if not meta: continue
        aid, cidx, spath, txt = meta
        # sqlite-vec returns L2 distance for normalized vectors; cosine = 1 - L2^2/2
        score = float(1.0 - (float(dist) ** 2) / 2.0)
        hits.append({"artifact_id": aid, "chunk_idx": cidx, "text": txt,
                     "source_path": spath, "score": score})
    return {"hits": hits, "scope": scope}

def vector_stats(folder_id):
    """Quick stats for the folder vec store."""
    out = {"chunks": 0, "artifacts_indexed": 0, "db_size_bytes": 0,
           "last_indexed_at": None}
    path = _db_path(folder_id)
    if os.path.isfile(path):
        try: out["db_size_bytes"] = os.path.getsize(path)
        except Exception: pass
    if not _have_sqlite_vec():
        out["warning"] = "sqlite-vec not installed"
        return out
    con = vector_open(folder_id)
    if con is None:
        out["warning"] = "vector db unavailable"
        return out
    try:
        with _VEC_LOCK:
            row = con.execute("SELECT COUNT(*), COUNT(DISTINCT artifact_id), MAX(ts) FROM chunk_meta").fetchone()
            if row:
                out["chunks"] = int(row[0] or 0)
                out["artifacts_indexed"] = int(row[1] or 0)
                out["last_indexed_at"] = int(row[2]) if row[2] is not None else None
    except Exception as e:
        out["warning"] = f"stats query failed: {e}"
    return out

def vector_reindex_folder(folder_id):
    """Walk all artifacts in folder, run vector_index on those w/ non-empty text.
    Returns summary dict. Intended for background thread use."""
    indexed = 0; skipped = 0; errors = 0
    pattern = f"{_atlas_root()}/artifacts/*.json"
    for p in glob.glob(pattern):
        try:
            with open(p) as g: a = json.load(g)
        except Exception:
            errors += 1; continue
        if (a.get("folder_id") or None) != folder_id: continue
        text = ((a.get("extracted") or {}).get("text") or "").strip()
        if not text:
            skipped += 1; continue
        res = vector_index(folder_id, a["id"])
        if res.get("ok"): indexed += 1
        else: errors += 1
    return {"ok": True, "folder": folder_id, "indexed": indexed,
            "skipped_no_text": skipped, "errors": errors}

# ═════════════════════════════════════════════════════════════════════════════
# Week 3 · Task 10 — scope-keyspace public API
#
# Tiered RAG per `atlas-tiered-rag.md`:
#   agent (narrowest) → chat → project (widest)
# Retrieval cascades narrowest-first; the Cascade engine (Week 3 #12/13) sits
# on top of this layer. Promotion (Week 5A) compresses agent → chat → project
# via CODIE; placeholder shipped here for the wiring.
# ═════════════════════════════════════════════════════════════════════════════

def vector_index_text(tenant, scope, scope_id, source_key, text, source_path=""):
    """Chunk + embed + upsert raw text into the (tenant, scope, scope_id) index.

    Distinct from `vector_index(folder_id, artifact_id)` which pulls text from
    an artifact JSON. This one accepts text directly — used by chat/agent tiers
    for ephemeral scratchpad content (user messages, agent thoughts, etc).

    `source_key` is a stable identifier for re-indexing idempotency. For chat
    tier use `chat:<chat_name>:<turn_idx>`. For agent tier use
    `agent:<agent_id>:<step_idx>`. Re-indexing the same source_key replaces
    its prior chunks.

    Returns {ok, chunks, reason?}.
    """
    if not _have_sqlite_vec():
        return {"ok": False, "chunks": 0, "reason": "sqlite-vec not installed"}
    if not text or not text.strip():
        return {"ok": False, "chunks": 0, "reason": "no text"}
    con = vector_open_scope(tenant, scope, scope_id)
    if con is None:
        return {"ok": False, "chunks": 0, "reason": "could not open vector db"}
    chunks = _chunk_text(text)
    if not chunks:
        return {"ok": False, "chunks": 0, "reason": "no chunks"}
    embeds = _embed(chunks)
    if embeds is None:
        return {"ok": False, "chunks": 0, "reason": "embedding model unavailable"}
    now = int(time.time())
    with _VEC_LOCK:
        rows = con.execute("SELECT rowid FROM chunk_meta WHERE artifact_id=?",
                           (source_key,)).fetchall()
        for (rid,) in rows:
            con.execute("DELETE FROM chunks WHERE rowid=?", (rid,))
            con.execute("DELETE FROM chunk_meta WHERE rowid=?", (rid,))
        for idx, (chunk, vec) in enumerate(zip(chunks, embeds)):
            cur = con.execute(
                "INSERT INTO chunk_meta(artifact_id, chunk_idx, source_path, text, ts) VALUES (?,?,?,?,?)",
                (source_key, idx, source_path or "", chunk, now))
            rid = cur.lastrowid
            con.execute("INSERT INTO chunks(rowid, embedding) VALUES (?, ?)",
                        (rid, _vec_to_blob(vec)))
        con.commit()
    return {"ok": True, "chunks": len(chunks), "source_key": source_key,
            "scope": scope, "scope_id": scope_id}

def vector_query_scope(tenant, scope, scope_id, query, top_k=5):
    """Embed `query` + cosine top-k against a single (tenant, scope, scope_id) index.
    Returns {hits, scope_key, warning?}. Used as the building block for cascade.
    """
    if not _have_sqlite_vec():
        return {"hits": [], "warning": "sqlite-vec not installed"}
    con = vector_open_scope(tenant, scope, scope_id)
    if con is None:
        return {"hits": [], "warning": "vector db unavailable"}
    embeds = _embed([query or ""])
    if embeds is None:
        return {"hits": [], "warning": "embedding model unavailable"}
    qvec = _vec_to_blob(embeds[0])
    top_k = max(1, min(int(top_k or 5), 50))
    try:
        with _VEC_LOCK:
            rows = con.execute(
                "SELECT chunks.rowid, distance FROM chunks "
                "WHERE embedding MATCH ? AND k = ? ORDER BY distance",
                (qvec, top_k)).fetchall()
    except Exception as e:
        return {"hits": [], "warning": f"vec match failed: {e}"}
    hits = []
    for rid, dist in rows:
        meta = con.execute(
            "SELECT artifact_id, chunk_idx, source_path, text FROM chunk_meta WHERE rowid=?",
            (rid,)).fetchone()
        if not meta: continue
        aid, cidx, spath, txt = meta
        score = float(1.0 - (float(dist) ** 2) / 2.0)
        hits.append({
            "source_key": aid, "artifact_id": aid,  # both for back-compat
            "chunk_idx": cidx, "text": txt, "source_path": spath,
            "score": score, "scope": scope, "scope_id": scope_id,
        })
    return {"hits": hits, "scope_key": f"{tenant}:{scope}:{scope_id}"}

def vector_query_cascade(tenant, agent_id=None, chat_name=None, folder_id=None,
                          query="", top_k=10, budget=None):
    """Tiered RAG retrieval — narrowest-first cascade across agent → chat → project.

    Each tier contributes a slice of `top_k` per the budget. Default budget
    is 50/30/20 (agent/chat/project) — heavily favors recent / local context.
    Returns merged {hits, by_tier, warnings}.

    For Cascade Stage-2 (Context Discipline), this is the "BARF cascade" with
    tenant filter on every layer. When BS-Artisan BARF lands (Task 13), it
    replaces this for the Stage-2 retrieval; this stays as the simpler
    fallback for direct doc-context recall.
    """
    if budget is None:
        budget = {"agent": 0.5, "chat": 0.3, "project": 0.2}
    top_k = max(1, min(int(top_k or 10), 100))
    splits = {
        "agent":   max(1, int(round(top_k * budget.get("agent",  0.5)))),
        "chat":    max(1, int(round(top_k * budget.get("chat",   0.3)))),
        "project": max(1, int(round(top_k * budget.get("project",0.2)))),
    }
    out = {"hits": [], "by_tier": {}, "warnings": []}
    if agent_id:
        r = vector_query_scope(tenant, SCOPE_AGENT, agent_id, query, top_k=splits["agent"])
        out["by_tier"]["agent"] = r.get("hits", [])
        if r.get("warning"): out["warnings"].append(f"agent: {r['warning']}")
        out["hits"].extend(out["by_tier"]["agent"])
    if chat_name:
        r = vector_query_scope(tenant, SCOPE_CHAT, chat_name, query, top_k=splits["chat"])
        out["by_tier"]["chat"] = r.get("hits", [])
        if r.get("warning"): out["warnings"].append(f"chat: {r['warning']}")
        out["hits"].extend(out["by_tier"]["chat"])
    if folder_id:
        r = vector_query_scope(tenant, SCOPE_PROJECT, folder_id, query, top_k=splits["project"])
        out["by_tier"]["project"] = r.get("hits", [])
        if r.get("warning"): out["warnings"].append(f"project: {r['warning']}")
        out["hits"].extend(out["by_tier"]["project"])
    # Final re-sort by score across tiers (narrowest tier ties win)
    out["hits"].sort(key=lambda h: (-h.get("score", 0), {
        "agent": 0, "chat": 1, "project": 2
    }.get(h.get("scope"), 3)))
    out["hits"] = out["hits"][:top_k]
    return out

def vector_clear_scope(tenant, scope, scope_id):
    """Drop all chunks for a (tenant, scope, scope_id) keyspace. Used when a
    chat is archived or an agent is finalized (after promotion runs)."""
    if not _have_sqlite_vec():
        return {"ok": False, "reason": "sqlite-vec not installed"}
    con = vector_open_scope(tenant, scope, scope_id)
    if con is None:
        return {"ok": False, "reason": "could not open vector db"}
    with _VEC_LOCK:
        con.execute("DELETE FROM chunks")
        con.execute("DELETE FROM chunk_meta")
        con.commit()
    return {"ok": True, "scope_key": f"{tenant}:{scope}:{scope_id}"}

def promote_chat_to_project(tenant, chat_name, folder_id, top_k=10, min_score=0.5):
    """Stub for Week 5A CODIE-compressed promotion.

    Phase 1 (this ship): pulls the top-K highest-scored chunks from the
    chat-tier index and re-indexes them into the project-tier folder with
    a `chat-promoted:` source_key prefix. No CODIE compression yet — just
    raw copy.

    Phase 2 (Week 5A): wraps each chunk in `gently_codie::squeeze` before
    re-indexing, so the project tier holds compressed representations
    (saves storage + token cost on subsequent recall).

    Phase 3 (Week 5A+): adds drift detection (don't promote near-duplicates)
    and decay schedule (older promoted chunks fade).
    """
    if not _have_sqlite_vec():
        return {"ok": False, "reason": "sqlite-vec not installed"}
    con = vector_open_scope(tenant, SCOPE_CHAT, chat_name)
    if con is None:
        return {"ok": False, "reason": "could not open chat-tier db"}
    # Pull all chunks; simple top-by-recency for Phase 1 (no score selection
    # since there's no query — the entire chat tier is "important").
    with _VEC_LOCK:
        rows = con.execute(
            "SELECT artifact_id, chunk_idx, source_path, text, ts FROM chunk_meta "
            "ORDER BY ts DESC LIMIT ?",
            (max(1, min(int(top_k), 100)),)).fetchall()
    promoted = 0
    for (aid, cidx, spath, txt, ts) in rows:
        if not txt or len(txt.strip()) < 20: continue
        source_key = f"chat-promoted:{chat_name}:{aid}:{cidx}"
        # Pulled from chat tier; could be raw user message OR agent reply.
        # No CODIE yet — direct re-index into project tier.
        r = vector_index_text(tenant, SCOPE_PROJECT, folder_id,
                              source_key, txt, source_path=spath or f"chat:{chat_name}")
        if r.get("ok"): promoted += 1
    return {"ok": True, "promoted": promoted, "chat_name": chat_name,
            "folder_id": folder_id, "tenant": tenant}
