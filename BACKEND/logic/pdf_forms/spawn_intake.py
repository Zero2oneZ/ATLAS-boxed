"""spawn_intake.py — Spawn a nixstring_intake row from a PDF form field.

When the user clicks a PDF form field line, this:
  1. Builds an intake payload from the extracted field values.
  2. POSTs to `http://127.0.0.1:7831/api/intakes` if nixstring_intake exists.
  3. Falls back to a stub: persists the values to `pdf_extracts` with
     `state='stubbed'` and emits a DCC `kind=state` claim with
     `what=pdf_form_spawn_stubbed_until_port_7831_live`.
  4. Returns `{intake_id, doc_url, stubbed: bool}` for the editor's
     side-by-side fill view.

Per the recon: nixstring_intake :7831 is NOT yet built (MEGA-PLAN §4
Checkpoint 2 deferred). Until then we always fall through to the stub.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
DCC = ATLAS / "bin" / "dcc"
INTAKE_URL = "http://127.0.0.1:7831/api/intakes"
sys.path.insert(0, str(ATLAS / "BACKEND/logic"))
from nixi_annotate import annotate_store as a  # noqa: E402


def _now() -> str:
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _emit_claim(kind: str, scope: str, body: dict) -> bool:
    env = {**os.environ, "DCC_AGENT": "pdf_forms"}
    r = subprocess.run(
        [str(DCC), "claim", kind, scope, json.dumps(body)],
        capture_output=True, text=True, env=env, timeout=30,
    )
    return r.returncode == 0


def _post_intake(payload: dict) -> tuple[int | None, dict | None]:
    """Try POST to nixstring_intake :7831. Returns (status, body_json)."""
    req = urllib.request.Request(
        INTAKE_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"{}")
    except (urllib.error.URLError, ConnectionRefusedError, TimeoutError, OSError):
        return None, None


def spawn_intake(pdf_path: str,
                 field_id: int | None = None,
                 doc_id: str | None = None) -> dict[str, Any]:
    """Spawn an intake from a PDF (and optional specific field).

    Returns `{intake_id, doc_url, stubbed: bool}`.
    """
    fields = a.list_pdf_extracts(pdf_path=pdf_path)
    if field_id is not None:
        fields = [f for f in fields if f["id"] == field_id] or fields

    payload = {
        "source": "pdf_form",
        "pdf_path": pdf_path,
        "doc_id": doc_id or f"doc-pdf-{Path(pdf_path).stem}",
        "extracted_fields": [
            {"name": f["field_name"], "value": f["field_value"], "page": f["page"]}
            for f in fields if f["field_name"]
        ],
        "kind": "quote_request",
        "who": "pdf_forms/spawn_intake",
        "what": f"intake spawned from PDF ({len(fields)} fields)",
        "why": "MEGA-PLAN nixi_annotate §C.3",
        "where_loc": pdf_path,
        "when_iso": _now(),
    }

    status, body = _post_intake(payload)
    stubbed = status is None
    intake_id = None
    doc_url = ""

    if stubbed:
        # Persist a stub row with the extracted fields so the side-by-side
        # view can render them. Mark state='stubbed' to flag that the
        # nixstring_intake service hasn't consumed it yet.
        a.insert_pdf_extract({
            "pdf_path": pdf_path,
            "page": None,
            "field_name": "__stubbed_intake__",
            "field_value": json.dumps(payload["extracted_fields"]),
            "bbox": {},
            "source": "stubbed",
        })
        doc_url = f"/pdf_view?path={pdf_path}&stubbed=1"
        _emit_claim("state", "pdf_form_spawn_stubbed_until_port_7831_live", {
            "pdf_path": pdf_path,
            "field_count": len(payload["extracted_fields"]),
            "who": "pdf_forms/spawn_intake",
            "what": "pdf_form_spawn_stubbed_until_port_7831_live",
            "why": "MEGA-PLAN nixi_annotate §C.3 — nixstring_intake not yet built",
            "where_loc": pdf_path,
            "when_iso": _now(),
        })
    else:
        intake_id = body.get("job_id") if body else None
        doc_url = body.get("doc_url", f"/intakes/{intake_id}") if body else ""
        _emit_claim("intake", f"intake/pdf/{Path(pdf_path).stem}", payload)

    return {
        "intake_id": intake_id,
        "doc_url": doc_url,
        "stubbed": stubbed,
        "field_count": len(payload["extracted_fields"]),
    }