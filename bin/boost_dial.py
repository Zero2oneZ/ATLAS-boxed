"""Boost Dial backend — gesture-summoned per-turn intensity control.

The Boost Dial is a transient, gesture-summoned overlay that lets a user
dial up/down four hidden knobs on a single chat turn:

  * Effort       — model tier + reasoning depth
  * Context      — Tiered RAG retrieval budget
  * Importance   — billing event class / pin weight
  * Speed        — sync vs async, parallelism budget

This module is the BACKEND of that primitive. It is intentionally pure
(stdlib only, no side effects from the mapping functions) so the same
state object can be:

  * received from the frontend gesture handler (`from_query_params`)
  * applied to an outbound request (`apply_to_request`)
  * echoed back to the chat feed as an ephemeral state card
    (`encode_for_chat_card`)
  * looked up by tenant or per-Case default

Per-tenant defaults live in   slugs/<tenant>.boost_defaults.json
Per-Case defaults live in     entities/case_<id>.json under the optional
                              key `boost_defaults`.

Frontend (web/app.jsx) and dispatch (server.py) wire the gesture and the
actual API calls. This file owns the SHAPE and the MAPPINGS only.

Design references:
  * docs/UX/boost-dial.md       — full gesture spec
  * forge/STUB_DISCIPLINE.md    — stub ledger contract
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields, replace
from typing import Any, Dict, Mapping, Optional

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ATLAS_ROOT = "/data/Projects/ATLAS"
SLUGS_DIR = os.path.join(ATLAS_ROOT, "slugs")
ENTITIES_DIR = os.path.join(ATLAS_ROOT, "entities")

# Dimension metadata. The frontend reads this (via /api/boost/dimensions if
# server.py exposes it) to render the mode pill, the bar color hint, and the
# default value. Scale is fixed at 5 per the UX doc.
DIMENSIONS: Dict[str, Dict[str, Any]] = {
    "effort":     {"icon": "🔥", "scale": 5, "default": 3,
                   "color": "#ffb13b",
                   "description": "model tier + reasoning depth"},
    "context":    {"icon": "📚", "scale": 5, "default": 3,
                   "color": "#58a6ff",
                   "description": "RAG retrieval budget"},
    "importance": {"icon": "⭐", "scale": 5, "default": 3,
                   "color": "#ffd24a",
                   "description": "billing event class + pin weight"},
    "speed":      {"icon": "⚡", "scale": 5, "default": 3,
                   "color": "#39ddff",
                   "description": "sync vs async + parallelism"},
}

_DEFAULT_VALUE = 3
_MIN_VALUE = 1
_MAX_VALUE = 5


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------

class BoostError(Exception):
    """Raised for any malformed boost state or invalid dimension value."""


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BoostState:
    """Per-turn boost dial state. All four dimensions, integer 1..5.

    Immutable (frozen) so it's safe to share across threads + treat as a
    value object. Use `replace(state, effort=4)` to derive a new state.

    Defaults: every dimension is 3 (the "resting" mid-point per UX doc).
    """
    effort: int = _DEFAULT_VALUE
    context: int = _DEFAULT_VALUE
    importance: int = _DEFAULT_VALUE
    speed: int = _DEFAULT_VALUE

    def __post_init__(self) -> None:
        for f in fields(self):
            v = getattr(self, f.name)
            if not isinstance(v, int) or isinstance(v, bool):
                raise BoostError(
                    f"boost dimension {f.name!r} must be int, got {type(v).__name__}"
                )
            if v < _MIN_VALUE or v > _MAX_VALUE:
                raise BoostError(
                    f"boost dimension {f.name!r}={v} out of range [{_MIN_VALUE},{_MAX_VALUE}]"
                )

    # ---- JSON helpers ----
    def to_dict(self) -> Dict[str, int]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "BoostState":
        """Build a BoostState from any mapping; missing keys default to 3.

        Accepts ints OR ints-as-strings (frontend query params arrive as str).
        """
        kwargs: Dict[str, int] = {}
        for f in fields(cls):
            raw = d.get(f.name, _DEFAULT_VALUE)
            kwargs[f.name] = _coerce_int(raw, f.name)
        return cls(**kwargs)


def _coerce_int(raw: Any, field_name: str) -> int:
    """Coerce a query-param value to int, clamped to [1,5].

    Raises BoostError on garbage (non-numeric strings, None-after-strip, etc.)
    rather than silently defaulting — the frontend should never send junk.
    """
    if raw is None or raw == "":
        return _DEFAULT_VALUE
    if isinstance(raw, bool):
        # treat as garbage; bools sneak past int() and ruin our day
        raise BoostError(f"boost dimension {field_name!r} got bool, expected int")
    try:
        v = int(raw)
    except (TypeError, ValueError):
        raise BoostError(
            f"boost dimension {field_name!r} got non-numeric value {raw!r}"
        )
    # Clamp rather than reject — UI sliders can briefly overshoot during
    # animation; the backend should accept a clamped value and move on.
    if v < _MIN_VALUE:
        v = _MIN_VALUE
    elif v > _MAX_VALUE:
        v = _MAX_VALUE
    return v


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

def get_default() -> BoostState:
    """Return the resting state (all 3s) — the global system default."""
    return BoostState()


def from_query_params(params: Mapping[str, Any]) -> BoostState:
    """Parse query params from frontend gesture handler.

    Frontend sends keys like `boost_effort=4&boost_context=2`. Missing keys
    default to 3. Out-of-range values are clamped to [1,5].
    """
    if not isinstance(params, Mapping):
        raise BoostError(f"from_query_params expected mapping, got {type(params).__name__}")
    extracted: Dict[str, Any] = {}
    for f in fields(BoostState):
        key = f"boost_{f.name}"
        if key in params:
            extracted[f.name] = params[key]
        elif f.name in params:
            # Also accept bare keys (effort, context, ...) for direct API use
            extracted[f.name] = params[f.name]
    return BoostState.from_dict(extracted)


# ---------------------------------------------------------------------------
# Per-tenant + per-Case defaults
# ---------------------------------------------------------------------------

def _tenant_default_path(tenant: str) -> str:
    safe = _safe_slug(tenant)
    return os.path.join(SLUGS_DIR, f"{safe}.boost_defaults.json")


def _safe_slug(s: str) -> str:
    """Reject path-traversal in tenant/case ids; the rest of ATLAS uses
    the same defensive pattern (case_grammar, secrets_store, etc.)."""
    if not s or not isinstance(s, str):
        raise BoostError(f"slug must be non-empty str, got {type(s).__name__}")
    if "/" in s or "\\" in s or ".." in s or s.startswith("."):
        raise BoostError(f"slug {s!r} contains illegal characters")
    return s


def get_tenant_default(tenant: str) -> BoostState:
    """Read slugs/<tenant>.boost_defaults.json if it exists, else system default.

    Malformed files do NOT raise — they fall back to the system default and
    let the caller continue. Per the simplicity NORTHSTAR, a busted JSON
    file should not break a chat turn for a customer.
    """
    path = _tenant_default_path(tenant)
    if not os.path.exists(path):
        return get_default()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return get_default()
    if not isinstance(payload, dict):
        return get_default()
    try:
        return BoostState.from_dict(payload)
    except BoostError:
        return get_default()


def set_tenant_default(tenant: str, state: BoostState) -> None:
    """Write tenant default to slugs/<tenant>.boost_defaults.json.

    Creates SLUGS_DIR if missing. Writes atomically via tmp-then-rename so a
    crash mid-write never leaves a half-written file (which the read path
    would silently fall back from but we'd rather not deal with).
    """
    if not isinstance(state, BoostState):
        raise BoostError(
            f"set_tenant_default expected BoostState, got {type(state).__name__}"
        )
    path = _tenant_default_path(tenant)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state.to_dict(), fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def _case_path(case_id: str) -> str:
    safe = _safe_slug(case_id)
    # ATLAS stores cases as entities/case_<id>.json — both with and without
    # the case_ prefix get supported because callers pass either shape.
    if safe.startswith("case_"):
        return os.path.join(ENTITIES_DIR, f"{safe}.json")
    return os.path.join(ENTITIES_DIR, f"case_{safe}.json")


def get_case_default(tenant: str, case_id: str) -> BoostState:
    """Read Case spec's optional `boost_defaults` field.

    Cascade: case-level override → tenant-level override → system default.
    A missing case file or malformed JSON falls back to the tenant default
    (never raises).
    """
    path = _case_path(case_id)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                spec = json.load(fh)
            overrides = spec.get("boost_defaults") if isinstance(spec, dict) else None
            if isinstance(overrides, dict):
                # Merge ONTO the tenant default so a case can override just
                # one dimension and inherit the other three from the tenant.
                base = get_tenant_default(tenant).to_dict()
                base.update({k: overrides[k] for k in overrides if k in base})
                try:
                    return BoostState.from_dict(base)
                except BoostError:
                    return get_tenant_default(tenant)
        except (OSError, json.JSONDecodeError):
            pass
    return get_tenant_default(tenant)


# ---------------------------------------------------------------------------
# Apply to outbound request
# ---------------------------------------------------------------------------

def apply_to_request(state: BoostState, base_request: Mapping[str, Any]) -> Dict[str, Any]:
    """Return a NEW request dict with boost-derived settings merged in.

    Does not mutate `base_request`. The mappings are pure functions of the
    state and a snapshot of the dimension scales — easy to test, easy to
    reason about. server.py is responsible for actually CONSUMING the
    resulting hints (selecting a model, sizing the RAG window, etc.).

    The merged request shape adds these keys under `boost_hints` so existing
    request fields are never clobbered:

        {
          ... base_request ...,
          "boost_state":  {"effort": 3, "context": 3, ...},
          "boost_hints":  {
              "model_tier":      "balanced",
              "reasoning":       "default",
              "retry_on_low_confidence": False,
              "rag_budget":      {"project": 50, "chat": 30, "agent": 20},
              "rag_cross_tenant_candidates": False,
              "billing_event_class": "standard",
              "pin_chunk":        False,
              "anchor_weight":    1.0,
              "concurrency_mode": "async",
              "parallelism":      2,
              "skip_codie":       False,
              "skip_cascade":     False,
          },
        }
    """
    if not isinstance(state, BoostState):
        raise BoostError(
            f"apply_to_request expected BoostState, got {type(state).__name__}"
        )
    if not isinstance(base_request, Mapping):
        raise BoostError(
            f"apply_to_request expected mapping for base_request, got {type(base_request).__name__}"
        )

    out: Dict[str, Any] = dict(base_request)  # shallow copy — pure
    out["boost_state"] = state.to_dict()
    out["boost_hints"] = {
        **_effort_hints(state.effort),
        **_context_hints(state.context),
        **_importance_hints(state.importance),
        **_speed_hints(state.speed),
    }
    return out


# ---- per-dimension mappers (pure) ----

def _effort_hints(v: int) -> Dict[str, Any]:
    """Effort 1..5 → model tier + reasoning + retry policy.

    STUB: the model_tier strings ("qwen2.5:0.5b" / "sonnet" / "opus") are
    HINTS that server.py's router will translate to actual API calls.
    Until the LLM router is reachable from this module, we return the
    advisory dict and let the caller dispatch.
    """
    # STUB: hint dict — actual model dispatch lives in server.py's router.
    # Ledger: forge/stubs.jsonl entry severity=medium.
    if v == 1:
        return {"model_tier": "fast",     "reasoning": "none",
                "retry_on_low_confidence": False, "skip_codie": False}
    if v == 2:
        return {"model_tier": "fast",     "reasoning": "shallow",
                "retry_on_low_confidence": False, "skip_codie": False}
    if v == 3:
        return {"model_tier": "balanced", "reasoning": "default",
                "retry_on_low_confidence": False, "skip_codie": False}
    if v == 4:
        return {"model_tier": "balanced", "reasoning": "deep",
                "retry_on_low_confidence": True,  "skip_codie": False}
    # v == 5
    return {"model_tier": "max",          "reasoning": "deep",
            "retry_on_low_confidence": True,  "skip_codie": True}


def _context_hints(v: int) -> Dict[str, Any]:
    """Context 1..5 → tiered-RAG budget triple (project / chat / agent).

    Budgets are token-rough top_k slots for the tiered_rag cascade. The
    actual cascade lives in vector_db.py; these numbers match the doc-spec
    `default budget 50/30/20` (level 3) and `max cascade 200/120/80`
    (level 5).
    """
    if v == 1:
        return {"rag_budget": {"project": 0,   "chat": 0,   "agent": 0},
                "rag_cross_tenant_candidates": False}
    if v == 2:
        return {"rag_budget": {"project": 20,  "chat": 15,  "agent": 10},
                "rag_cross_tenant_candidates": False}
    if v == 3:
        return {"rag_budget": {"project": 50,  "chat": 30,  "agent": 20},
                "rag_cross_tenant_candidates": False}
    if v == 4:
        return {"rag_budget": {"project": 100, "chat": 60,  "agent": 40},
                "rag_cross_tenant_candidates": False}
    # v == 5
    return {"rag_budget": {"project": 200, "chat": 120, "agent": 80},
            "rag_cross_tenant_candidates": True}


def _importance_hints(v: int) -> Dict[str, Any]:
    """Importance 1..5 → billing event class + pin weight + anchor weight.

    STUB: the billing_event_class string is consumed by the payment_events
    table writer. Until that table is queryable from this module the
    mapping is advisory only.
    """
    # STUB: billing_event_class — payment_events table writer wires this.
    # Ledger: forge/stubs.jsonl entry severity=low.
    if v == 1:
        return {"billing_event_class": "free",       "pin_chunk": False, "anchor_weight": 0.5}
    if v == 2:
        return {"billing_event_class": "free",       "pin_chunk": False, "anchor_weight": 0.75}
    if v == 3:
        return {"billing_event_class": "standard",   "pin_chunk": False, "anchor_weight": 1.0}
    if v == 4:
        return {"billing_event_class": "standard",   "pin_chunk": True,  "anchor_weight": 1.5}
    # v == 5
    return {"billing_event_class": "pro_priority",   "pin_chunk": True,  "anchor_weight": 2.0}


def _speed_hints(v: int) -> Dict[str, Any]:
    """Speed 1..5 → concurrency mode + parallelism + cascade-skip.

    Note: speed=5 also implies skip_cascade so the LLM router can take a
    fast path that bypasses BARF/CODIE entirely (see docs/UX/boost-dial.md
    §7.2 speed bullet).
    """
    if v == 1:
        return {"concurrency_mode": "sync",     "parallelism": 1, "skip_cascade": False}
    if v == 2:
        return {"concurrency_mode": "sync",     "parallelism": 1, "skip_cascade": False}
    if v == 3:
        return {"concurrency_mode": "async",    "parallelism": 2, "skip_cascade": False}
    if v == 4:
        return {"concurrency_mode": "async",    "parallelism": 4, "skip_cascade": False}
    # v == 5
    return {"concurrency_mode": "parallel",     "parallelism": 8, "skip_cascade": True}


# ---------------------------------------------------------------------------
# Chat-card encoding
# ---------------------------------------------------------------------------

def encode_for_chat_card(state: BoostState) -> Dict[str, Any]:
    """Return a card payload describing the current boost state.

    Shape (matches the rest of ATLAS's chat-card kind/payload convention):

        {
          "kind":      "boost_dial_state",
          "payload":   {"effort": 3, "context": 3, "importance": 3, "speed": 3},
          "ephemeral": True
        }

    Per the PhD-trap rule (docs/UX/boost-dial.md §5), the frontend MUST
    render this as glow brightness only — never as numbers. We return the
    raw ints so the renderer has full information for the gradient, but
    no copy text.
    """
    if not isinstance(state, BoostState):
        raise BoostError(
            f"encode_for_chat_card expected BoostState, got {type(state).__name__}"
        )
    return {
        "kind": "boost_dial_state",
        "payload": state.to_dict(),
        "ephemeral": True,
    }


# ---------------------------------------------------------------------------
# Convenience: resolve effective state for a turn
# ---------------------------------------------------------------------------

def resolve(
    tenant: Optional[str] = None,
    case_id: Optional[str] = None,
    params: Optional[Mapping[str, Any]] = None,
) -> BoostState:
    """One-shot resolver: pick the most specific default available, then
    layer query-param overrides on top.

    Order of precedence (lowest → highest):
        system default (3,3,3,3)
        tenant default (slugs/<tenant>.boost_defaults.json)
        case default   (entities/case_<id>.json boost_defaults)
        per-turn params (from_query_params)

    Returns a BoostState ready to hand to apply_to_request.
    """
    if case_id and tenant:
        base = get_case_default(tenant, case_id)
    elif tenant:
        base = get_tenant_default(tenant)
    else:
        base = get_default()

    if not params:
        return base

    if not isinstance(params, Mapping):
        raise BoostError(
            f"resolve expected mapping for params, got {type(params).__name__}"
        )

    # Apply only the dimensions the caller actually set; inherit the rest.
    merged = base.to_dict()
    for f in fields(BoostState):
        key = f"boost_{f.name}"
        if key in params:
            merged[f.name] = _coerce_int(params[key], f.name)
        elif f.name in params:
            merged[f.name] = _coerce_int(params[f.name], f.name)
    return BoostState.from_dict(merged)


__all__ = [
    "DIMENSIONS",
    "BoostError",
    "BoostState",
    "apply_to_request",
    "encode_for_chat_card",
    "from_query_params",
    "get_case_default",
    "get_default",
    "get_tenant_default",
    "resolve",
    "set_tenant_default",
]
