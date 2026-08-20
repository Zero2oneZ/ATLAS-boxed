"""fact_bridge — atomic-fact extraction + user curation + deterministic
report compile + single Claude synthesis call.

Per doctrine `atomic-fact-1-and-done-with-provenance`:
  · Each 3rd-party LLM returns ONE atomic fact + 5-W's provenance
  · User curates (approve/reject each)
  · Report is deterministic (no LLM hop · template assembly)
  · Claude is called ONCE per session at synthesis time
  · Full session persists as ONE training-corpus row to .fact_corpus.jsonl

Session lifecycle:
  1. POST /api/fact/extract → fans out per-model · stores facts as pending
  2. POST /api/fact/approve → user marks individual facts approved/rejected
  3. POST /api/fact/report  → compile_report() returns deterministic markdown
  4. POST /api/fact/synthesize → ONE claude_escalate call · session row written
  5. GET  /api/fact/stats  → corpus growth metrics
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Optional

ATLAS = Path("/data/Projects/ATLAS")
FACT_DB = ATLAS / "intelligence" / "fact_substrate" / "sessions.sqlite"  # Phase C 2026-06-24
CORPUS_PATH = ATLAS / ".fact_corpus.jsonl"


class FactBridgeError(Exception):
    pass


# ─── ids ───────────────────────────────────────────────────────────


def _b3(data: bytes) -> str:
    try:
        import blake3
        return blake3.blake3(data).hexdigest()[:32]
    except ImportError:
        return hashlib.sha256(data).hexdigest()[:32]


def _fact_cid(session_cid: str, source: str, claim: str) -> str:
    return _b3(f"{session_cid}|{source}|{claim or ''}".encode("utf-8"))


def _session_cid(user: str, question: str, started_at: int) -> str:
    return _b3(f"{user}|{question}|{started_at}".encode("utf-8"))


# ─── sqlite ────────────────────────────────────────────────────────


def _ensure_db():
    FACT_DB.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(FACT_DB) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS sessions (
            session_cid    TEXT PRIMARY KEY,
            user           TEXT NOT NULL,
            user_question  TEXT NOT NULL,
            case_context   TEXT,
            importance     TEXT,
            user_caveat    TEXT,
            claude_synthesis TEXT,
            started_at     INTEGER NOT NULL,
            completed_at   INTEGER
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS facts (
            fact_cid           TEXT PRIMARY KEY,
            session_cid        TEXT NOT NULL,
            source             TEXT NOT NULL,
            claim              TEXT,
            determined_by      TEXT,
            determined_how     TEXT,
            determined_where   TEXT,
            determined_why     TEXT,
            determined_history TEXT,
            null_reason        TEXT,
            approved           INTEGER,
            reject_reason      TEXT,
            tokens_used        INTEGER,
            duration_ms        INTEGER,
            extracted_at       INTEGER NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_facts_session ON facts(session_cid)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_facts_source ON facts(source)")
        conn.commit()


# ─── extract · fan out across N 3rd-party models ───────────────────


def extract_facts(
    *,
    user: str,
    user_question: str,
    case_context: str = "",
    importance: str = "medium",
    target_models: list[str] | None = None,
) -> dict:
    """Fan out one atomic-fact-extract call per target model. Persist
    each result. Return the session_cid + per-source fact summaries."""
    _ensure_db()
    target_models = target_models or ["qwen2.5:3b"]   # default: local Nano only · cheap
    now = int(time.time())
    session_cid = _session_cid(user, user_question, now)

    with sqlite3.connect(FACT_DB) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO sessions (session_cid, user, user_question, case_context, importance, started_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (session_cid, user, user_question, case_context, importance, now),
        )
        conn.commit()

    import sys
    sys.path.insert(0, str(ATLAS))
    import gen_bridge

    per_source: list[dict] = []
    for model in target_models:
        try:
            r = gen_bridge.generate(
                intent="atomic_fact_extract",
                context=user_question,
                intent_detail=case_context,
                model=model,
                num_predict=600,
                temperature=0.1,
            )
            output = r["output"]
            duration = r["duration_ms"]
            tokens = r["tokens_used"]
        except Exception as e:
            per_source.append({
                "source": model, "error": str(e),
                "fact_cid": None, "claim": None,
            })
            continue

        # Parse the structured fact (or null + reason)
        if isinstance(output, dict):
            claim = output.get("claim")
            null_reason = output.get("reason") if claim is None else None
            fact = {
                "claim":              claim,
                "determined_by":      output.get("determined_by"),
                "determined_how":     output.get("determined_how"),
                "determined_where":   output.get("determined_where"),
                "determined_why":     output.get("determined_why"),
                "determined_history": output.get("determined_history"),
                "null_reason":        null_reason,
            }
        else:
            fact = {"claim": None, "null_reason": f"unparseable output: {str(output)[:80]}",
                    "determined_by": None, "determined_how": None,
                    "determined_where": None, "determined_why": None,
                    "determined_history": None}

        fact_cid = _fact_cid(session_cid, model, fact.get("claim") or "null")
        with sqlite3.connect(FACT_DB) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO facts "
                "(fact_cid, session_cid, source, claim, determined_by, determined_how, "
                " determined_where, determined_why, determined_history, null_reason, "
                " tokens_used, duration_ms, extracted_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (fact_cid, session_cid, model, fact["claim"], fact["determined_by"],
                 fact["determined_how"], fact["determined_where"], fact["determined_why"],
                 fact["determined_history"], fact["null_reason"],
                 tokens, duration, int(time.time())),
            )
            conn.commit()
        per_source.append({
            "source": model, "fact_cid": fact_cid, "tokens": tokens,
            "duration_ms": duration, **fact,
        })

    return {"session_cid": session_cid, "user_question": user_question,
            "facts": per_source, "n_facts": len(per_source)}


# ─── approve / reject (user curation) ─────────────────────────────


def approve_fact(*, fact_cid: str, approved: bool, reject_reason: Optional[str] = None) -> dict:
    _ensure_db()
    with sqlite3.connect(FACT_DB) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM facts WHERE fact_cid=?", (fact_cid,)).fetchone()
        if not row:
            raise FactBridgeError(f"unknown fact_cid: {fact_cid}")
        conn.execute(
            "UPDATE facts SET approved=?, reject_reason=? WHERE fact_cid=?",
            (1 if approved else 0, reject_reason if not approved else None, fact_cid),
        )
        conn.commit()
        session = conn.execute(
            "SELECT * FROM sessions WHERE session_cid=?", (row["session_cid"],)
        ).fetchone()

    # AUTO-INGEST approved facts into the user's RAG · per doctrine
    # `facts-are-rag-agent-is-research-guide` · every approved fact joins
    # the user's vector store so future queries can retrieve it.
    if approved and row["claim"]:
        try:
            import sys
            sys.path.insert(0, str(ATLAS))
            import rag_bridge
            five_w = "\n".join(filter(None, [
                f"[by] {row['determined_by']}"      if row["determined_by"]     else None,
                f"[how] {row['determined_how']}"    if row["determined_how"]    else None,
                f"[where] {row['determined_where']}" if row["determined_where"] else None,
                f"[why] {row['determined_why']}"    if row["determined_why"]   else None,
                f"[history] {row['determined_history']}" if row["determined_history"] else None,
            ]))
            rag_bridge.ingest_chunk(
                tenant         = session["user"] if session else "anon",
                source         = f"fact_extract:{row['source']}",
                conversation_id = row["session_cid"],
                turn_index     = 0,
                user_text      = session["user_question"] if session else "",
                assistant_text = f"{row['claim']}\n\n{five_w}",
                timestamp      = row["extracted_at"],
            )
        except Exception:
            pass  # best-effort RAG ingest · approval still succeeds
    return {"fact_cid": fact_cid, "approved": approved, "reject_reason": reject_reason,
            "rag_ingested": bool(approved and row["claim"])}


# ─── classify · bucket each fact (confirmed/contested/lonely/null) ─


def _embed_or_zero(text: str):
    if not text or not text.strip():
        return None
    try:
        import sys
        sys.path.insert(0, str(ATLAS))
        import rag_bridge
        return rag_bridge.embed(text[:4000])
    except Exception:
        return None


def _cos(a, b):
    import math
    if a is None or b is None:
        return 0.0
    s = sum(x*y for x, y in zip(a, b))
    na = math.sqrt(sum(x*x for x in a)) or 1.0
    nb = math.sqrt(sum(y*y for y in b)) or 1.0
    return s / (na * nb)


def classify_facts(session_cid: str) -> dict:
    """Bucket each approved fact: confirmed · contested · lonely · null.

    confirmed:  embedding-similar to ≥1 other approved fact (cos > 0.75)
    contested:  approved facts about the same paraphrase exist but disagree
                (currently treated as siblings of confirmed but flagged when
                user has explicitly noted disagreement · TODO refine)
    lonely:     approved · no embedding-similar sibling in the session
    null:       model returned null (no claim)
    """
    _ensure_db()
    with sqlite3.connect(FACT_DB) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM facts WHERE session_cid=?", (session_cid,)
        ).fetchall()]

    approved = [r for r in rows if r["approved"] == 1 and r["claim"]]
    null_facts = [r for r in rows if r["claim"] is None]

    # Embed each approved claim
    embs: list = []
    for r in approved:
        embs.append(_embed_or_zero(r["claim"]))

    buckets = {"confirmed": [], "contested": [], "lonely": [], "null": []}

    for i, r in enumerate(approved):
        sims = []
        for j, r2 in enumerate(approved):
            if i == j: continue
            sims.append(_cos(embs[i], embs[j]))
        max_sim = max(sims) if sims else 0.0
        # paraphrase-similar sibling → confirmed (or contested if their full-text
        # claims literally differ even though embeddings overlap; we keep both buckets
        # for explicit flagging)
        if max_sim >= 0.75:
            buckets["confirmed"].append({**r, "max_sibling_sim": max_sim})
        else:
            buckets["lonely"].append({**r, "max_sibling_sim": max_sim})

    # Contested = pairs that are TOPICALLY-similar (sim 0.55-0.75) but textually different
    for i, r in enumerate(approved):
        for j, r2 in enumerate(approved):
            if i >= j: continue
            sim = _cos(embs[i], embs[j])
            if 0.55 <= sim < 0.75:
                # neither fully agreement nor fully unrelated · likely contested
                buckets["contested"].append({**r, "vs_source": r2["source"],
                                              "vs_claim": r2["claim"], "sim": sim})

    for r in null_facts:
        buckets["null"].append(r)

    # Stats
    return {"session_cid": session_cid,
            "n_total": len(rows), "n_approved": len(approved), "n_null": len(null_facts),
            "buckets": {k: len(v) for k, v in buckets.items()},
            "by_bucket": buckets}


# ─── breakthrough scoring + research guide ─────────────────────────


def _importance_weight(label: str) -> float:
    return {"low": 0.25, "medium": 0.50, "high": 0.75, "critical": 1.00}.get(label or "medium", 0.50)


def breakthrough_score(*, debate_score: float, importance: str,
                       novelty: float, cross_domain_coverage: float) -> float:
    return max(0.0, min(1.0, debate_score)) \
         * _importance_weight(importance) \
         * max(0.0, min(1.0, novelty)) \
         * max(0.0, min(1.0, cross_domain_coverage))


def research_guide(session_cid: str) -> dict:
    """Compose a research guide markdown using the classified buckets +
    a Nano hop for the prose. NEVER picks winners in contested claims."""
    _ensure_db()
    classified = classify_facts(session_cid)
    with sqlite3.connect(FACT_DB) as conn:
        conn.row_factory = sqlite3.Row
        s = dict(conn.execute("SELECT * FROM sessions WHERE session_cid=?",
                              (session_cid,)).fetchone())

    # Compute breakthrough scores for contested-bucket items
    importance = s.get("importance") or "medium"
    contested = classified["by_bucket"]["contested"]
    scored: list[dict] = []
    for c in contested:
        debate = 1.0 - float(c.get("sim", 0.5))  # higher distance = higher debate
        bs = breakthrough_score(
            debate_score=debate, importance=importance,
            novelty=0.7,                       # placeholder · TODO foam_drift vs corpus
            cross_domain_coverage=0.3,         # placeholder · TODO cross-STEM lookup
        )
        scored.append({**c, "breakthrough_score": bs})
    scored.sort(key=lambda x: x["breakthrough_score"], reverse=True)

    # Compose Nano-written guide on top of the deterministic bucket summary.
    # Pass the bucket structure as schema_hint dict · gen_bridge.generate()
    # serializes it via json.dumps(indent=2) into the prompt's {schema} slot.
    schema_dict = {
        "settled":      [c["claim"][:200] for c in classified["by_bucket"]["confirmed"][:5]],
        "breakthrough": [{"claim": c["claim"][:200], "vs": c.get("vs_claim","")[:200],
                          "score": round(c["breakthrough_score"], 3),
                          "sources": [c["source"], c.get("vs_source","")]}
                         for c in scored[:5]],
        "lonely":       [{"claim": c["claim"][:200], "source": c["source"]}
                         for c in classified["by_bucket"]["lonely"][:5]],
        "null_gaps":    [{"source": c["source"], "reason": c.get("null_reason","")[:120]}
                         for c in classified["by_bucket"]["null"][:5]],
    }

    import sys
    sys.path.insert(0, str(ATLAS))
    import gen_bridge
    try:
        r = gen_bridge.generate(
            intent="research_guide",
            context=s["user_question"],
            intent_detail="",
            schema_hint=schema_dict,
            num_predict=800,
            temperature=0.3,
        )
        prose = r["output"]
    except Exception as e:
        prose = f"(Nano guide unavailable: {e})"

    if isinstance(prose, dict):
        prose = json.dumps(prose, indent=2)
    return {"session_cid": session_cid,
            "user_question": s["user_question"],
            "buckets": classified["buckets"],
            "top_breakthroughs": scored[:5],
            "guide_markdown":   prose}


# ─── compile report (DETERMINISTIC · no LLM hop) ──────────────────


def compile_report(session_cid: str) -> dict:
    _ensure_db()
    with sqlite3.connect(FACT_DB) as conn:
        conn.row_factory = sqlite3.Row
        s = conn.execute("SELECT * FROM sessions WHERE session_cid=?", (session_cid,)).fetchone()
        if not s:
            raise FactBridgeError(f"unknown session: {session_cid}")
        facts = conn.execute(
            "SELECT * FROM facts WHERE session_cid=? ORDER BY extracted_at",
            (session_cid,)
        ).fetchall()
    facts = [dict(f) for f in facts]
    s = dict(s)

    # Sections
    approved = [f for f in facts if f.get("approved") == 1]
    rejected = [f for f in facts if f.get("approved") == 0]
    null_facts = [f for f in facts if f.get("claim") is None]

    lines: list[str] = []
    lines.append(f"## Question\n\n{s['user_question']}\n")
    if s.get("case_context"):
        lines.append(f"**Case context:** {s['case_context']}\n")
    if s.get("importance"):
        lines.append(f"**Importance:** {s['importance']}\n")

    lines.append(f"\n## Facts ({len(approved)} approved · {len(rejected)} rejected · {len(null_facts)} null)\n")
    for i, f in enumerate(approved, 1):
        lines.append(f"\n### Fact {i} — source: `{f['source']}`")
        lines.append(f"\n**Claim:** {f['claim']}\n")
        if f.get("determined_by"):      lines.append(f"- **Who:**   {f['determined_by']}")
        if f.get("determined_how"):     lines.append(f"- **How:**   {f['determined_how']}")
        if f.get("determined_where"):   lines.append(f"- **Where:** {f['determined_where']}")
        if f.get("determined_why"):     lines.append(f"- **Why:**   {f['determined_why']}")
        if f.get("determined_history"): lines.append(f"- **History:** {f['determined_history']}")

    # Cross-source agreement (simple presence check · sets of approved-claim-text per source)
    by_source: dict[str, list[str]] = {}
    for f in approved:
        by_source.setdefault(f["source"], []).append(f["claim"])
    if len(by_source) > 1:
        lines.append(f"\n## Cross-source agreement map\n")
        sources = sorted(by_source.keys())
        lines.append(f"| Source | Approved claims |")
        lines.append(f"|---|---|")
        for src in sources:
            joined = " · ".join(c[:60] + "…" if len(c) > 60 else c for c in by_source[src])
            lines.append(f"| `{src}` | {joined} |")

    if rejected:
        lines.append(f"\n## Rejected ({len(rejected)})\n")
        for f in rejected:
            lines.append(f"- `{f['source']}`: {f.get('claim','—')[:80]} · reason: {f.get('reject_reason','—')}")
    if null_facts:
        lines.append(f"\n## Models that couldn't commit ({len(null_facts)})\n")
        for f in null_facts:
            lines.append(f"- `{f['source']}`: {f.get('null_reason','—')[:120]}")

    report_md = "\n".join(lines)
    return {"session_cid": session_cid, "report_markdown": report_md,
            "n_approved": len(approved), "n_rejected": len(rejected),
            "n_null": len(null_facts), "n_total": len(facts)}


# ─── synthesize · the SINGLE Claude hop ────────────────────────────


def synthesize(*, session_cid: str, user_caveat: str = "") -> dict:
    _ensure_db()
    report = compile_report(session_cid)
    with sqlite3.connect(FACT_DB) as conn:
        conn.row_factory = sqlite3.Row
        s = dict(conn.execute("SELECT * FROM sessions WHERE session_cid=?", (session_cid,)).fetchone())

    import sys
    sys.path.insert(0, str(ATLAS))
    import gen_bridge

    # Use claude_escalate · the maximum-leverage call · just once
    try:
        r = gen_bridge.claude_escalate(
            question=f"{s['user_question']}\n\nUser caveat: {user_caveat or '(none)'}",
            context=report["report_markdown"],
            max_tokens=1500,
        )
        synthesis = r["output"]
        synth_source = "claude"
        synth_tokens = r["tokens_used"]
    except Exception as e:
        # Graceful fallback when Claude unavailable · Nano produces the synthesis
        r = gen_bridge.generate(
            intent="final_synthesis",
            context=s["user_question"],
            intent_detail=user_caveat or "(none)",
            schema_hint={"report": report["report_markdown"]},
            num_predict=1200,
            temperature=0.3,
        )
        synthesis = r["output"] if isinstance(r["output"], str) else json.dumps(r["output"])
        synth_source = f"nano-fallback ({e})"
        synth_tokens = r["tokens_used"]

    now = int(time.time())
    with sqlite3.connect(FACT_DB) as conn:
        conn.execute(
            "UPDATE sessions SET user_caveat=?, claude_synthesis=?, completed_at=? WHERE session_cid=?",
            (user_caveat, synthesis, now, session_cid),
        )
        conn.commit()

    # Persist to corpus
    _append_corpus(session_cid)

    return {"session_cid": session_cid, "report_markdown": report["report_markdown"],
            "user_caveat": user_caveat, "synthesis": synthesis,
            "synth_source": synth_source, "synth_tokens": synth_tokens,
            "completed_at": now}


def _append_corpus(session_cid: str):
    _ensure_db()
    with sqlite3.connect(FACT_DB) as conn:
        conn.row_factory = sqlite3.Row
        s = dict(conn.execute("SELECT * FROM sessions WHERE session_cid=?", (session_cid,)).fetchone())
        facts = [dict(r) for r in conn.execute(
            "SELECT * FROM facts WHERE session_cid=? ORDER BY extracted_at",
            (session_cid,)
        ).fetchall()]
    CORPUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CORPUS_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps({"session": s, "facts": facts}, sort_keys=True) + "\n")
    try:
        import os
        os.chmod(CORPUS_PATH, 0o600)
    except Exception:
        pass


# ─── stats ─────────────────────────────────────────────────────────


def stats(*, recent_limit: int = 12) -> dict:
    _ensure_db()
    with sqlite3.connect(FACT_DB) as conn:
        conn.row_factory = sqlite3.Row
        n_sessions = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        n_facts    = conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
        n_approved = conn.execute("SELECT COUNT(*) FROM facts WHERE approved=1").fetchone()[0]
        n_rejected = conn.execute("SELECT COUNT(*) FROM facts WHERE approved=0").fetchone()[0]
        n_null     = conn.execute("SELECT COUNT(*) FROM facts WHERE claim IS NULL").fetchone()[0]
        by_source  = conn.execute(
            "SELECT source, COUNT(*) c FROM facts GROUP BY source"
        ).fetchall()
        recent = conn.execute(
            "SELECT s.session_cid, s.user, s.user_question, s.importance, "
            "       s.started_at, s.completed_at, "
            "       (SELECT COUNT(*) FROM facts WHERE session_cid=s.session_cid) AS n_facts, "
            "       (SELECT COUNT(*) FROM facts WHERE session_cid=s.session_cid AND approved=1) AS n_approved "
            "FROM sessions s ORDER BY s.started_at DESC LIMIT ?",
            (recent_limit,),
        ).fetchall()
    n_corpus = 0
    if CORPUS_PATH.exists():
        n_corpus = sum(1 for _ in CORPUS_PATH.open("r", encoding="utf-8"))
    return {
        "sessions": n_sessions, "facts": n_facts,
        "approved": n_approved, "rejected": n_rejected, "null": n_null,
        "by_source":  [{"source": s, "count": c} for s, c in by_source],
        "corpus_rows": n_corpus, "corpus_path": str(CORPUS_PATH),
        "recent_sessions": [dict(r) for r in recent],
    }
