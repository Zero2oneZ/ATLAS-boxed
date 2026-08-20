"""dag_predict.py — Predict the best client-side DAG (render path) for an insurance intake job.

Given intake fields + extracted data + requested line of business, returns a predicted
DAG of steps. The client renders this DAG before confirmation so the user sees ALL
possibilities front-run: which carriers will be quoted, what documents are needed,
estimated timeline, and approval gates.

Philosophy: every intake is a DAG. Nodes = steps. Edges = conditions (state, line,
zip, credit, etc.). We predict the path AND the full subgraph so the client can
render a decision tree / wizard before the user commits.
"""
from __future__ import annotations

import json
from typing import Any

from pathlib import Path

# ── canonical DAG templates ────────────────────────────────────────────

DAG_TEMPLATES = {
    "personal_lines_auto": {
        "label": "Personal Lines — Auto",
        "nodes": [
            {"id": "intake", "label": "Intake", "kind": "input", "required": ["client_name", "risk_zip", "vehicle"]},
            {"id": "mvr", "label": "MVR Pull", "kind": "external", "service": "ezlynx", "duration_sec": 8},
            {"id": "extract", "label": "Extract Fields", "kind": "compute", "duration_sec": 2},
            {"id": "clue", "label": "CLUE Report", "kind": "external", "service": "ezlynx", "duration_sec": 6},
            {"id": "rate", "label": "Multi-Carrier Rate", "kind": "external", "service": "ezlynx", "duration_sec": 45, "parallel": True},
            {"id": "compare", "label": "Compare Quotes", "kind": "compute", "duration_sec": 1},
            {"id": "draft", "label": "Draft Reply", "kind": "compute", "duration_sec": 3},
            {"id": "approve", "label": "Staff Approval", "kind": "human_gate", "duration_sec": None},
            {"id": "bind", "label": "Bind / Issue", "kind": "external", "service": "carrier", "duration_sec": 120},
            {"id": "epic", "label": "Epic Sync", "kind": "external", "service": "applied_epic", "duration_sec": 5},
        ],
        "edges": [
            {"from": "intake", "to": "mvr", "if": "vehicle AND driver_age"},
            {"from": "mvr", "to": "extract", "if": "mvr_status=='ok'"},
            {"from": "extract", "to": "clue", "if": "lob=='auto' OR lob=='pl'"},
            {"from": "clue", "to": "rate", "if": "clue_status=='ok'"},
            {"from": "rate", "to": "compare", "if": "quotes_count > 0"},
            {"from": "compare", "to": "draft", "if": True},
            {"from": "draft", "to": "approve", "if": True},
            {"from": "approve", "to": "bind", "if": "approved==True"},
            {"from": "approve", "to": "reject", "if": "approved==False"},
            {"from": "bind", "to": "epic", "if": "bind_status=='bound'"},
        ],
        "carrier_pool": ["asi_progressive", "bristol_west", "liberty_mutual", "nationwide", "safeco", "safety", "travelers"],
        "estimated_total_sec": 240,
    },
    "personal_lines_home": {
        "label": "Personal Lines — Homeowners",
        "nodes": [
            {"id": "intake", "label": "Intake", "kind": "input", "required": ["client_name", "risk_address", "risk_zip"]},
            {"id": "extract", "label": "Extract Fields", "kind": "compute", "duration_sec": 2},
            {"id": "iso", "label": "ISO Pull / Fire Dept", "kind": "external", "service": "ezlynx", "duration_sec": 8},
            {"id": "rate", "label": "Multi-Carrier Rate", "kind": "external", "service": "ezlynx", "duration_sec": 35, "parallel": True},
            {"id": "compare", "label": "Compare Quotes", "kind": "compute", "duration_sec": 1},
            {"id": "draft", "label": "Draft Reply", "kind": "compute", "duration_sec": 3},
            {"id": "approve", "label": "Staff Approval", "kind": "human_gate"},
            {"id": "bind", "label": "Bind / Issue", "kind": "external", "service": "carrier", "duration_sec": 90},
            {"id": "epic", "label": "Epic Sync", "kind": "external", "service": "applied_epic", "duration_sec": 5},
        ],
        "edges": [
            {"from": "intake", "to": "extract", "if": True},
            {"from": "extract", "to": "iso", "if": "lob=='home' OR lob=='pl'"},
            {"from": "iso", "to": "rate", "if": "iso_status=='ok'"},
            {"from": "rate", "to": "compare", "if": "quotes_count > 0"},
            {"from": "compare", "to": "draft", "if": True},
            {"from": "draft", "to": "approve", "if": True},
            {"from": "approve", "to": "bind", "if": "approved==True"},
            {"from": "bind", "to": "epic", "if": "bind_status=='bound'"},
        ],
        "carrier_pool": ["asi_progressive", "liberty_mutual", "main_street", "nationwide", "openly", "providence_mutual", "safeco", "safety", "stillwater"],
        "estimated_total_sec": 180,
    },
    "commercial_auto": {
        "label": "Commercial Auto",
        "nodes": [
            {"id": "intake", "label": "Intake", "kind": "input", "required": ["client_name", "risk_address", "vehicle", "coverage_limits"]},
            {"id": "extract", "label": "Extract Fields", "kind": "compute", "duration_sec": 3},
            {"id": "loss_runs", "label": "Request Loss Runs", "kind": "human_gate"},
            {"id": "rate", "label": "Commercial Rating", "kind": "external", "service": "ezlynx", "duration_sec": 90},
            {"id": "draft", "label": "Draft Proposal", "kind": "compute", "duration_sec": 5},
            {"id": "approve", "label": "Underwriter Review", "kind": "human_gate"},
            {"id": "bind", "label": "Bind / Issue", "kind": "external", "service": "carrier", "duration_sec": 180},
        ],
        "edges": [
            {"from": "intake", "to": "extract", "if": True},
            {"from": "extract", "to": "loss_runs", "if": "commercial==True"},
            {"from": "loss_runs", "to": "rate", "if": "loss_runs_received==True"},
            {"from": "rate", "to": "draft", "if": "quotes_count > 0"},
            {"from": "draft", "to": "approve", "if": True},
            {"from": "approve", "to": "bind", "if": "approved==True"},
        ],
        "carrier_pool": ["liberty_mutual", "nationwide", "travelers"],
        "estimated_total_sec": 600,
    },
    "umbrella": {
        "label": "Personal Umbrella",
        "nodes": [
            {"id": "intake", "label": "Intake", "kind": "input", "required": ["client_name", "risk_zip", "coverage_limits"]},
            {"id": "extract", "label": "Extract Fields", "kind": "compute", "duration_sec": 2},
            {"id": "underlying", "label": "Verify Underlying Policies", "kind": "human_gate"},
            {"id": "rate", "label": "Umbrella Rate", "kind": "external", "service": "ezlynx", "duration_sec": 20},
            {"id": "draft", "label": "Draft Reply", "kind": "compute", "duration_sec": 2},
            {"id": "approve", "label": "Staff Approval", "kind": "human_gate"},
            {"id": "bind", "label": "Bind", "kind": "external", "service": "carrier", "duration_sec": 60},
        ],
        "edges": [
            {"from": "intake", "to": "extract", "if": True},
            {"from": "extract", "to": "underlying", "if": True},
            {"from": "underlying", "to": "rate", "if": "underlying_verified==True"},
            {"from": "rate", "to": "draft", "if": True},
            {"from": "draft", "to": "approve", "if": True},
            {"from": "approve", "to": "bind", "if": "approved==True"},
        ],
        "carrier_pool": ["liberty_mutual", "nationwide", "travelers"],
        "estimated_total_sec": 120,
    },
}


def predict_dag(intake_fields: dict) -> dict:
    """Given intake fields, return the predicted DAG + carrier pool + missing fields."""
    lob = intake_fields.get("lob", "pl")
    risk_state = (intake_fields.get("risk_state") or "MA").upper()
    commercial = intake_fields.get("kind") == "commercial" or "commercial" in (intake_fields.get("lob") or "")

    # Pick template
    if commercial:
        template = DAG_TEMPLATES.get("commercial_auto", DAG_TEMPLATES["personal_lines_auto"])
    elif lob in ("auto", "casualty"):
        template = DAG_TEMPLATES["personal_lines_auto"]
    elif lob in ("home", "property"):
        template = DAG_TEMPLATES["personal_lines_home"]
    elif lob == "umbrella":
        template = DAG_TEMPLATES["umbrella"]
    else:
        template = DAG_TEMPLATES["personal_lines_auto"]  # default

    # Determine missing required fields
    required = set()
    for node in template["nodes"]:
        if node.get("kind") == "input":
            required.update(node.get("required", []))
    present = {k for k, v in intake_fields.items() if v not in (None, "", 0)}
    missing = sorted(required - present)

    # Filter carrier pool by state
    import intake_store
    carriers = intake_store.list_carriers(state=risk_state)
    allowed_ids = {c["carrier_id"] for c in carriers if c.get("appointed")}
    filtered_pool = [c for c in template["carrier_pool"] if c in allowed_ids]

    # Estimate completion
    total = template.get("estimated_total_sec", 180)
    if missing:
        total += len(missing) * 30  # penalty for missing data

    # Build predicted path (simplified: linear happy path)
    dag = {
        "template_id": template.get("label", "unknown"),
        "nodes": template["nodes"],
        "edges": template["edges"],
        "carrier_pool": filtered_pool,
        "carrier_count": len(filtered_pool),
        "missing_fields": missing,
        "missing_count": len(missing),
        "can_start": len(missing) == 0,
        "estimated_total_sec": total,
        "estimated_human_readable": _fmt_sec(total),
        "risk_state": risk_state,
        "recommended_next_action": "Start intake" if len(missing) == 0 else f"Collect: {', '.join(missing)}",
    }
    return dag


def _fmt_sec(s: int) -> str:
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60}s"
    return f"{s // 3600}h {(s % 3600) // 60}m"


def render_dag_client(dag: dict) -> dict:
    """Transform DAG into a client-friendly render spec (nodes as wizard steps)."""
    steps = []
    for node in dag.get("nodes", []):
        steps.append({
            "id": node["id"],
            "label": node["label"],
            "kind": node.get("kind", "compute"),
            "status": "pending",
            "icon": _kind_icon(node.get("kind", "compute")),
            "duration": node.get("duration_sec"),
            "duration_human": _fmt_sec(node["duration_sec"]) if node.get("duration_sec") else None,
            "parallel": node.get("parallel", False),
        })
    # Mark the first step as active
    if steps:
        steps[0]["status"] = "active"
    return {
        "wizard_steps": steps,
        "carrier_pool": dag.get("carrier_pool", []),
        "missing_fields": dag.get("missing_fields", []),
        "can_start": dag.get("can_start", False),
        "estimated_total": dag.get("estimated_human_readable", ""),
    }


def _kind_icon(kind: str) -> str:
    return {
        "input": "[EMOJI]",
        "external": "[NET]",
        "compute": "[EMOJI]️",
        "human_gate": "[USER]",
    }.get(kind, "[PKG]")


def predict_for_intake(job_id: str) -> dict:
    """Load an intake by job_id and return its predicted DAG."""
    import intake_store
    intake = intake_store.get_intake(job_id)
    if not intake:
        return {"ok": False, "error": "intake not found"}
    fields = {
        "lob": intake.get("lob"),
        "kind": intake.get("kind"),
        "client_name": intake.get("client_name"),
        "client_email": intake.get("client_email"),
        "risk_address": intake.get("risk_address"),
        "risk_city": intake.get("risk_city"),
        "risk_state": intake.get("risk_state"),
        "risk_zip": intake.get("risk_zip"),
        "vehicle": intake.get("vehicle"),
        "vin": intake.get("vin"),
        "driver_age": intake.get("driver_age"),
        "driver_record": intake.get("driver_record"),
        "coverage_limits": intake.get("coverage_limits"),
        "deductible": intake.get("deductible"),
    }
    # Merge extracted fields
    extracted = intake.get("extracted", {})
    if isinstance(extracted, dict):
        fields.update(extracted)
    dag = predict_dag(fields)
    return {"ok": True, "job_id": job_id, "dag": dag, "client_render": render_dag_client(dag)}
