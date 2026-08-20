"""novelty/score.py — the novelty engine (DOCS/atlas/NOVELTY_ENGINE_2026-08-19.md).

Every work that enters gets three things:
  semantic  — embedding cosine vs corpus (what it SAYS/SHOWS)
  structural — graph/shape hash distance (how it's BUILT)
  purpose   — a local-LLM-judged purpose distance (what it's FOR)

Composite novelty = 1 − max over axes, BUT the §2a rule: a copy requires
EVERY axis to match — so the composite is the *minimum* axis distance from
the nearest corpus neighbor, not the max. High on any axis = novel.

Root signals (language/medium/format) are recorded as provenance and carry
~zero weight.

Corpus: a local sqlite of (work_id, kind, embedding_json, structure_hash,
purpose_text, created_at, owner). The corpus is the platform's own memory —
the STATE.bb lanes' works, embedded on entry.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import time
import urllib.request
import uuid
from pathlib import Path

DB_PATH = Path(os.environ.get("NOVELTY_DB", "/data/Projects/ATLAS/stores/novelty.sqlite"))
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
EMBED_MODEL = os.environ.get("NOVELTY_EMBED_MODEL", "nomic-embed-text:latest")
JUDGE_MODEL = os.environ.get("NOVELTY_JUDGE_MODEL", "qwen3.5:latest")

# A work whose nearest neighbor is closer than this on EVERY axis is a copy.
COPY_THRESHOLD = 0.08


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def init():
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS works (
            work_id TEXT PRIMARY KEY,
            owner TEXT,
            kind TEXT,              -- artifact | bb | media | text
            root TEXT,              -- provenance only: language/medium/format
            text TEXT,              -- the text fed to the embedder
            embedding TEXT,         -- json list[float]
            structure_hash TEXT,    -- shape fingerprint (bb graphs, dom trees)
            purpose TEXT,           -- one-line "what it's FOR" (judge-written on entry)
            novelty REAL,           -- composite score at entry
            nearest TEXT,           -- work_id of nearest corpus neighbor
            created_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_works_kind ON works(kind);
        """)
        db.commit()


# ── embeddings ───────────────────────────────────────────────────────────────

def embed(text: str) -> list[float]:
    body = json.dumps({"model": EMBED_MODEL, "prompt": text[:8000]}).encode()
    req = urllib.request.Request(f"{OLLAMA}/api/embeddings", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())["embedding"]


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return dot / (na * nb) if na and nb else 0.0


# ── structural axis ──────────────────────────────────────────────────────────

def structure_fingerprint(kind: str, payload: dict | None) -> str:
    """Shape fingerprint: for .bb/DAG payloads, the sorted node-kind multiset +
    edge-count; for anything else, a length-bucketed text shape. Root-format
    facts (language/medium) never enter the fingerprint — §2a."""
    if payload and isinstance(payload, dict) and "nodes" in payload:
        kinds = sorted(n.get("kind", "?") for n in payload.get("nodes", []))
        edges = len(payload.get("edges", []))
        raw = f"nodes:{','.join(kinds)}|edges:{edges}"
    else:
        raw = f"textshape:{kind}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def structure_distance(fp_a: str, fp_b: str) -> float:
    """0 = identical shape. Coarse by design — structure is the weakest axis."""
    if not fp_a or not fp_b:
        return 1.0
    return 0.0 if fp_a == fp_b else 1.0


# ── purpose axis (local LLM judge) ──────────────────────────────────────────

def judge_purpose(text: str) -> str:
    """One line: what is this work FOR. Local model only — never leaves the box."""
    body = {
        "model": JUDGE_MODEL,
        "messages": [
            {"role": "system", "content": "Reply with ONE line, <=15 words: what is this work FOR (its purpose, the problem it solves, who it serves). No preamble."},
            {"role": "user", "content": text[:4000]},
        ],
        "stream": False, "think": False,
        "options": {"temperature": 0.1},
    }
    try:
        req = urllib.request.Request(f"{OLLAMA}/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=90) as r:
            resp = json.loads(r.read().decode())
        msg = resp.get("message", {})
        return (msg.get("content") or msg.get("thinking") or "").strip().split("\n")[0][:200]
    except Exception:
        return ""


# ── the entry point ──────────────────────────────────────────────────────────

def enter_work(text: str, kind: str = "text", owner: str | None = None,
               root: str | None = None, payload: dict | None = None) -> dict:
    """Embed + score + store a work. Returns the novelty verdict."""
    init()
    emb = embed(text)
    sfp = structure_fingerprint(kind, payload)
    purpose = judge_purpose(text)

    with _conn() as db:
        rows = db.execute("SELECT work_id, embedding, structure_hash, purpose FROM works").fetchall()

    best = None  # (min_axis_distance, semantic, structural, purpose, work_id)
    for r in rows:
        sem = 1.0 - cosine(emb, json.loads(r["embedding"]))
        stc = structure_distance(sfp, r["structure_hash"])
        # purpose axis: judged via embedding distance of purpose lines (cheap, local)
        pur = 1.0
        if purpose and r["purpose"]:
            pur = 1.0 - cosine(embed(purpose), embed(r["purpose"]))
        # §2a: copy = ALL axes close. Distance of a candidate copy = MIN axis distance
        # is wrong for novelty; novelty vs this neighbor = MAX axis distance.
        d = max(sem, stc, pur)
        if best is None or d < best[0]:
            best = (d, sem, stc, pur, r["work_id"])

    if best is None:
        novelty, sem, stc, pur, nearest = 1.0, 1.0, 1.0, 1.0, None
    else:
        # nearest neighbor = the one with the SMALLEST max-axis-distance
        novelty, (_, sem, stc, pur, nearest) = best[0], best

    is_copy = (best is not None) and (sem < COPY_THRESHOLD and stc < COPY_THRESHOLD
                                      and pur < COPY_THRESHOLD)

    work_id = "w-" + uuid.uuid4().hex[:10]
    with _conn() as db:
        db.execute(
            "INSERT INTO works (work_id, owner, kind, root, text, embedding, structure_hash, purpose, novelty, nearest, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (work_id, owner, kind, root, text[:8000], json.dumps(emb), sfp, purpose,
             novelty, nearest, time.time()))
        db.commit()

    return {"ok": True, "work_id": work_id, "novelty": round(novelty, 4),
            "axes": {"semantic": round(sem, 4), "structural": round(stc, 4),
                     "purpose": round(pur, 4)},
            "is_copy": is_copy, "nearest": nearest, "purpose": purpose,
            "root_noted_not_weighed": root}


def score(work_id: str) -> dict | None:
    init()
    with _conn() as db:
        r = db.execute("SELECT * FROM works WHERE work_id=?", (work_id,)).fetchone()
    return dict(r) if r else None


def corpus_stats() -> dict:
    init()
    with _conn() as db:
        n = db.execute("SELECT COUNT(*) c FROM works").fetchone()["c"]
        avg = db.execute("SELECT AVG(novelty) a FROM works").fetchone()["a"]
    return {"works": n, "avg_novelty": round(avg or 0, 4)}
