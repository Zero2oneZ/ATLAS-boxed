"""decision_tree — the tiered-LLM recursive decision-tree primitive.

Per doctrine `the-goal-tiered-decision-tree`:

  Every interaction is a recursive decision tree of <gently-os> nodes.
  Each node = one decision point. Each edge = a chosen branch + the
  cost of choosing it (Nano-binary or Claude-strategic). Each completed
  edge optionally appends a NOVEL data row to .training_corpus.jsonl.

  Routing law:
    1. Default → Nano binary_decision via gen_bridge
    2. If Nano confidence < CLAUDE_ESCALATION_THRESHOLD → escalate
    3. If tier_hint == "strategic" → escalate directly
    4. Render the resulting node's HTML/CSS via Nano render_html_css

  Novelty law:
    For each new edge, compute foam-distance between parent.codie_cookie
    and child.codie_cookie. If > NOVELTY_THRESHOLD → write a corpus row.

  Context law:
    The tree IS the context. The codie_cookie on each node is BLAKE3 of
    the canonical path bytes (parent_cookie + question + decision +
    timestamp). Walk the tree = walk the context. No separate store.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from pathlib import Path
from typing import Optional


ATLAS = Path("/data/Projects/ATLAS")
TREE_DB = ATLAS / "models" / "cipher_router" / "state" / "decision_trees.sqlite"  # Phase C 2026-06-24
CORPUS_PATH = ATLAS / ".training_corpus.jsonl"

NOVELTY_THRESHOLD = 0.25            # foam-distance gate (0=identical, 1=opposite)
CLAUDE_ESCALATION_THRESHOLD = 0.7   # mirrors gen_bridge.CLAUDE_ESCALATION_THRESHOLD


class DecisionTreeError(Exception):
    pass


# ─── BLAKE3 codie cookie ───────────────────────────────────────────


def _b3(data: bytes) -> str:
    try:
        import blake3  # type: ignore
        return blake3.blake3(data).hexdigest()[:32]
    except ImportError:
        return hashlib.sha256(data).hexdigest()[:32]


def codie_cookie(parent_cookie: str, question: str, decision: str, ts: int) -> str:
    """The 'cookie which is codie code' Tom called for. BLAKE3 of canonical
    path bytes; when real CODIE codec lands (gently-codie 44-keyword 7-layer)
    this becomes a true compress/decompress, not just a hash prefix."""
    payload = json.dumps({
        "parent":   parent_cookie or "",
        "question": question,
        "decision": decision,
        "ts":       ts,
    }, sort_keys=True).encode("utf-8")
    return _b3(payload)


# ─── foam-distance (novelty gate) ──────────────────────────────────


def _foam_distance(cookie_a: str, cookie_b: str) -> float:
    """Cheap proxy until full foam_coord computation lands.

    Hamming-like distance over hex chars · normalized to [0,1].
    Real implementation: project both into BS-Artisan toroidal foam
    (gen_embed) and compute angular distance. For now, hex-char diff is
    a usable approximation — collides on near-identical cookies, spreads
    on genuinely different ones.
    """
    if not cookie_a or not cookie_b:
        return 1.0
    n = max(len(cookie_a), len(cookie_b))
    same = sum(1 for a, b in zip(cookie_a, cookie_b) if a == b)
    return 1.0 - (same / n) if n else 0.0


# ─── sqlite tree storage ───────────────────────────────────────────


def _ensure_db():
    TREE_DB.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(TREE_DB) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS trees (
            tree_cid       TEXT PRIMARY KEY,
            root_question  TEXT NOT NULL,
            created_at     INTEGER NOT NULL,
            terminated_at  INTEGER,
            final_answer   TEXT
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS nodes (
            node_cid       TEXT PRIMARY KEY,
            tree_cid       TEXT NOT NULL,
            parent_cid     TEXT,
            codie_cookie   TEXT NOT NULL,
            question       TEXT NOT NULL,
            decision       TEXT,
            confidence     REAL,
            tier_used      TEXT,            -- nano | claude
            reason         TEXT,
            html_css       TEXT,
            tokens_used    INTEGER,
            duration_ms    INTEGER,
            created_at     INTEGER NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_nodes_tree ON nodes(tree_cid)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_nodes_parent ON nodes(parent_cid)")
        conn.commit()


# ─── tier dispatch (the routing law) ───────────────────────────────


def _nano_binary(question: str, context: str) -> dict:
    """Cheap binary decision via gen_bridge.binary_decision."""
    import sys
    sys.path.insert(0, str(ATLAS))
    import gen_bridge
    r = gen_bridge.generate(
        intent="binary_decision",
        context=context,
        intent_detail=question,
        num_predict=120,
        temperature=0.1,
    )
    output = r["output"]
    if isinstance(output, dict):
        return {
            "decision":    output.get("decision", "skip"),
            "confidence":  float(output.get("confidence", 0.5)),
            "reason":      output.get("reason", ""),
            "tier_used":   "nano",
            "recipe_cid":  r["recipe_cid"],
            "tokens_used": r["tokens_used"],
            "duration_ms": r["duration_ms"],
            "cache_hit":   r["cache_hit"],
        }
    # Parse failure → treat as low-confidence skip
    return {
        "decision":    "skip",
        "confidence":  0.0,
        "reason":      f"nano output unparseable: {str(output)[:100]}",
        "tier_used":   "nano",
        "recipe_cid":  r["recipe_cid"],
        "tokens_used": r["tokens_used"],
        "duration_ms": r["duration_ms"],
        "cache_hit":   r["cache_hit"],
    }


def _claude_escalate(question: str, context: str, nano_attempt: Optional[dict] = None) -> dict:
    import sys
    sys.path.insert(0, str(ATLAS))
    import gen_bridge
    framed = question
    if nano_attempt:
        framed = (f"{question}\n\n(Nano's attempt: decision={nano_attempt['decision']}, "
                  f"confidence={nano_attempt['confidence']:.2f}, reason={nano_attempt['reason']})\n"
                  "Override or confirm. Answer concisely.")
    r = gen_bridge.claude_escalate(
        question=framed,
        context=context,
        model="claude-haiku-4-5",
        max_tokens=512,
    )
    return {
        "decision":    r["output"][:60] if r["output"] else "skip",
        "confidence":  0.95,  # Claude is the authority by definition
        "reason":      "claude_escalate",
        "tier_used":   "claude",
        "recipe_cid":  r["recipe_cid"],
        "tokens_used": r["tokens_used"],
        "duration_ms": r["duration_ms"],
        "cache_hit":   r["cache_hit"],
        "claude_text": r["output"],
    }


def decide(question: str, context: str = "", tier_hint: Optional[str] = None) -> dict:
    """The routing law lives here. Default Nano · escalate when needed.

    Graceful fallback: if Claude escalation fails (credit out · network ·
    rate limit) we return the Nano attempt with tier_used='nano-fallback'
    so the tree advances rather than dead-ending.
    """
    if tier_hint == "strategic":
        try:
            return _claude_escalate(question, context)
        except Exception as e:
            # Fall back to Nano even when caller asked for strategic
            nano = _nano_binary(question, context)
            nano["tier_used"] = "nano-fallback"
            nano["reason"]    = f"claude unavailable ({e}); nano fallback"
            return nano

    nano = _nano_binary(question, context)
    if nano["confidence"] >= CLAUDE_ESCALATION_THRESHOLD:
        return nano
    # Confidence too low · attempt escalation · fallback to nano on failure
    try:
        return _claude_escalate(question, context, nano_attempt=nano)
    except Exception as e:
        nano["tier_used"] = "nano-fallback"
        nano["reason"]    = f"low confidence + claude unavailable ({e}); kept nano answer"
        return nano


# ─── render (Nano draws the card's HTML/CSS) ───────────────────────


def render_node_html(question: str, context: str, purpose: str) -> dict:
    import sys
    sys.path.insert(0, str(ATLAS))
    import gen_bridge
    r = gen_bridge.generate(
        intent="render_html_css",
        context=f"Question: {question}\n\nContext: {context}",
        intent_detail=purpose,
        num_predict=600,
        temperature=0.3,
    )
    return {
        "html":        r["output"] if isinstance(r["output"], str) else json.dumps(r["output"]),
        "recipe_cid":  r["recipe_cid"],
        "tokens_used": r["tokens_used"],
        "cache_hit":   r["cache_hit"],
    }


# ─── corpus collector (novelty-gated) ──────────────────────────────


def _append_corpus(row: dict):
    """Write one training row · jsonl · mode 0o600."""
    CORPUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CORPUS_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")
    try:
        import os
        os.chmod(CORPUS_PATH, 0o600)
    except Exception:
        pass


# ─── public tree API ───────────────────────────────────────────────


def new_tree(question: str) -> dict:
    """Start a new decision tree. Returns the root node."""
    _ensure_db()
    now = int(time.time())
    tree_cid = _b3(f"tree:{question}:{now}".encode("utf-8"))
    root_cookie = codie_cookie("", question, "ROOT", now)
    root_cid = _b3(f"node:{tree_cid}:root:{now}".encode("utf-8"))

    with sqlite3.connect(TREE_DB) as conn:
        conn.execute(
            "INSERT INTO trees (tree_cid, root_question, created_at) VALUES (?, ?, ?)",
            (tree_cid, question, now),
        )
        conn.execute(
            "INSERT INTO nodes (node_cid, tree_cid, parent_cid, codie_cookie, "
            "question, decision, confidence, tier_used, reason, created_at) "
            "VALUES (?, ?, NULL, ?, ?, 'ROOT', 1.0, 'root', '', ?)",
            (root_cid, tree_cid, root_cookie, question, now),
        )
        conn.commit()

    return {
        "tree_cid":     tree_cid,
        "root_node":    {
            "node_cid":     root_cid,
            "codie_cookie": root_cookie,
            "question":     question,
            "decision":     "ROOT",
        },
    }


def branch(tree_cid: str, parent_cid: str, sub_question: str,
           tier_hint: Optional[str] = None, render: bool = True) -> dict:
    """Add a child node under `parent_cid`. Run the routing law to decide,
    optionally render the card via Nano, gate novelty against parent."""
    _ensure_db()
    now = int(time.time())

    with sqlite3.connect(TREE_DB) as conn:
        conn.row_factory = sqlite3.Row
        parent = conn.execute(
            "SELECT * FROM nodes WHERE node_cid=?", (parent_cid,)
        ).fetchone()
        if not parent:
            raise DecisionTreeError(f"parent node not found: {parent_cid}")
        parent = dict(parent)

        # Build the context as path-to-root (the tree IS the context)
        path = [parent]
        cur = parent
        while cur["parent_cid"]:
            up = conn.execute("SELECT * FROM nodes WHERE node_cid=?", (cur["parent_cid"],)).fetchone()
            if not up: break
            cur = dict(up); path.append(cur)
        path.reverse()
        context = "\n".join(f"  Q: {n['question']}  → D: {n['decision']} (tier={n['tier_used']})" for n in path)

        # Decide (Nano default · Claude if low-confidence or hinted)
        d = decide(sub_question, context, tier_hint=tier_hint)

        child_cookie = codie_cookie(parent["codie_cookie"], sub_question, d["decision"], now)
        child_cid = _b3(f"node:{tree_cid}:{parent_cid}:{sub_question}:{now}".encode("utf-8"))

        # Optionally render
        html_css = None
        if render:
            try:
                r = render_node_html(sub_question, context, f"decision card · {d['decision']}")
                html_css = r["html"]
            except Exception as e:
                html_css = f"<!-- render failed: {e} -->"

        conn.execute(
            "INSERT INTO nodes (node_cid, tree_cid, parent_cid, codie_cookie, "
            "question, decision, confidence, tier_used, reason, html_css, "
            "tokens_used, duration_ms, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (child_cid, tree_cid, parent_cid, child_cookie, sub_question,
             d["decision"], d["confidence"], d["tier_used"], d["reason"],
             html_css, d["tokens_used"], d["duration_ms"], now),
        )
        conn.commit()

    # Novelty gate · append to corpus if foam-distance crosses threshold
    foam_drift = _foam_distance(parent["codie_cookie"], child_cookie)
    if foam_drift > NOVELTY_THRESHOLD:
        _append_corpus({
            "tree_cid":      tree_cid,
            "parent_cookie": parent["codie_cookie"],
            "child_cookie":  child_cookie,
            "context":       context,
            "question":      sub_question,
            "decision":      d["decision"],
            "confidence":    d["confidence"],
            "reason":        d["reason"],
            "tier_used":     d["tier_used"],
            "foam_drift":    foam_drift,
            "at":            now,
        })

    return {
        "child_node": {
            "node_cid":     child_cid,
            "codie_cookie": child_cookie,
            "question":     sub_question,
            "decision":     d["decision"],
            "confidence":   d["confidence"],
            "tier_used":    d["tier_used"],
            "reason":       d["reason"],
            "html_css":     html_css,
        },
        "foam_drift":      foam_drift,
        "novel":           foam_drift > NOVELTY_THRESHOLD,
        "tokens_used":     d["tokens_used"],
        "duration_ms":     d["duration_ms"],
        "cache_hit":       d.get("cache_hit", False),
        "claude_text":     d.get("claude_text"),
    }


def get_tree(tree_cid: str) -> dict:
    _ensure_db()
    with sqlite3.connect(TREE_DB) as conn:
        conn.row_factory = sqlite3.Row
        tree = conn.execute("SELECT * FROM trees WHERE tree_cid=?", (tree_cid,)).fetchone()
        if not tree:
            raise DecisionTreeError(f"tree not found: {tree_cid}")
        nodes = conn.execute(
            "SELECT * FROM nodes WHERE tree_cid=? ORDER BY created_at",
            (tree_cid,)
        ).fetchall()
    return {
        "tree":  dict(tree),
        "nodes": [dict(n) for n in nodes],
    }


def stats() -> dict:
    _ensure_db()
    with sqlite3.connect(TREE_DB) as conn:
        conn.row_factory = sqlite3.Row
        n_trees = conn.execute("SELECT COUNT(*) c FROM trees").fetchone()["c"]
        n_nodes = conn.execute("SELECT COUNT(*) c FROM nodes").fetchone()["c"]
        by_tier = conn.execute(
            "SELECT tier_used, COUNT(*) c FROM nodes GROUP BY tier_used"
        ).fetchall()
    n_corpus = 0
    if CORPUS_PATH.exists():
        n_corpus = sum(1 for _ in CORPUS_PATH.open("r", encoding="utf-8"))
    return {
        "trees":        n_trees,
        "nodes":        n_nodes,
        "by_tier":      [dict(r) for r in by_tier],
        "corpus_rows":  n_corpus,
        "corpus_path":  str(CORPUS_PATH),
    }
