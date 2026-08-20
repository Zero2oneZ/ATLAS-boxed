"""rag_bridge — per-user RAG built from frontier-LLM chat history.

Per doctrine `personality-rag-from-chat-history`:
  · ARGUS scrapes claude.ai · chatgpt.com · gemini · perplexity · grok
    using the user's existing cookies (zero credential storage)
  · Each turn pair (user_msg, assistant_msg) becomes one RAG chunk
  · Embedded locally via nomic-embed-text (768-dim · already live on :11434)
  · Stored at .user_rag/<tenant>/ · mode 0o700 · per-tenant isolated
  · Two uses:
      1. "chat with your chat history" (retrieve similar prior turns)
      2. personality-scoped sub-agent commissioning (CLAUDIUS pulls
         vocabulary/tone/topics/opinions to populate sub-agent SPEC)

NEVER transmits the RAG off-device. Queries stay local. Only retrieved
chunks go to local Nano for synthesis. Per-tenant deletion supported.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
import urllib.request
from pathlib import Path
from typing import Optional


ATLAS = Path("/data/Projects/ATLAS")
RAG_ROOT = ATLAS / ".user_rag"
OLLAMA_URL = "http://localhost:11434"
EMBED_MODEL = "nomic-embed-text"
EMBED_DIM = 768


class RagBridgeError(Exception):
    pass


# ─── per-tenant store layout ───────────────────────────────────────


def _tenant_dir(tenant: str) -> Path:
    if not tenant or "/" in tenant or ".." in tenant:
        raise RagBridgeError(f"invalid tenant: {tenant!r}")
    d = RAG_ROOT / tenant
    d.mkdir(parents=True, exist_ok=True)
    try:
        import os
        os.chmod(d, 0o700)
        os.chmod(RAG_ROOT, 0o700)
    except Exception:
        pass
    return d


def _db_path(tenant: str) -> Path:
    return _tenant_dir(tenant) / "chunks.sqlite"


def _ensure_db(tenant: str):
    with sqlite3.connect(_db_path(tenant)) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS chunks (
            chunk_cid       TEXT PRIMARY KEY,
            source          TEXT NOT NULL,         -- claude.ai | chatgpt | gemini | perplexity | grok
            conversation_id TEXT,
            turn_index      INTEGER,
            user_text       TEXT,
            assistant_text  TEXT,
            embedding_blob  BLOB,                  -- packed float32 · 768 dims
            topic_cluster   INTEGER,
            timestamp       INTEGER NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_source ON chunks(source)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_conv ON chunks(conversation_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_cluster ON chunks(topic_cluster)")
        conn.commit()


# ─── embeddings (local · nomic-embed-text via ollama) ─────────────


def embed(text: str) -> list[float]:
    """One embedding · 768-dim · ~50ms warm · returns list[float]."""
    if not text or not text.strip():
        return [0.0] * EMBED_DIM
    body = json.dumps({"model": EMBED_MODEL, "prompt": text}).encode("utf-8")
    req = urllib.request.Request(
        OLLAMA_URL + "/api/embeddings",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            j = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        raise RagBridgeError(f"embed call failed: {e}")
    emb = j.get("embedding")
    if not isinstance(emb, list) or len(emb) != EMBED_DIM:
        raise RagBridgeError(f"unexpected embedding shape: {type(emb)} len={len(emb) if isinstance(emb, list) else '?'}")
    return emb


def _pack(emb: list[float]) -> bytes:
    """Pack 768 floats to bytes via numpy if available · else struct.pack."""
    try:
        import numpy as np
        return np.asarray(emb, dtype="float32").tobytes()
    except ImportError:
        import struct
        return struct.pack(f"<{EMBED_DIM}f", *emb)


def _unpack(blob: bytes) -> list[float]:
    try:
        import numpy as np
        return np.frombuffer(blob, dtype="float32").tolist()
    except ImportError:
        import struct
        return list(struct.unpack(f"<{EMBED_DIM}f", blob))


def _cos(a: list[float], b: list[float]) -> float:
    s = sum(x*y for x, y in zip(a, b))
    na = math.sqrt(sum(x*x for x in a)) or 1.0
    nb = math.sqrt(sum(y*y for y in b)) or 1.0
    return s / (na * nb)


# ─── ingest (one chunk at a time · or batch) ───────────────────────


def _chunk_cid(tenant: str, source: str, conv_id: str, turn_index: int,
               user_text: str, assistant_text: str) -> str:
    payload = json.dumps({
        "tenant": tenant, "source": source, "conv": conv_id,
        "turn":   turn_index, "u": user_text, "a": assistant_text,
    }, sort_keys=True).encode("utf-8")
    try:
        import blake3
        return blake3.blake3(payload).hexdigest()[:32]
    except ImportError:
        return hashlib.sha256(payload).hexdigest()[:32]


def ingest_chunk(
    *,
    tenant: str,
    source: str,
    conversation_id: Optional[str],
    turn_index: int,
    user_text: str,
    assistant_text: str,
    timestamp: Optional[int] = None,
) -> dict:
    if not source or not isinstance(user_text, str) or not isinstance(assistant_text, str):
        raise RagBridgeError("source · user_text · assistant_text required")
    _ensure_db(tenant)
    cid = _chunk_cid(tenant, source, conversation_id or "", turn_index, user_text, assistant_text)
    # Embed the combined (user + assistant) text · captures the question + answer
    combined = f"User: {user_text}\n\nAssistant: {assistant_text}"
    emb = embed(combined[:8000])  # cap input length
    blob = _pack(emb)
    ts = timestamp or int(time.time())
    with sqlite3.connect(_db_path(tenant)) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO chunks "
            "(chunk_cid, source, conversation_id, turn_index, user_text, assistant_text, embedding_blob, timestamp) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, source, conversation_id, turn_index,
             user_text, assistant_text, blob, ts),
        )
        conn.commit()
    return {"chunk_cid": cid, "source": source, "turn_index": turn_index}


def ingest_batch(*, tenant: str, source: str,
                 conversation_id: Optional[str], turns: list[dict]) -> dict:
    """`turns` is a list of {role, text, timestamp?} pairs. We zip user
    → assistant in order. Out-of-order or missing roles get skipped.
    """
    pairs: list[tuple[dict, dict]] = []
    buf_user: Optional[dict] = None
    for t in turns:
        role = (t.get("role") or "").lower()
        if role in ("user", "human"):
            buf_user = t
        elif role in ("assistant", "model", "ai") and buf_user is not None:
            pairs.append((buf_user, t))
            buf_user = None

    ingested: list[str] = []
    for i, (u, a) in enumerate(pairs):
        try:
            r = ingest_chunk(
                tenant=tenant,
                source=source,
                conversation_id=conversation_id,
                turn_index=i,
                user_text=str(u.get("text", "")),
                assistant_text=str(a.get("text", "")),
                timestamp=a.get("timestamp") or u.get("timestamp"),
            )
            ingested.append(r["chunk_cid"])
        except Exception as e:
            continue
    return {"tenant": tenant, "source": source, "ingested": len(ingested),
            "skipped": len(turns) - 2*len(ingested), "chunk_cids": ingested}


# ─── query (similarity search · top-K) ─────────────────────────────


def query(
    *,
    tenant: str,
    text: str,
    k: int = 10,
    sources: Optional[list[str]] = None,
    since: Optional[int] = None,
) -> list[dict]:
    _ensure_db(tenant)
    q_emb = embed(text[:8000])
    sql = "SELECT chunk_cid, source, conversation_id, turn_index, user_text, assistant_text, embedding_blob, timestamp FROM chunks"
    where: list[str] = []
    args: list = []
    if sources:
        placeholders = ",".join("?" for _ in sources)
        where.append(f"source IN ({placeholders})")
        args.extend(sources)
    if since is not None:
        where.append("timestamp >= ?")
        args.append(int(since))
    if where:
        sql += " WHERE " + " AND ".join(where)
    with sqlite3.connect(_db_path(tenant)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(sql, args).fetchall()
    scored: list[tuple[float, dict]] = []
    for r in rows:
        chunk_emb = _unpack(r["embedding_blob"])
        score = _cos(q_emb, chunk_emb)
        scored.append((score, {
            "chunk_cid":       r["chunk_cid"],
            "source":          r["source"],
            "conversation_id": r["conversation_id"],
            "turn_index":      r["turn_index"],
            "user_text":       r["user_text"],
            "assistant_text":  r["assistant_text"],
            "timestamp":       r["timestamp"],
            "score":           score,
        }))
    scored.sort(reverse=True, key=lambda x: x[0])
    return [s[1] for s in scored[:k]]


# ─── stats (what's stored · per source) ────────────────────────────


def stats(tenant: str) -> dict:
    _ensure_db(tenant)
    with sqlite3.connect(_db_path(tenant)) as conn:
        n = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        by_source = conn.execute(
            "SELECT source, COUNT(*) c FROM chunks GROUP BY source"
        ).fetchall()
        first_ts = conn.execute("SELECT MIN(timestamp) FROM chunks").fetchone()[0]
        last_ts  = conn.execute("SELECT MAX(timestamp) FROM chunks").fetchone()[0]
    return {
        "tenant":     tenant,
        "chunks":     n,
        "by_source":  [{"source": s, "count": c} for s, c in by_source],
        "first_at":   first_ts,
        "last_at":    last_ts,
        "db_path":    str(_db_path(tenant)),
    }


def delete_source(tenant: str, source: str) -> dict:
    """User-facing 'delete my data from <source>'."""
    _ensure_db(tenant)
    with sqlite3.connect(_db_path(tenant)) as conn:
        cur = conn.execute("DELETE FROM chunks WHERE source=?", (source,))
        conn.commit()
        return {"tenant": tenant, "source": source, "deleted": cur.rowcount}


def delete_all(tenant: str) -> dict:
    _ensure_db(tenant)
    with sqlite3.connect(_db_path(tenant)) as conn:
        cur = conn.execute("DELETE FROM chunks")
        conn.commit()
        return {"tenant": tenant, "deleted": cur.rowcount}


# ─── personality extraction (TF-IDF · tone · topics · opinions) ──


def personality_extract(*, tenant: str, top_vocab: int = 30) -> dict:
    """Pull the personality signal out of the user's corpus. Returns:
      voice: { top_words, tone (Nano-classified), avg_msg_len }
      interests: top topic clusters (Nano-labeled)
      stances: sentences containing 'I think/believe/prefer/love/hate'
    """
    _ensure_db(tenant)
    with sqlite3.connect(_db_path(tenant)) as conn:
        rows = conn.execute("SELECT user_text FROM chunks").fetchall()
    if not rows:
        return {"tenant": tenant, "empty": True}

    # TF-IDF-ish · just term frequency vs broad-text baseline (corpus is short)
    from collections import Counter
    counter: Counter = Counter()
    total_msgs = 0
    total_len = 0
    stances: list[str] = []
    STANCE_PATTERNS = ["i think", "i believe", "i prefer", "i love", "i hate",
                       "i want", "i don't", "i'm tired of", "my opinion"]
    for (txt,) in rows:
        if not txt: continue
        total_msgs += 1
        total_len += len(txt)
        # tokenize cheaply
        lower = txt.lower()
        for w in lower.split():
            w = w.strip(".,!?;:()[]{}\"'")
            if len(w) >= 4 and not w.startswith(("http", "/", "@")):
                counter[w] += 1
        # stance lines
        for line in txt.split("\n"):
            ll = line.lower().strip()
            if any(p in ll for p in STANCE_PATTERNS) and len(ll) < 240:
                stances.append(line.strip())

    # Strip the universal-frequency floor words
    STOPLIST = {"that", "this", "have", "with", "from", "your", "what",
                "they", "their", "there", "here", "would", "could", "should",
                "about", "which", "when", "then", "than", "just", "like",
                "want", "into", "some", "more", "make", "also", "been",
                "were", "will", "does", "doing", "done"}
    top = [(w, c) for w, c in counter.most_common(200) if w not in STOPLIST][:top_vocab]

    return {
        "tenant":      tenant,
        "n_messages":  total_msgs,
        "avg_msg_len": int(total_len / max(total_msgs, 1)),
        "top_vocab":   top,
        "stances":     stances[:30],
        "_notes":      "tone classification + topic clusters TBD via Nano · TF-IDF top_vocab + stances live now",
    }
