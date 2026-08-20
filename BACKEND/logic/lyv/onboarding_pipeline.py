"""onboarding_pipeline.py — user onboarding workflow for lyv/ARCHVIZ hub.

Pipeline:
  signup → verify_identity → collect_profile → select_interests
  → provision_tenant → grant_hub_access → welcome → log

Every transform is reversible via the same input_hash/output_hash log used by
intake_pipeline. The onboarding DAG is a separate lane from question/action
intake but reuses the same `lyv_intake_sessions` table with source='onboarding'.

Data-train bounds:
  MIN_TRAIN_STEPS = 6 (signup, verify_identity, collect_profile, select_interests,
                       provision_tenant, log)
  MAX_TRAIN_STEPS = 8 (all steps including grant_hub_access and welcome)
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from property_store import _conn, _now, row_to_dict
from intake_pipeline import _persist_session as _persist_intake_session
from intake_pipeline import init_intake_schema

try:
    import dcc_bridge
except Exception:
    dcc_bridge = None  # type: ignore

DB_PATH = Path("/data/Projects/ATLAS/stores/lyv.sqlite")

# Data-train bounds
MIN_TRAIN_STEPS = 6
MAX_TRAIN_STEPS = 8

ONBOARDING_STEPS = [
    "signup",
    "verify_identity",
    "collect_profile",
    "select_interests",
    "provision_tenant",
    "grant_hub_access",
    "welcome",
    "log",
]

DEFAULT_HUBS = {
    "lyv": {"role": "customer", "scopes": ["properties", "leads", "intake"]},
    "lennox": {"role": "customer", "scopes": ["insurance_canary"]},
    "homerender3d": {"role": "viewer", "scopes": ["renders"]},
}


def _hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _extract_email(text: str) -> str | None:
    m = re.search(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", text)
    return m.group(0) if m else None


def _extract_phone(text: str) -> str | None:
    m = re.search(r"\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}", text)
    return m.group(0) if m else None


def _extract_name(text: str) -> str | None:
    # Very lightweight: first capitalized two-word sequence
    m = re.search(r"([A-Z][a-z]+\s[A-Z][a-z]+)", text)
    return m.group(1) if m else None


def init_onboarding_schema():
    """Idempotent schema; reuses lyv_intake_sessions with source='onboarding'."""
    init_intake_schema()
    c = _conn(row_factory=False)
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS lyv_onboarding_profiles (
            session_id TEXT PRIMARY KEY,
            email TEXT UNIQUE,
            phone TEXT,
            display_name TEXT,
            role TEXT DEFAULT 'customer',
            interests TEXT DEFAULT '[]',
            hub_access TEXT DEFAULT '{}',
            tenant_id TEXT,
            status TEXT DEFAULT 'active',
            created_at TEXT,
            updated_at TEXT,
            FOREIGN KEY (session_id) REFERENCES lyv_intake_sessions(session_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_lyv_onboarding_email ON lyv_onboarding_profiles(email);
        """
    )
    c.commit()
    c.close()


def step_signup(data: dict) -> dict:
    """Mint onboarding session from signup payload."""
    session_id = data.get("session_id") or _hash({"email": data.get("email", ""), "ts": _now()})
    return {
        "session_id": session_id,
        "source": "onboarding",
        "raw_query": data.get("welcome_message", ""),
        "raw_action": "signup",
        "account_owner_email": data.get("account_owner_email"),
        "customer_email": data.get("email"),
        "customer_phone": data.get("phone"),
        "parsed_entities": json.dumps({}),
        "enrichment": json.dumps({}),
        "action_output": json.dumps({}),
        "transform_log": json.dumps([]),
        "status": "running",
        "train_step_count": 0,
        "created_at": _now(),
        "updated_at": _now(),
    }


def step_verify_identity(session: dict) -> dict:
    """Extract email/phone/name and run lightweight validation."""
    text = f"{session.get('raw_query', '')} {session.get('customer_email') or ''} {session.get('customer_phone') or ''}".strip()
    entities = {
        "email": session.get("customer_email") or _extract_email(text),
        "phone": session.get("customer_phone") or _extract_phone(text),
        "display_name": _extract_name(text),
        "validation": {
            "has_email": bool(session.get("customer_email") or _extract_email(text)),
            "has_phone": bool(session.get("customer_phone") or _extract_phone(text)),
        },
    }
    session["parsed_entities"] = json.dumps(entities)
    _log_step(session, "verify_identity", text, entities)
    return session


def step_collect_profile(session: dict) -> dict:
    """Build profile from explicit fields or inferred defaults."""
    parsed = json.loads(session.get("parsed_entities") or "{}")
    profile = {
        "display_name": parsed.get("display_name") or session.get("customer_email", "").split("@")[0],
        "role": "customer",
        "timezone": "America/New_York",
        "language": "en",
    }
    enrichment = json.loads(session.get("enrichment") or "{}")
    enrichment["profile"] = profile
    session["enrichment"] = json.dumps(enrichment)
    _log_step(session, "collect_profile", parsed, profile)
    return session


def step_select_interests(session: dict, interests: list[str] | None = None) -> dict:
    """Capture declared interests (buy, sell, insure, rent, build, invest)."""
    parsed = json.loads(session.get("parsed_entities") or "{}")
    declared = interests or []
    # If no explicit interests, infer from welcome message or prior intake signal.
    if not declared and session.get("raw_query"):
        q = session.get("raw_query").lower()
        keyword_map = {
            "buy": ["buy", "purchase", "house", "home"],
            "sell": ["sell", "listing", "list"],
            "insure": ["insurance", "insure", "policy"],
            "rent": ["rent", "lease", "tenant"],
            "build": ["build", "builder", "construction"],
            "invest": ["invest", "investment", "rental property"],
        }
        for interest, keywords in keyword_map.items():
            if any(kw in q for kw in keywords):
                declared.append(interest)
    if not declared:
        declared = ["buy"]
    parsed["interests"] = list(set(declared))
    session["parsed_entities"] = json.dumps(parsed)
    _log_step(session, "select_interests", {}, {"interests": parsed["interests"]})
    return session


def step_provision_tenant(session: dict) -> dict:
    """Create tenant namespace for the new user."""
    parsed = json.loads(session.get("parsed_entities") or "{}")
    email = parsed.get("email")
    tenant_id = re.sub(r"[^a-z0-9]", "", (email or session["session_id"]).lower())[:32]
    parsed["tenant_id"] = tenant_id
    session["parsed_entities"] = json.dumps(parsed)
    enrichment = json.loads(session.get("enrichment") or "{}")
    enrichment["tenant"] = {"tenant_id": tenant_id, "status": "provisioned"}
    session["enrichment"] = json.dumps(enrichment)
    _log_step(session, "provision_tenant", parsed, enrichment["tenant"])
    return session


def step_grant_hub_access(session: dict, hubs: dict | None = None) -> dict:
    """Assign hub roles/scopes based on interests."""
    parsed = json.loads(session.get("parsed_entities") or "{}")
    interests = set(parsed.get("interests", []))
    hub_access = hubs or {}
    if not hub_access:
        if "buy" in interests or "sell" in interests or "rent" in interests or "invest" in interests:
            hub_access["lyv"] = DEFAULT_HUBS["lyv"]
        if "insure" in interests:
            hub_access["lennox"] = DEFAULT_HUBS["lennox"]
        if "buy" in interests or "sell" in interests:
            hub_access["homerender3d"] = DEFAULT_HUBS["homerender3d"]
        if not hub_access:
            hub_access["lyv"] = DEFAULT_HUBS["lyv"]
    parsed["hub_access"] = hub_access
    session["parsed_entities"] = json.dumps(parsed)
    _log_step(session, "grant_hub_access", {"interests": list(interests)}, hub_access)
    return session


def step_welcome(session: dict) -> dict:
    """Generate welcome payload + first action."""
    parsed = json.loads(session.get("parsed_entities") or "{}")
    enrichment = json.loads(session.get("enrichment") or "{}")
    interests = parsed.get("interests", [])
    hub_access = parsed.get("hub_access", {})
    welcome = {
        "message": f"Welcome to ATLAS, {enrichment.get('profile', {}).get('display_name', 'friend')}!",
        "interests": interests,
        "hubs": list(hub_access.keys()),
        "next_steps": [
            f"Explore the {list(hub_access.keys())[0]} hub" if hub_access else "Complete your profile",
            "Run your first property search or insurance check",
        ],
        "onboarding_complete": True,
    }
    action_output = {"branch": "onboarding", "welcome": welcome, "hub_access": hub_access}
    session["action_output"] = json.dumps(action_output)
    _log_step(session, "welcome", parsed, action_output)
    return session


def step_log_onboarding(session: dict) -> dict:
    """Persist onboarding profile and mark session complete."""
    session["status"] = "completed"
    _log_step(session, "log", session.get("action_output"), {"status": "completed"})
    _persist_profile(session)
    return session


def _log_step(session: dict, step: str, input_obj: Any, output_obj: Any) -> None:
    log = json.loads(session.get("transform_log") or "[]")
    log.append({
        "step": step,
        "input_hash": _hash(input_obj),
        "output_hash": _hash(output_obj),
        "ts": _now(),
    })
    session["transform_log"] = json.dumps(log)
    session["train_step_count"] = len([e for e in log if e["step"] in ONBOARDING_STEPS])
    session["updated_at"] = _now()


def _persist_profile(session: dict) -> None:
    parsed = json.loads(session.get("parsed_entities") or "{}")
    enrichment = json.loads(session.get("enrichment") or "{}")
    profile = enrichment.get("profile", {})
    tenant = enrichment.get("tenant", {})
    c = _conn(row_factory=False)
    c.execute(
        """
        INSERT INTO lyv_onboarding_profiles
        (session_id, email, phone, display_name, role, interests, hub_access, tenant_id, status, created_at, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT (email) DO UPDATE SET
            session_id=excluded.session_id,
            phone=excluded.phone,
            display_name=excluded.display_name,
            role=excluded.role,
            interests=excluded.interests,
            hub_access=excluded.hub_access,
            tenant_id=excluded.tenant_id,
            status=excluded.status,
            updated_at=excluded.updated_at
        """,
        (
            session["session_id"],
            parsed.get("email"),
            parsed.get("phone"),
            profile.get("display_name"),
            profile.get("role", "customer"),
            json.dumps(parsed.get("interests", [])),
            json.dumps(parsed.get("hub_access", {})),
            tenant.get("tenant_id"),
            session["status"],
            session["created_at"],
            session["updated_at"],
        ),
    )
    c.commit()
    c.close()


def run_onboarding(data: dict, steps: list[str] | None = None, max_steps: int = MAX_TRAIN_STEPS) -> dict:
    """Run the onboarding DAG."""
    steps = steps or ONBOARDING_STEPS[:max_steps]
    if len(steps) < MIN_TRAIN_STEPS:
        raise ValueError(f"minimum {MIN_TRAIN_STEPS} onboarding steps required, got {len(steps)}")
    if len(steps) > MAX_TRAIN_STEPS:
        raise ValueError(f"maximum {MAX_TRAIN_STEPS} onboarding steps allowed, got {len(steps)}")

    init_onboarding_schema()
    session = step_signup(data)
    if dcc_bridge:
        dcc_bridge.intent(
            "lyv_hub_onboarding_pipeline",
            "signup",
            session["session_id"],
            {"email": data.get("email"), "source": "onboarding"},
            agent_id="lyv_hub_onboarding_pipeline",
        )
    step_funcs = {
        "verify_identity": step_verify_identity,
        "collect_profile": step_collect_profile,
        "select_interests": lambda s: step_select_interests(s, data.get("interests")),
        "provision_tenant": step_provision_tenant,
        "grant_hub_access": lambda s: step_grant_hub_access(s, data.get("hub_access")),
        "welcome": step_welcome,
        "log": step_log_onboarding,
    }

    for step_name in steps:
        if step_name == "signup":
            continue
        fn = step_funcs.get(step_name)
        if fn:
            session = fn(session)

    _persist_intake_session(session)
    if dcc_bridge:
        parsed = json.loads(session.get("parsed_entities") or "{}")
        enrichment = json.loads(session.get("enrichment") or "{}")
        dcc_bridge.checkpoint(
            "lyv_hub_onboarding_pipeline",
            "completed",
            session["session_id"],
            {
                "tenant_id": parsed.get("tenant_id") or enrichment.get("tenant", {}).get("tenant_id"),
                "email": parsed.get("email"),
                "interests": parsed.get("interests", []),
                "train_step_count": session.get("train_step_count"),
                "max_steps": len(steps),
            },
            agent_id="lyv_hub_onboarding_pipeline",
        )
    return session


def profile_to_api(profile: dict) -> dict:
    """Flatten onboarding profile for API response."""
    if not profile:
        return profile
    if isinstance(profile.get("parsed_entities"), str):
        profile["parsed_entities"] = json.loads(profile["parsed_entities"] or "{}")
    if isinstance(profile.get("enrichment"), str):
        profile["enrichment"] = json.loads(profile["enrichment"] or "{}")
    parsed = profile.get("parsed_entities", {})
    enrichment = profile.get("enrichment", {})
    out = {
        "session_id": profile.get("session_id"),
        "source": profile.get("source"),
        "email": profile.get("email") or parsed.get("email"),
        "phone": profile.get("phone") or parsed.get("phone"),
        "display_name": profile.get("display_name") or enrichment.get("profile", {}).get("display_name"),
        "role": profile.get("role") or enrichment.get("profile", {}).get("role", "customer"),
        "interests": profile.get("interests") if profile.get("interests") is not None else parsed.get("interests", []),
        "hub_access": profile.get("hub_access") if profile.get("hub_access") is not None else parsed.get("hub_access", {}),
        "tenant_id": profile.get("tenant_id") or parsed.get("tenant_id") or enrichment.get("tenant", {}).get("tenant_id"),
        "profile_status": profile.get("profile_status", "active"),
        "action_output": profile.get("action_output", {}),
        "transform_log": profile.get("transform_log", []),
        "train_step_count": profile.get("train_step_count", 0),
        "status": profile.get("status"),
        "created_at": profile.get("created_at"),
        "updated_at": profile.get("updated_at"),
    }
    return out


def get_onboarding_profile(session_id: str) -> dict | None:
    init_onboarding_schema()
    c = _conn()
    row = c.execute(
        """
        SELECT s.*, p.email, p.phone, p.display_name, p.role, p.interests, p.hub_access, p.tenant_id, p.status AS profile_status
        FROM lyv_intake_sessions s
        LEFT JOIN lyv_onboarding_profiles p ON p.session_id = s.session_id
        WHERE s.session_id=? AND s.source='onboarding'
        """,
        (session_id,),
    ).fetchone()
    if not row:
        c.close()
        return None
    out = row_to_dict(row)
    for k in ("parsed_entities", "enrichment", "action_output", "transform_log", "interests", "hub_access"):
        default = "[]" if k in ("transform_log", "interests") else "{}"
        out[k] = json.loads(out.get(k) or default)
    c.close()
    return profile_to_api(out)


def list_onboarding_profiles(limit: int = 50) -> list[dict]:
    init_onboarding_schema()
    c = _conn()
    rows = c.execute(
        """
        SELECT s.*, p.email, p.display_name, p.role, p.interests, p.hub_access, p.tenant_id
        FROM lyv_intake_sessions s
        JOIN lyv_onboarding_profiles p ON p.session_id = s.session_id
        WHERE s.source='onboarding'
        ORDER BY s.updated_at DESC
        LIMIT ?
        """,
        (min(limit, 200),),
    ).fetchall()
    out = []
    for r in rows:
        d = row_to_dict(r)
        for k in ("parsed_entities", "enrichment", "action_output", "transform_log", "interests", "hub_access"):
            default = "[]" if k in ("transform_log", "interests") else "{}"
            d[k] = json.loads(d.get(k) or default)
        out.append(profile_to_api(d))
    c.close()
    return out


def replay_onboarding(session_id: str, steps: list[str] | None = None) -> dict:
    """Re-run onboarding laterally with same signup data."""
    profile = get_onboarding_profile(session_id)
    if not profile:
        return {"ok": False, "error": "onboarding profile not found"}
    data = {
        "session_id": session_id,
        "email": profile.get("email"),
        "phone": profile.get("phone"),
        "welcome_message": profile.get("raw_query"),
        "account_owner_email": profile.get("account_owner_email"),
        "interests": profile.get("interests", []),
        "hub_access": profile.get("hub_access", {}),
    }
    return run_onboarding(data, steps=steps)
