"""intake_pipeline.py — customer question/action intake DAG for lyv/ARCHVIZ hub.

Pipeline:
  intake → parse → validate → enrich → feature_engineer → predict → explain
  → branch → act → log → feedback → retrain_trigger

Every transform is reversible: each step records input_hash, output_hash, and
step_name so the session can be replayed laterally (re-run with new data or
new model, never mutating the original intake record).

Data-train bounds:
  MIN_TRAIN_STEPS = 5  (intake, parse, enrich, predict, act)
  MAX_TRAIN_STEPS = 12 (all steps including validate, feature_engineer, explain,
                        branch, log, feedback, retrain_trigger)
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from property_store import _conn, _now, get_property, get_assessor_parcel, create_insurance_canary, row_to_dict

try:
    import dcc_bridge
except Exception:
    dcc_bridge = None  # type: ignore

DB_PATH = Path("/data/Projects/ATLAS/stores/lyv.sqlite")


# Data-train bounds
# Minimum: the smallest runnable prediction chain (intake→parse→enrich→predict→branch→act→log)
MIN_TRAIN_STEPS = 7
# Maximum: every available step
MAX_TRAIN_STEPS = 12

STEPS = [
    "intake",
    "parse",
    "validate",
    "enrich",
    "feature_engineer",
    "predict",
    "explain",
    "branch",
    "act",
    "log",
    "feedback",
    "retrain_trigger",
]

VALID_INTENTS = {
    "buy",
    "sell",
    "insure",
    "compare",
    "view",
    "value",
    "question",
    "schedule",
    "refinance",
    "other",
}

VALID_BRANCHES = {
    "search_listings",
    "show_property",
    "insurance_canary",
    "schedule_showing",
    "compare_properties",
    "request_valuation",
    "capture_lead",
    "human_handoff",
}


def _hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _parse_price(text: str) -> int | None:
    # Skip numbers that are clearly bed/bath counts or small integers without context.
    beds, baths = _parse_beds_baths(text)
    for m in re.finditer(r"\$?([0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?|\d+(?:\.\d+)?)\s*(k|thousand|million|m)?", text, re.IGNORECASE):
        num = float(m.group(1).replace(",", ""))
        suffix = (m.group(2) or "").lower()
        # Ignore the number if it matches the bed/bath count (e.g., "3 bed").
        if beds is not None and int(num) == beds:
            continue
        if baths is not None and num == baths:
            continue
        # Require suffix, $ sign, or a large value to treat as price.
        if not suffix and not text[max(0, m.start() - 1):m.start()].startswith("$") and num < 10000:
            continue
        if suffix in ("k", "thousand"):
            num *= 1000
        elif suffix in ("m", "million"):
            num *= 1_000_000
        return int(num)
    return None


def _parse_beds_baths(text: str) -> tuple[int | None, float | None]:
    beds = None
    baths = None
    m = re.search(r"(\d+)\s*(?:bd|bed|bedroom|bedrooms)\b", text, re.IGNORECASE)
    if m:
        beds = int(m.group(1))
    m = re.search(r"(\d+(?:\.5)?)\s*(?:ba|bath|bathroom|bathrooms)\b", text, re.IGNORECASE)
    if m:
        baths = float(m.group(1))
    return beds, baths


def _parse_location(text: str) -> dict:
    # Very lightweight: pull city/town names by known Wakefield/MA list.
    towns = ["wakefield", "cambridge", "boston", "somerville", "lexington", "brookline"]
    found = [t for t in towns if t in text.lower()]
    zip_match = re.search(r"\b\d{5}\b", text)
    return {
        "cities": found,
        "zip": zip_match.group(0) if zip_match else None,
    }


def init_intake_schema():
    """Idempotent schema for intake sessions + transform logs."""
    c = _conn(row_factory=False)
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS lyv_intake_sessions (
            session_id TEXT PRIMARY KEY,
            source TEXT DEFAULT 'web',            -- web | api | voice | chat
            raw_query TEXT,
            raw_action TEXT,
            account_owner_email TEXT,
            customer_email TEXT,
            customer_phone TEXT,
            parsed_entities TEXT DEFAULT '{}',    -- JSON
            enrichment TEXT DEFAULT '{}',         -- JSON
            intent TEXT,
            intent_confidence REAL DEFAULT 0,
            branch TEXT,
            branch_reason TEXT,
            action_output TEXT DEFAULT '{}',      -- JSON
            transform_log TEXT DEFAULT '[]',      -- JSON array of {step,input_hash,output_hash,ts}
            status TEXT DEFAULT 'running',        -- running | completed | error | needs_human
            train_step_count INTEGER DEFAULT 0,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_lyv_intake_owner ON lyv_intake_sessions(account_owner_email);
        CREATE INDEX IF NOT EXISTS idx_lyv_intake_status ON lyv_intake_sessions(status);
        CREATE INDEX IF NOT EXISTS idx_lyv_intake_intent ON lyv_intake_sessions(intent);

        CREATE TABLE IF NOT EXISTS lyv_intake_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            outcome TEXT,                         -- accepted | declined | converted | spam
            notes TEXT,
            corrected_intent TEXT,
            corrected_branch TEXT,
            created_at TEXT,
            FOREIGN KEY (session_id) REFERENCES lyv_intake_sessions(session_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_lyv_feedback_session ON lyv_intake_feedback(session_id);
        """
    )
    c.commit()
    c.close()


def _log_step(session: dict, step: str, input_obj: Any, output_obj: Any) -> None:
    log = json.loads(session.get("transform_log") or "[]")
    log.append({
        "step": step,
        "input_hash": _hash(input_obj),
        "output_hash": _hash(output_obj),
        "ts": _now(),
    })
    session["transform_log"] = json.dumps(log)
    session["train_step_count"] = len([e for e in log if e["step"] in STEPS])
    session["updated_at"] = _now()


def step_intake(data: dict) -> dict:
    """Capture raw customer question/action and mint a session."""
    session_id = data.get("session_id") or _hash({"q": data.get("query", ""), "ts": _now()})
    return {
        "session_id": session_id,
        "source": data.get("source", "web"),
        "raw_query": data.get("query", ""),
        "raw_action": data.get("action", ""),
        "account_owner_email": data.get("account_owner_email"),
        "customer_email": data.get("customer_email"),
        "customer_phone": data.get("customer_phone"),
        "parsed_entities": json.dumps({}),
        "enrichment": json.dumps({}),
        "action_output": json.dumps({}),
        "transform_log": json.dumps([]),
        "status": "running",
        "train_step_count": 0,
        "created_at": _now(),
        "updated_at": _now(),
    }


def step_parse(session: dict) -> dict:
    """Extract structured entities from raw query/action."""
    text = f"{session.get('raw_query', '')} {session.get('raw_action', '')}".strip()
    price = _parse_price(text)
    beds, baths = _parse_beds_baths(text)
    location = _parse_location(text)

    # Intent keyword heuristics
    t = text.lower()
    intent_keywords = {
        "insure": ["insurance", "insure", "policy", "premium", "coverage", "ho3"],
        "buy": ["buy", "purchase", "looking for", "want a house", "want a home"],
        "sell": ["sell", "selling", "list my", "listing"],
        "compare": ["compare", "versus", "vs", "which"],
        "view": ["see", "tour", "visit", "showing", "open house"],
        "value": ["worth", "value", "appraisal", "estimate"],
        "schedule": ["schedule", "appointment", "book"],
        "refinance": ["refinance", "mortgage", "rate"],
    }
    scored = {intent: sum(1 for kw in keywords if kw in t) for intent, keywords in intent_keywords.items()}
    best = max(scored, key=scored.get) if max(scored.values()) > 0 else "question"

    entities = {
        "price": price,
        "beds": beds,
        "baths": baths,
        "location": location,
        "intent_guess": best,
        "keywords": [kw for intent, keywords in intent_keywords.items() for kw in keywords if kw in t],
    }
    session["parsed_entities"] = json.dumps(entities)
    _log_step(session, "parse", text, entities)
    return session


def step_validate(session: dict) -> dict:
    """Check whether we have enough signal to proceed."""
    entities = json.loads(session.get("parsed_entities") or "{}")
    enough = bool(entities.get("price") or entities.get("beds") or entities["location"].get("cities") or session.get("raw_query"))
    validation = {
        "has_query": bool(session.get("raw_query")),
        "has_action": bool(session.get("raw_action")),
        "has_price": bool(entities.get("price")),
        "has_location": bool(entities["location"].get("cities") or entities["location"].get("zip")),
        "enough_signal": enough,
    }
    if not enough:
        session["status"] = "needs_human"
    _log_step(session, "validate", entities, validation)
    return session


def step_enrich(session: dict) -> dict:
    """Look up property/assessor/insurance context."""
    entities = json.loads(session.get("parsed_entities") or "{}")
    enrichment: dict = {"properties": [], "parcels": [], "insurance_canary": None}

    # Search listings by city/price/beds
    from property_store import search_properties, search_assessor_parcels
    filters = {"limit": 5}
    loc = entities.get("location", {})
    if loc.get("cities"):
        filters["city"] = loc["cities"][0].title()
    if entities.get("min_price"):
        filters["min_price"] = entities["min_price"]
    if entities.get("max_price"):
        filters["max_price"] = entities["max_price"]
    if entities.get("beds"):
        filters["beds"] = entities["beds"]
    try:
        enrichment["properties"] = search_properties(filters)
    except Exception:
        enrichment["properties"] = []

    # If a specific property is referenced by address, try parcel lookup
    if loc.get("zip"):
        try:
            enrichment["parcels"] = search_assessor_parcels({"zip": loc["zip"], "limit": 5})
        except Exception:
            enrichment["parcels"] = []

    # Insurance canary if intent is insurance-related
    if entities.get("intent_guess") == "insure" or any(kw in (session.get("raw_query") or "").lower() for kw in ["insurance", "insure", "policy"]):
        try:
            canary = create_insurance_canary(
                slug=enrichment["properties"][0].get("slug") if enrichment["properties"] else None,
                query=session.get("raw_query"),
                account_owner_email=session.get("account_owner_email"),
                explicit_price=entities.get("price"),
            )
            enrichment["insurance_canary"] = canary.get("offer") if canary.get("ok") else None
        except Exception:
            enrichment["insurance_canary"] = None

    session["enrichment"] = json.dumps(enrichment)
    _log_step(session, "enrich", entities, enrichment)
    return session


def step_feature_engineer(session: dict) -> dict:
    """Build feature vector for prediction."""
    entities = json.loads(session.get("parsed_entities") or "{}")
    enrichment = json.loads(session.get("enrichment") or "{}")
    features = {
        "price_present": int(entities.get("price") is not None),
        "location_present": int(bool(entities.get("location", {}).get("cities"))),
        "beds_present": int(entities.get("beds") is not None),
        "baths_present": int(entities.get("baths") is not None),
        "intent_keyword_count": len(entities.get("keywords", [])),
        "has_insurance_word": int(any(w in (session.get("raw_query") or "").lower() for w in ["insurance", "insure", "policy"])),
        "property_match_count": len(enrichment.get("properties", [])),
        "parcel_match_count": len(enrichment.get("parcels", [])),
        "has_insurance_canary": int(enrichment.get("insurance_canary") is not None),
    }
    session["features"] = json.dumps(features)
    _log_step(session, "feature_engineer", enrichment, features)
    return session


def step_predict(session: dict) -> dict:
    """Predict intent and confidence from features."""
    entities = json.loads(session.get("parsed_entities") or "{}")
    features = json.loads(session.get("features") or "{}") or {}
    prior = entities.get("intent_guess", "question")

    # Simple weighted scoring
    scores = {intent: 0.0 for intent in VALID_INTENTS}
    scores[prior] += 0.3
    if features.get("has_insurance_word"):
        scores["insure"] += 0.45
    if features.get("price_present") and features.get("location_present"):
        scores["buy"] += 0.25
    if (features.get("property_match_count") or 0) > 0:
        scores["view"] += 0.2
    if "compare" in (session.get("raw_query") or "").lower() or "versus" in (session.get("raw_query") or "").lower():
        scores["compare"] += 0.5
    if "sell" in (session.get("raw_query") or "").lower() or "list" in (session.get("raw_query") or "").lower():
        scores["sell"] += 0.5
    if "schedule" in (session.get("raw_query") or "").lower() or "tour" in (session.get("raw_query") or "").lower():
        scores["schedule"] += 0.5

    total = sum(scores.values()) or 1.0
    normalized = {k: round(v / total, 3) for k, v in scores.items()}
    intent = max(normalized, key=normalized.get)
    confidence = normalized[intent]

    session["intent"] = intent
    session["intent_confidence"] = confidence
    prediction = {"intent": intent, "confidence": confidence, "distribution": normalized}
    _log_step(session, "predict", features, prediction)
    return session


def step_explain(session: dict) -> dict:
    """Generate human-readable explanation of the prediction."""
    entities = json.loads(session.get("parsed_entities") or "{}")
    intent = session.get("intent", "question")
    confidence = session.get("intent_confidence", 0)
    explanation = {
        "summary": f"Detected intent '{intent}' with confidence {confidence:.0%}.",
        "signals": entities.get("keywords", [])[:5],
    }
    _log_step(session, "explain", {"intent": intent, "confidence": confidence}, explanation)
    return session


def step_branch(session: dict) -> dict:
    """Map predicted intent to a business branch/action lane."""
    intent = session.get("intent", "question")
    enrichment = json.loads(session.get("enrichment") or "{}")
    branch_map = {
        "buy": "search_listings",
        "sell": "request_valuation",
        "insure": "insurance_canary",
        "compare": "compare_properties",
        "view": "schedule_showing",
        "value": "request_valuation",
        "schedule": "schedule_showing",
        "refinance": "human_handoff",
        "question": "capture_lead",
        "other": "capture_lead",
    }
    branch = branch_map.get(intent, "capture_lead")
    reason = f"intent={intent} → branch={branch}"
    if branch == "insurance_canary" and not enrichment.get("insurance_canary"):
        branch = "capture_lead"
        reason += " (no canary generated; hand to lead capture)"
    session["branch"] = branch
    session["branch_reason"] = reason
    _log_step(session, "branch", {"intent": intent}, {"branch": branch, "reason": reason})
    return session


def step_act(session: dict) -> dict:
    """Produce the concrete response/offer/next-step payload."""
    branch = session.get("branch", "capture_lead")
    enrichment = json.loads(session.get("enrichment") or "{}")
    entities = json.loads(session.get("parsed_entities") or "{}")
    intent = session.get("intent", "question")

    action_output: dict = {"branch": branch, "next_steps": []}
    if branch == "search_listings":
        action_output["next_steps"] = ["Return top 5 matching listings", "Offer filters by price/beds/city"]
        action_output["listings"] = enrichment.get("properties", [])
    elif branch == "insurance_canary":
        offer = enrichment.get("insurance_canary")
        action_output["next_steps"] = [f"Show HO3 offer with discounted premium ${offer.get('discounted_premium')}" if offer else "Capture lead for insurance quote"]
        action_output["offer"] = offer
    elif branch == "schedule_showing":
        action_output["next_steps"] = ["Show calendar picker", "Confirm property address"]
        action_output["properties"] = enrichment.get("properties", [])
    elif branch == "compare_properties":
        action_output["next_steps"] = ["Ask which properties to compare", "Generate comparison card"]
    elif branch == "request_valuation":
        action_output["next_steps"] = ["Collect address + property details", "Trigger assessor valuation"]
    elif branch == "human_handoff":
        action_output["next_steps"] = ["Route to licensed agent", "Schedule call"]
    else:
        action_output["next_steps"] = ["Capture contact info", "Send follow-up email"]

    action_output["response_text"] = (
        f"Thanks for your question about {intent}. "
        f"I'm routing you to: {branch.replace('_', ' ')}."
    )
    session["action_output"] = json.dumps(action_output)
    _log_step(session, "act", {"branch": branch}, action_output)
    return session


def step_log(session: dict) -> dict:
    """Persist final session state and emit append-only log record."""
    session["status"] = "completed"
    _log_step(session, "log", session.get("action_output"), {"status": "completed"})
    return session


def run_pipeline(data: dict, steps: list[str] | None = None, max_steps: int = MAX_TRAIN_STEPS) -> dict:
    """Run the intake DAG. Default is all steps up to max_steps."""
    steps = steps or STEPS[:max_steps]
    if len(steps) < MIN_TRAIN_STEPS:
        raise ValueError(f"minimum {MIN_TRAIN_STEPS} train steps required, got {len(steps)}")
    if len(steps) > MAX_TRAIN_STEPS:
        raise ValueError(f"maximum {MAX_TRAIN_STEPS} train steps allowed, got {len(steps)}")

    init_intake_schema()
    session = step_intake(data)
    step_funcs = {
        "intake": step_intake,
        "parse": step_parse,
        "validate": step_validate,
        "enrich": step_enrich,
        "feature_engineer": step_feature_engineer,
        "predict": step_predict,
        "explain": step_explain,
        "branch": step_branch,
        "act": step_act,
        "log": step_log,
    }

    for step_name in steps:
        if step_name == "intake":
            continue  # already done
        fn = step_funcs.get(step_name)
        if fn:
            session = fn(session)
        if step_name == "predict" and dcc_bridge:
            dcc_bridge.intent(
                "lyv_hub_intake_pipeline",
                "predict",
                session["session_id"],
                {"intent": session.get("intent"), "confidence": session.get("intent_confidence")},
                agent_id="lyv_hub_intake_pipeline",
            )
        if step_name == "retrain_trigger":
            # No-op in local SQLite mode; real retrain would queue a job.
            _log_step(session, "retrain_trigger", {"train_step_count": session.get("train_step_count")}, {"queued": False, "note": "local stub"})
        if step_name == "feedback":
            # Feedback is provided later, not computed here.
            _log_step(session, "feedback", {}, {"pending": True})

    _persist_session(session)
    if dcc_bridge:
        dcc_bridge.checkpoint(
            "lyv_hub_intake_pipeline",
            "completed",
            session["session_id"],
            {
                "intent": session.get("intent"),
                "branch": session.get("branch"),
                "train_step_count": session.get("train_step_count"),
                "max_steps": len(steps),
            },
            agent_id="lyv_hub_intake_pipeline",
        )
    return session


def session_to_api(session: dict) -> dict:
    """Return a copy of the session with JSON fields parsed to Python objects."""
    out = dict(session)
    for k in ("parsed_entities", "enrichment", "action_output", "features", "transform_log"):
        default = "[]" if k == "transform_log" else "{}"
        out[k] = json.loads(out.get(k) or default)
    return out


def _persist_session(session: dict) -> None:
    c = _conn(row_factory=False)
    c.execute(
        """
        INSERT INTO lyv_intake_sessions
        (session_id, source, raw_query, raw_action, account_owner_email, customer_email, customer_phone,
         parsed_entities, enrichment, intent, intent_confidence, branch, branch_reason, action_output,
         transform_log, status, train_step_count, created_at, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT (session_id) DO UPDATE SET
            source=excluded.source,
            raw_query=excluded.raw_query,
            raw_action=excluded.raw_action,
            account_owner_email=excluded.account_owner_email,
            customer_email=excluded.customer_email,
            customer_phone=excluded.customer_phone,
            parsed_entities=excluded.parsed_entities,
            enrichment=excluded.enrichment,
            intent=excluded.intent,
            intent_confidence=excluded.intent_confidence,
            branch=excluded.branch,
            branch_reason=excluded.branch_reason,
            action_output=excluded.action_output,
            transform_log=excluded.transform_log,
            status=excluded.status,
            train_step_count=excluded.train_step_count,
            updated_at=excluded.updated_at
        """,
        (
            session["session_id"], session["source"], session["raw_query"], session["raw_action"],
            session.get("account_owner_email"), session.get("customer_email"), session.get("customer_phone"),
            session["parsed_entities"], session["enrichment"], session.get("intent"), session.get("intent_confidence", 0),
            session.get("branch"), session.get("branch_reason"), session["action_output"],
            session["transform_log"], session["status"], session["train_step_count"],
            session["created_at"], session["updated_at"],
        ),
    )
    c.commit()
    c.close()


def get_session(session_id: str) -> dict | None:
    init_intake_schema()
    c = _conn()
    row = c.execute("SELECT * FROM lyv_intake_sessions WHERE session_id=?", (session_id,)).fetchone()
    if not row:
        c.close()
        return None
    out = row_to_dict(row)
    for k in ("parsed_entities", "enrichment", "action_output", "transform_log"):
        default = "[]" if k == "transform_log" else "{}"
        out[k] = json.loads(out.get(k) or default)
    c.close()
    return out


def list_sessions(account_owner_email: str | None = None, status: str | None = None, intent: str | None = None, limit: int = 50) -> list[dict]:
    init_intake_schema()
    c = _conn()
    q = "SELECT * FROM lyv_intake_sessions WHERE 1=1"
    vals = []
    if account_owner_email:
        q += " AND account_owner_email=?"
        vals.append(account_owner_email)
    if status:
        q += " AND status=?"
        vals.append(status)
    if intent:
        q += " AND intent=?"
        vals.append(intent)
    q += " ORDER BY updated_at DESC LIMIT ?"
    vals.append(min(limit, 200))
    rows = c.execute(q, vals).fetchall()
    out = []
    for r in rows:
        d = row_to_dict(r)
        for k in ("parsed_entities", "enrichment", "action_output", "transform_log"):
            d[k] = json.loads(d.get(k) or "{}" if k != "transform_log" else "[]")
        out.append(d)
    c.close()
    return out


def add_feedback(session_id: str, data: dict) -> dict:
    init_intake_schema()
    c = _conn(row_factory=False)
    now = _now()
    rowid = c.execute(
        "INSERT INTO lyv_intake_feedback (session_id, outcome, notes, corrected_intent, corrected_branch, created_at) VALUES (?,?,?,?,?,?) RETURNING id",
        (session_id, data.get("outcome"), data.get("notes"), data.get("corrected_intent"), data.get("corrected_branch"), now),
    ).fetchone()[0]
    # Update session transform log to note feedback received
    session = get_session(session_id)
    if session:
        log = session.get("transform_log", [])
        log.append({"step": "feedback", "outcome": data.get("outcome"), "ts": now})
        c.execute(
            "UPDATE lyv_intake_sessions SET transform_log=?, updated_at=? WHERE session_id=?",
            (json.dumps(log), now, session_id),
        )
    c.commit()
    c.close()
    return {"ok": True, "feedback_id": rowid}


def replay_session(session_id: str, steps: list[str] | None = None) -> dict:
    """Re-run a session laterally with the same intake but new pipeline steps."""
    session = get_session(session_id)
    if not session:
        return {"ok": False, "error": "session not found"}
    data = {
        "session_id": session_id,
        "source": session.get("source"),
        "query": session.get("raw_query"),
        "action": session.get("raw_action"),
        "account_owner_email": session.get("account_owner_email"),
        "customer_email": session.get("customer_email"),
        "customer_phone": session.get("customer_phone"),
    }
    return run_pipeline(data, steps=steps)
