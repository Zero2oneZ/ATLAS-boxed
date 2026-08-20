"""gen_bridge — speculative LLM generation engine for ATLAS.

Pipelined generation during user pauses. While the user is reading/
clicking the current UI, we PRE-GENERATE the top-K likely next states:

  · next UI element        (CardSurface spec · React props)
  · next Puppeteer macro   (BrowserAction[] sequence for likely-click)
  · next field_coord       (cascade lookup for derived state)

All cached by `recipe_cid = blake3(state_hash + intent + model_tag)`.
Cache hit = zero latency on user click. Cache miss = fall back to
live generation (still local Ollama · 256 tok/s).

Per Tom 2026-06-22 ("we hit that endpoint for code generation . . .
and while that happens we gen the next data point we need · make
puppeteer macros too · this can be huge").

The 4-axis cost model:
  · attention (user dwell) - already collected via ContributionStream
  · compute  (Ollama tokens consumed) - feeds zNiXz mint per token-as-meter
  · reach    (which macros get reused most) - AlgorithmDiscovery royalty axis
  · hit-rate (cache effectiveness) - direct quality metric on prediction

Cross-doctrine:
  · canonical-master-is-the-app    (gen output cids ship to all tenants)
  · context-compact-is-not-a-problem (we POINT at cached gens, never store full)
  · token-as-meter                 (each generation burns local-compute, no swap)
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional


ATLAS = Path("/data/Projects/ATLAS")
# Phase C 2026-06-24: gen_cache merged into stores/events.sqlite:recipes
# (recipes table now carries: intent, model, hit_count, last_hit_at, output_kind, tokens_used)
CACHE_DB = ATLAS / "stores" / "events.sqlite"
OLLAMA_URL = "http://localhost:11434"

DEFAULT_MODEL_TEXT = "qwen2.5:3b"
DEFAULT_MODEL_EMBED = "nomic-embed-text"
DEFAULT_MODEL_VL = "qwen2.5vl:3b"


# ─── intents (what kind of generation) ─────────────────────────────


INTENT_PROMPTS = {
    "ui_element": (
        "You generate ONE compact UI element spec in JSON. Output ONLY valid JSON, no markdown.\n"
        "Schema: {\"kind\": \"button|input|card|list|table|link\", \"label\": string, "
        "\"props\": object, \"action_hint\": optional string for next-step intent}\n\n"
        "Context:\n{context}\n\n"
        "Intent: {intent_detail}\n\n"
        "JSON:"
    ),
    "puppeteer_macro": (
        "You generate a BrowserAction macro as a JSON array. Output ONLY valid JSON, no markdown.\n"
        "Each op must be one of: goto · wait_for · click · type · scroll · press · extract.\n"
        "Schema: [{\"op\": \"...\", ...op-specific keys}, ...]\n\n"
        "Context:\n{context}\n\n"
        "Goal: {intent_detail}\n\n"
        "JSON array:"
    ),
    "next_intent": (
        "Given the user's current state, list the top 3 most likely next actions in JSON.\n"
        "Output ONLY JSON: [{\"intent\": short string, \"probability\": float 0-1, "
        "\"reason\": short string}, ...]\n\n"
        "Current state:\n{context}\n\n"
        "JSON:"
    ),
    "extract_json": (
        "Extract structured data from the HTML below. Output ONLY valid JSON.\n"
        "Schema hint: {schema}\n\n"
        "HTML:\n{context}\n\n"
        "JSON:"
    ),
    "summarize": (
        "Summarize the text below in 3 bullets. Output ONLY the bullets, no preamble.\n\n"
        "{context}\n\n"
        "Bullets:"
    ),
    "execute_safe_js": (
        "You are a deterministic interpreter for small JavaScript expressions. "
        "Evaluate the snippet below WITHOUT side effects (no DOM access, no fetch, "
        "no eval, no setTimeout). Treat it as a pure expression over the inputs "
        "in `state`. Return the result as valid JSON. Output ONLY the JSON.\n\n"
        "Inputs (state):\n{intent_detail}\n\n"
        "Snippet:\n{context}\n\n"
        "JSON result:"
    ),
    "next_state_decision": (
        "Given the current <gently-os> state and the user's click signal, "
        "decide the next state. Output ONLY JSON:\n"
        "{\"next_state\": short string, \"emit_signals\": [string array], "
        "\"set_attrs\": object, \"compute_script_next\": optional string}\n\n"
        "Current state:\n{context}\n\n"
        "Signal:\n{intent_detail}\n\n"
        "JSON:"
    ),
    "binary_decision": (
        "You make a small binary decision. Output ONLY JSON:\n"
        "{\"decision\": \"yes\" | \"no\" | \"skip\", \"confidence\": 0.0-1.0, "
        "\"reason\": one-sentence string}\n\n"
        "Question: {intent_detail}\n\n"
        "Context:\n{context}\n\n"
        "JSON:"
    ),
    "render_html_css": (
        "You write COMPACT semantic HTML + a small <style> block for ONE card. "
        "No external CSS, no scripts, no JS. Only valid HTML5. "
        "Output ONLY the HTML string (no JSON, no markdown).\n\n"
        "Card purpose: {intent_detail}\n\n"
        "Context for content:\n{context}\n\n"
        "HTML:"
    ),
    "extract_novelty_keywords": (
        "Given the text below, list 1-5 short keywords describing the NEW "
        "information vs general background. Output ONLY a JSON array of strings.\n\n"
        "Text:\n{context}\n\n"
        "JSON array:"
    ),
    "domain_classify": (
        "Classify the concept below into one or more STEM domains. "
        "Choose from: CS · EE · Physics · Math · Chem · Bio · Med · Env · "
        "Econ · Psych · Soc · Eng. Output ONLY JSON: "
        "{\"primary\": \"<domain>\", \"secondary\": [<domains>], "
        "\"sub_concepts\": [<short strings>]}\n\n"
        "Concept:\n{context}\n\n"
        "Additional case context: {intent_detail}\n\n"
        "JSON:"
    ),
    "cross_domain_link": (
        "Given a concept from domain {intent_detail}, find the analogous "
        "concept in the target domain provided in context. "
        "Output ONLY JSON: "
        "{\"target_domain\": \"...\", \"analogue_name\": \"...\", "
        "\"math_form\": \"...\", \"empirical_constant\": \"...\", "
        "\"shared_pattern\": \"...\", \"divergence_notes\": \"...\"}\n\n"
        "Source concept + target domain:\n{context}\n\n"
        "JSON:"
    ),
    "isomorphism_detect": (
        "Given a concept, identify which structural pattern family it "
        "belongs to. Pick from: power_law_scaling · exponential_growth_or_decay · "
        "logistic_sigmoid · phase_transition · network_effects · feedback_loop · "
        "ergodicity_mixing · fractal_self_similarity · optimization_variational · "
        "other. Output ONLY JSON: "
        "{\"pattern_class\": \"...\", \"math_form\": \"...\", "
        "\"confidence\": 0.0-1.0, \"reason\": \"one sentence\"}\n\n"
        "Concept:\n{context}\n\n"
        "JSON:"
    ),
    "atomic_fact_extract": (
        "You are an atomic-fact extractor. Output ONLY JSON. Return ONE "
        "concrete defensible claim plus the 5-W's of provenance. NO ESSAY. "
        "NO HEDGING. If you cannot commit to a precise atomic fact, "
        "return {\"claim\": null, \"reason\": \"<short>\"}.\n\n"
        "Schema:\n"
        "{\n"
        "  \"claim\":              ONE declarative sentence,\n"
        "  \"determined_by\":      who/what made the determination,\n"
        "  \"determined_how\":     methodology / data / experiment,\n"
        "  \"determined_where\":   paper / dataset / endpoint / citation,\n"
        "  \"determined_why\":     motivation / context,\n"
        "  \"determined_history\": 1-3 sentences on the means that led to this fact\n"
        "}\n\n"
        "Question: {context}\n\n"
        "User context: {intent_detail}\n\n"
        "JSON:"
    ),
    "vision_interpret": (
        "You are a vision-language model. Describe what you SEE in the image "
        "provided in the user context · be concrete · 2-4 sentences · note style "
        "(80s synth · brutalist · vaporwave · ...), composition (centered · "
        "off-balance · radial · ...), mood (energetic · calm · ominous · ...), "
        "and any text/glyphs/recognizable objects. Output ONLY JSON: "
        "{\"description\": <2-4 sentences>, "
        "\"tags\": [<3-7 short keywords>], "
        "\"style\": <one of: minimal, retro, brutalist, vaporwave, organic, geometric, painterly, photographic, mixed, unclassified>, "
        "\"composition\": <one of: centered, asymmetric, radial, grid, scattered, layered>, "
        "\"mood\": <one of: energetic, calm, ominous, playful, serious, dreamy, harsh, warm>}\n\n"
        "Image description provided as text-rendered preview hash or a description of the rendered glimpse:\n{context}\n\n"
        "JSON:"
    ),
    "research_guide": (
        "You are the cartographer of unsettled territory. Given the "
        "bucketed fact set below, write a SHORT markdown research guide. "
        "DO NOT pick winners in contested claims. DO highlight the "
        "breakthrough zone (where models disagree on important questions). "
        "DO suggest next-step actions (drill / verify / gap-fill). "
        "Output ONLY markdown, no preamble.\n\n"
        "User question: {context}\n\n"
        "Buckets:\n{schema}\n\n"
        "Markdown research guide:"
    ),
    "final_synthesis": (
        "You are the final-synthesis stage of a multi-model research pipeline. "
        "The user's original question is below. The cross-source report is below. "
        "The user's framing/caveat is below. Produce a STRUCTURED ANSWER in "
        "markdown that (1) directly answers the user's question, "
        "(2) cites facts by their source model, (3) flags disagreements, "
        "(4) honors the user's caveat. Be concise.\n\n"
        "User question: {context}\n\n"
        "User caveat: {intent_detail}\n\n"
        "Cross-source report:\n{schema}\n\n"
        "Markdown answer:"
    ),
}


class GenBridgeError(Exception):
    pass


# ─── recipe_cid (the cache key) ────────────────────────────────────


def _recipe_cid(intent: str, context: str, model: str, extra: dict | None = None) -> str:
    payload = json.dumps({
        "intent":  intent,
        "context": context,
        "model":   model,
        "extra":   extra or {},
    }, sort_keys=True).encode("utf-8")
    try:
        import blake3  # type: ignore
        return blake3.blake3(payload).hexdigest()[:32]
    except ImportError:
        return hashlib.sha256(payload).hexdigest()[:32]


def _ensure_cache():
    """Phase C: cache lives in events.sqlite:recipes (canonical) — ensure
    expanded columns exist. Idempotent (try/except per ALTER). The base
    recipes table is provisioned by bin/atlas_canon from
    db/schema/000_master.sql; we only ensure the gen_cache-merge columns
    are present here so a freshly-cloned env still works."""
    CACHE_DB.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(CACHE_DB) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS recipes (
            recipe_cid     TEXT PRIMARY KEY,
            workflow_kind  TEXT NOT NULL,
            inputs_json    TEXT,
            params_json    TEXT,
            output_cid     TEXT,
            computed_at    TEXT,
            dt_ms          INTEGER,
            bin            TEXT
        )""")
        for name, typ in (
            ("intent",      "TEXT"),
            ("model",       "TEXT"),
            ("hit_count",   "INTEGER DEFAULT 0"),
            ("last_hit_at", "TEXT"),
            ("output_kind", "TEXT"),
            ("tokens_used", "INTEGER"),
        ):
            try:
                conn.execute(f"ALTER TABLE recipes ADD COLUMN {name} {typ}")
            except sqlite3.OperationalError:
                pass  # column already exists
        conn.execute("CREATE INDEX IF NOT EXISTS idx_recipes_intent ON recipes(intent)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_recipes_wf     ON recipes(workflow_kind)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_recipes_output ON recipes(output_cid)")
        conn.commit()


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


# ─── Ollama call ───────────────────────────────────────────────────


def _ollama_generate(model: str, prompt: str, num_predict: int = 512, temperature: float = 0.2) -> dict:
    body = json.dumps({
        "model":   model,
        "prompt":  prompt,
        "stream":  False,
        "options": {"num_predict": num_predict, "temperature": temperature},
    }).encode("utf-8")
    req = urllib.request.Request(
        OLLAMA_URL + "/api/generate",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        raise GenBridgeError(f"ollama call failed: {e}")


def _try_parse_json(text: str):
    """Best-effort JSON extraction — handles models that wrap with ```json blocks."""
    text = text.strip()
    if text.startswith("```"):
        # strip ```json / ``` fences
        lines = text.splitlines()
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines)
    try:
        return json.loads(text)
    except Exception:
        # Try to find the first { ... } or [ ... ] block
        for opener, closer in [("{", "}"), ("[", "]")]:
            start = text.find(opener)
            if start == -1:
                continue
            depth = 0
            for i in range(start, len(text)):
                if text[i] == opener: depth += 1
                elif text[i] == closer:
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(text[start:i+1])
                        except Exception:
                            break
        return None


# ─── public API ────────────────────────────────────────────────────


def generate(
    *,
    intent: str,
    context: str,
    intent_detail: str = "",
    schema_hint: Optional[dict] = None,
    model: str = DEFAULT_MODEL_TEXT,
    num_predict: int = 512,
    temperature: float = 0.2,
    use_cache: bool = True,
) -> dict:
    """Generate output for an intent · cached by recipe_cid.

    Returns:
      { recipe_cid, intent, model, output_kind, output (parsed if json),
        tokens_used, duration_ms, cache_hit, source }
    """
    if intent not in INTENT_PROMPTS:
        raise GenBridgeError(f"unknown intent: {intent} · known: {list(INTENT_PROMPTS)}")

    _ensure_cache()
    extra = {"intent_detail": intent_detail, "schema_hint": schema_hint}
    rc = _recipe_cid(intent, context, model, extra)

    if use_cache:
        with sqlite3.connect(CACHE_DB) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT recipe_cid, intent, model, output_cid AS output, output_kind, "
                "       tokens_used, dt_ms AS duration_ms, hit_count "
                "FROM recipes WHERE recipe_cid=?",
                (rc,)
            ).fetchone()
            if row and row["intent"] is not None:  # only consider gen_cache-style rows
                conn.execute(
                    "UPDATE recipes SET hit_count=COALESCE(hit_count,0)+1, last_hit_at=? WHERE recipe_cid=?",
                    (_now_iso(), rc),
                )
                conn.commit()
                output = row["output"]
                if row["output_kind"] == "json":
                    output = _try_parse_json(output)
                return {
                    "recipe_cid":  rc,
                    "intent":      row["intent"],
                    "model":       row["model"],
                    "output_kind": row["output_kind"],
                    "output":      output,
                    "tokens_used": row["tokens_used"],
                    "duration_ms": row["duration_ms"],
                    "cache_hit":   True,
                    "hit_count":   (row["hit_count"] or 0) + 1,
                    "source":      "cache",
                }

    # Live generation
    # Use string-replace instead of str.format() so literal `{` in JSON
    # examples inside the template doesn't trip Python's format parser.
    tmpl = INTENT_PROMPTS[intent]
    prompt = (tmpl
              .replace("{context}", context)
              .replace("{intent_detail}", intent_detail)
              .replace("{schema}", json.dumps(schema_hint or {}, indent=2)))

    t0 = time.monotonic()
    resp = _ollama_generate(model, prompt, num_predict=num_predict, temperature=temperature)
    duration_ms = int((time.monotonic() - t0) * 1000)
    raw_text = resp.get("response", "").strip()
    tokens_used = resp.get("eval_count", 0)

    output_kind = "json" if intent in ("ui_element", "puppeteer_macro", "next_intent", "extract_json") else "text"
    persisted_output = raw_text
    parsed = raw_text
    if output_kind == "json":
        parsed = _try_parse_json(raw_text)
        # If parse failed, persist raw + downgrade kind so the cache still hits
        if parsed is None:
            output_kind = "text"
            parsed = raw_text

    # Persist
    with sqlite3.connect(CACHE_DB) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO recipes "
            "(recipe_cid, workflow_kind, output_cid, computed_at, dt_ms, bin, "
            " intent, model, output_kind, tokens_used, hit_count, last_hit_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL)",
            (rc, f"gen_cache:{intent}", persisted_output, _now_iso(), duration_ms,
             'gen_bridge', intent, model, output_kind, tokens_used),
        )
        conn.commit()

    return {
        "recipe_cid":  rc,
        "intent":      intent,
        "model":       model,
        "output_kind": output_kind,
        "output":      parsed,
        "tokens_used": tokens_used,
        "duration_ms": duration_ms,
        "cache_hit":   False,
        "hit_count":   0,
        "source":      "ollama",
    }


# ─── Claude escalation · for BIG strategic questions only ─────────


CLAUDE_ESCALATION_THRESHOLD = 0.7   # Nano confidence below this → consider escalating


def claude_escalate(
    *,
    question: str,
    context: str,
    model: str = "claude-haiku-4-5",
    max_tokens: int = 1024,
    use_cache: bool = True,
) -> dict:
    """Route a strategic question to Claude (Anthropic) via secrets_store.

    Used SPARINGLY · per the-goal-tiered-decision-tree doctrine, only
    when:
      · Nano confidence < CLAUDE_ESCALATION_THRESHOLD
      · the question is explicitly tier=strategic
      · downstream consequences exceed escalation budget
    """
    _ensure_cache()

    # Cache key includes 'claude:' prefix so we don't collide with Nano caches
    rc = _recipe_cid("claude_escalate", "claude:" + question + "\n---\n" + context, model)

    if use_cache:
        with sqlite3.connect(CACHE_DB) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT recipe_cid, intent, model, output_cid AS output, output_kind, "
                "       tokens_used, dt_ms AS duration_ms, hit_count "
                "FROM recipes WHERE recipe_cid=?",
                (rc,)
            ).fetchone()
            if row and row["intent"] is not None:
                conn.execute(
                    "UPDATE recipes SET hit_count=COALESCE(hit_count,0)+1, last_hit_at=? WHERE recipe_cid=?",
                    (_now_iso(), rc),
                )
                conn.commit()
                return {
                    "recipe_cid": rc, "intent": "claude_escalate", "model": row["model"],
                    "output_kind": row["output_kind"], "output": row["output"],
                    "tokens_used": row["tokens_used"], "duration_ms": row["duration_ms"],
                    "cache_hit": True, "hit_count": (row["hit_count"] or 0) + 1, "source": "cache",
                }

    # Live call to Anthropic
    import sys
    sys.path.insert(0, str(ATLAS))
    try:
        from secrets_store import secret_get, master_key_load_or_create
        master_key_load_or_create()
        api_key = secret_get("ANTHROPIC_API_KEY", "main")
    except Exception as e:
        raise GenBridgeError(f"could not read ANTHROPIC_API_KEY from secrets_store: {e}")
    if not api_key:
        raise GenBridgeError("ANTHROPIC_API_KEY missing from secrets_store · run bin/commit_tree first")

    payload = json.dumps({
        "model": model,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "user", "content":
                f"{question}\n\n--- context ---\n{context}\n\n"
                "Answer concisely. No preamble. Return ONLY the answer."},
        ],
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=payload,
        headers={
            "Content-Type":      "application/json",
            "x-api-key":         api_key,
            "anthropic-version": "2023-06-01",
        },
        method="POST",
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            j = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise GenBridgeError(f"anthropic HTTP {e.code}: {e.read().decode('utf-8','replace')[:400]}")
    except Exception as e:
        raise GenBridgeError(f"anthropic call failed: {e}")
    duration_ms = int((time.monotonic() - t0) * 1000)

    # Extract text content from Anthropic's response shape
    text = ""
    for block in (j.get("content") or []):
        if block.get("type") == "text":
            text += block.get("text", "")
    tokens_used = (j.get("usage") or {}).get("output_tokens", 0)

    with sqlite3.connect(CACHE_DB) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO recipes "
            "(recipe_cid, workflow_kind, output_cid, computed_at, dt_ms, bin, "
            " intent, model, output_kind, tokens_used, hit_count, last_hit_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL)",
            (rc, "gen_cache:claude_escalate", text, _now_iso(), duration_ms,
             'gen_bridge', "claude_escalate", model, "text", tokens_used),
        )
        conn.commit()

    return {
        "recipe_cid": rc, "intent": "claude_escalate", "model": model,
        "output_kind": "text", "output": text,
        "tokens_used": tokens_used, "duration_ms": duration_ms,
        "cache_hit": False, "hit_count": 0, "source": "anthropic",
    }


# ─── speculative pre-generation · the "huge" piece ─────────────────


def speculate(
    *,
    current_state: str,
    k: int = 3,
    model: str = DEFAULT_MODEL_TEXT,
) -> dict:
    """Given a user state, predict top-K next intents AND pre-generate the
    UI element + Puppeteer macro for each. Cache all of them. Returns a
    summary so the caller can know what was speculated. When the user
    actually clicks, the next render checks the cache by (new_state_hash,
    intent) and gets an instant hit.
    """
    # 1. Ask LLM for top-K predicted next intents
    pred = generate(
        intent="next_intent",
        context=current_state,
        model=model,
        num_predict=200,
    )
    predicted = pred["output"]
    if not isinstance(predicted, list):
        predicted = []
    predicted = predicted[:k]

    speculations = []
    for entry in predicted:
        intent_detail = entry.get("intent", "") if isinstance(entry, dict) else str(entry)
        prob = entry.get("probability", 0.0) if isinstance(entry, dict) else 0.0

        # Pre-generate UI element for this branch
        ui = generate(
            intent="ui_element",
            context=current_state,
            intent_detail=intent_detail,
            model=model,
        )
        # Pre-generate puppeteer macro for the same branch
        macro = generate(
            intent="puppeteer_macro",
            context=current_state,
            intent_detail=intent_detail,
            model=model,
        )

        speculations.append({
            "predicted_intent": intent_detail,
            "probability":      prob,
            "ui_recipe_cid":    ui["recipe_cid"],
            "ui_cache_hit":     ui["cache_hit"],
            "macro_recipe_cid": macro["recipe_cid"],
            "macro_cache_hit":  macro["cache_hit"],
        })

    return {
        "current_state_hash": _recipe_cid("state", current_state, model),
        "predictions":        speculations,
        "k_requested":        k,
        "model":              model,
    }


# ─── cache stats (the metric · hit-rate is quality) ───────────────


def cache_stats(*, intent: Optional[str] = None) -> dict:
    _ensure_cache()
    with sqlite3.connect(CACHE_DB) as conn:
        conn.row_factory = sqlite3.Row
        if intent:
            rows = conn.execute(
                "SELECT COUNT(*) c, SUM(hit_count) h, SUM(tokens_used) t, "
                "       AVG(dt_ms) d FROM recipes WHERE intent=?",
                (intent,)
            ).fetchone()
        else:
            rows = conn.execute(
                "SELECT COUNT(*) c, SUM(hit_count) h, SUM(tokens_used) t, "
                "       AVG(dt_ms) d FROM recipes WHERE intent IS NOT NULL"
            ).fetchone()
        by_intent = conn.execute(
            "SELECT intent, COUNT(*) c, SUM(hit_count) h "
            "FROM recipes WHERE intent IS NOT NULL GROUP BY intent"
        ).fetchall()
    return {
        "entries":            rows["c"] or 0,
        "total_hits":         rows["h"] or 0,
        "total_tokens_saved": (rows["h"] or 0) * (rows["t"] or 0) // max(rows["c"] or 1, 1),
        "avg_gen_ms":         int(rows["d"] or 0),
        "by_intent":          [dict(r) for r in by_intent],
    }
