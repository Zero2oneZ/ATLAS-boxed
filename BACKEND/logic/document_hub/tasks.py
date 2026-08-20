"""tasks.py — Task auto-generation from document context + inference.

Rule-based (always runs):
  doc_class='invoice'  → review + bill
  doc_class='contract' → review + verify + schedule
  urgency > 0.7       → escalate
  total_amount > threshold → notify admin

Inference-based (optional):
  Use intent_rotor.py to suggest adjacent tasks
  Read dh_features for 'adjacent_task' predictions

Every task links back to its source document and optionally to a contact.
Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import sys
from typing import Any

ATLAS = "/data/Projects/ATLAS"
sys.path.insert(0, f"{ATLAS}/BACKEND/logic/atlas")

try:
    import intent_rotor as _ir
except Exception:
    _ir = None  # type: ignore

# Import classify for urgency score
sys.path.insert(0, f"{ATLAS}/BACKEND/logic/document_hub")
try:
    import classify as _cl
except Exception:
    _cl = None  # type: ignore


# ── Rule-based task generators ────────────────────────────────────────────

_TASK_RULES: dict[str, list[dict[str, Any]]] = {
    "invoice": [
        {"task_kind": "review", "title": "Review invoice for accuracy",
         "priority": "normal", "assigned_bot": "ManagerBot"},
        {"task_kind": "bill", "title": "Process invoice payment",
         "priority": "normal", "assigned_bot": "ConnectBot"},
    ],
    "contract": [
        {"task_kind": "review", "title": "Review contract terms",
         "priority": "high", "assigned_bot": "ManagerBot"},
        {"task_kind": "verify", "title": "Verify counterparty credentials",
         "priority": "normal", "assigned_bot": "IntelBot"},
        {"task_kind": "schedule", "title": "Schedule contract execution date",
         "priority": "normal", "assigned_bot": "SchedulerBot"},
    ],
    "contact_sheet": [
        {"task_kind": "verify", "title": "Verify extracted contacts",
         "priority": "low", "assigned_bot": "CRMBot"},
        {"task_kind": "notify", "title": "Send welcome emails to new contacts",
         "priority": "low", "assigned_bot": "CommunityBot"},
    ],
    "form": [
        {"task_kind": "review", "title": "Review submitted form for completeness",
         "priority": "normal", "assigned_bot": "ManagerBot"},
        {"task_kind": "verify", "title": "Verify required fields are filled",
         "priority": "normal", "assigned_bot": "ManagerBot"},
    ],
    "letter": [
        {"task_kind": "review", "title": "Read and categorize incoming letter",
         "priority": "normal", "assigned_bot": "ManagerBot"},
    ],
    "receipt": [
        {"task_kind": "review", "title": "Match receipt to transaction",
         "priority": "low", "assigned_bot": "ManagerBot"},
        {"task_kind": "notify", "title": "Archive receipt for tax records",
         "priority": "low", "assigned_bot": "VaultBot"},
    ],
    "medical_record": [
        {"task_kind": "review", "title": "Review medical record for completeness",
         "priority": "high", "assigned_bot": "ManagerBot"},
        {"task_kind": "verify", "title": "Verify patient insurance coverage",
         "priority": "high", "assigned_bot": "IntelBot"},
    ],
    "insurance_policy": [
        {"task_kind": "review", "title": "Review policy declarations",
         "priority": "high", "assigned_bot": "ManagerBot"},
        {"task_kind": "verify", "title": "Verify coverage limits match requirements",
         "priority": "normal", "assigned_bot": "IntelBot"},
        {"task_kind": "schedule", "title": "Schedule renewal reminder",
         "priority": "normal", "assigned_bot": "SchedulerBot"},
    ],
    "unknown": [
        {"task_kind": "review", "title": "Manually classify incoming document",
         "priority": "normal", "assigned_bot": "ManagerBot"},
    ],
}

# Feature-triggered additional tasks
_FEATURE_TRIGGERS: list[dict[str, Any]] = [
    {
        "feature_key": "total_amount",
        "condition": ">",
        "threshold": 10000,
        "task": {"task_kind": "escalate", "title": "High-value document requires manager approval",
                 "priority": "high", "assigned_human": "admin"},
    },
    {
        "feature_key": "urgency",
        "condition": ">",
        "threshold": 0.7,
        "task": {"task_kind": "escalate", "title": "Urgent document flagged for immediate attention",
                 "priority": "urgent", "assigned_human": "admin"},
    },
    {
        "feature_key": "renewal_flag",
        "condition": "==",
        "threshold": 1,
        "task": {"task_kind": "schedule", "title": "Schedule renewal outreach before expiration",
                 "priority": "normal", "assigned_bot": "SchedulerBot"},
    },
]


# ── Task generation ────────────────────────────────────────────────────

def generate_tasks(doc_id: str, doc_class: str, text: str,
                   features: list[dict[str, Any]],
                   contact_id: int | None = None,
                   tenant: str = "main") -> list[dict[str, Any]]:
    """Generate tasks for a document. Returns list of task dicts ready for store.insert_task()."""
    tasks: list[dict[str, Any]] = []
    context = {
        "doc_id": doc_id,
        "doc_class": doc_class,
        "feature_count": len(features),
        "feature_keys": [f.get("key") for f in features],
    }

    # 1. Rule-based tasks from doc_class
    rules = _TASK_RULES.get(doc_class, _TASK_RULES["unknown"])
    for rule in rules:
        tasks.append({
            "tenant": tenant,
            "doc_id": doc_id,
            "contact_id": contact_id,
            "task_kind": rule["task_kind"],
            "title": rule["title"],
            "description": f"Auto-generated from {doc_class} document {doc_id}",
            "priority": rule.get("priority", "normal"),
            "assigned_bot": rule.get("assigned_bot"),
            "assigned_human": rule.get("assigned_human"),
            "status": "open",
            "context_json": context,
            "adjacent_tasks": [],
        })

    # 2. Feature-triggered tasks
    feature_values: dict[str, Any] = {}
    for f in features:
        key = f.get("key")
        if key:
            feature_values[key] = _coerce_value(f.get("value"))

    for trigger in _FEATURE_TRIGGERS:
        key = trigger["feature_key"]
        if key not in feature_values:
            continue
        val = feature_values[key]
        thresh = trigger["threshold"]
        cond = trigger["condition"]
        matched = False
        if cond == ">" and isinstance(val, (int, float)) and val > thresh:
            matched = True
        elif cond == ">=" and isinstance(val, (int, float)) and val >= thresh:
            matched = True
        elif cond == "==" and val == thresh:
            matched = True
        elif cond == "contains" and isinstance(val, str) and thresh in val.lower():
            matched = True
        if matched:
            t = trigger["task"]
            tasks.append({
                "tenant": tenant,
                "doc_id": doc_id,
                "contact_id": contact_id,
                "task_kind": t["task_kind"],
                "title": t["title"],
                "description": f"Triggered by feature '{key}' = {val}",
                "priority": t.get("priority", "normal"),
                "assigned_bot": t.get("assigned_bot"),
                "assigned_human": t.get("assigned_human"),
                "status": "open",
                "context_json": {**context, "trigger": {"key": key, "value": val, "threshold": thresh}},
                "adjacent_tasks": [],
            })

    # 3. Urgency escalation (always check)
    urgency = 0.0
    if _cl is not None:
        try:
            urgency = _cl.urgency_score(text)
        except Exception:
            pass
    if urgency >= 0.7:
        tasks.append({
            "tenant": tenant,
            "doc_id": doc_id,
            "contact_id": contact_id,
            "task_kind": "escalate",
            "title": "Urgent document flagged by urgency analysis",
            "description": f"Urgency score {urgency:.2f} exceeds threshold 0.7",
            "priority": "urgent",
            "assigned_human": "admin",
            "status": "open",
            "context_json": {**context, "urgency": urgency},
            "adjacent_tasks": [],
        })

    # 4. Inference-based adjacent tasks (optional, uses intent_rotor)
    adjacent = _infer_adjacent_tasks(doc_class, text, features)
    if adjacent and tasks:
        # Attach adjacent suggestions to the first task
        tasks[0]["adjacent_tasks"] = adjacent

    return tasks


def _coerce_value(val: Any) -> Any:
    """Try to coerce a string value to int/float for comparison."""
    if isinstance(val, (int, float)):
        return val
    if not isinstance(val, str):
        return val
    # Remove currency symbols and commas
    cleaned = val.replace("$", "").replace(",", "").strip()
    try:
        if "." in cleaned:
            return float(cleaned)
        return int(cleaned)
    except ValueError:
        return val


def _infer_adjacent_tasks(doc_class: str, text: str,
                          features: list[dict[str, Any]]) -> list[str]:
    """Use intent_rotor or heuristics to suggest what tasks typically follow this one.

    Returns list of task_kind strings (e.g., ['verify', 'bill', 'schedule']).
    """
    # Heuristic adjacent task map
    adjacents: dict[str, list[str]] = {
        "invoice": ["verify", "bill", "notify"],
        "contract": ["verify", "schedule", "notify"],
        "contact_sheet": ["verify", "notify", "schedule"],
        "form": ["verify", "review", "notify"],
        "medical_record": ["verify", "schedule", "escalate"],
        "insurance_policy": ["verify", "schedule", "notify"],
        "letter": ["review", "escalate"],
        "receipt": ["review", "notify"],
        "unknown": ["review", "verify"],
    }
    base = adjacents.get(doc_class, [])

    # Try intent_rotor for smarter suggestions
    if _ir is not None:
        try:
            rotor = _ir.IntentRotor()
            result = rotor.suggest_next(text, domain="document_workflow")
            suggested = result.get("next_actions", [])
            # Filter to known task kinds
            valid = {"review", "verify", "notify", "bill", "schedule", "escalate",
                     "capture_lead", "human_handoff"}
            extra = [s for s in suggested if s in valid and s not in base]
            return base + extra
        except Exception:
            pass

    return base
