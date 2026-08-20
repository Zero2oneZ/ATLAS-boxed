"""attach.py — Bind a note to a signature, persist + emit DCC claim.

The "A" in ATH-MaaS. Writes a row to `annotations` and shells out to
`bin/dcc claim annotation <scope> <body>` with the 5W body filled in.

Per the MEGA-PLAN §5W label vocabulary, the DCC kind is `annotation`
and the scope is `annotation/<block_id>`. The full 5W body is required:
who / what / why / where_loc / when_iso.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
sys.path.insert(0, str(ATLAS / "BACKEND/logic"))
from nixi_annotate import annotate_store as a  # noqa: E402

DCC = ATLAS / "bin" / "dcc"


def _now() -> str:
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _emit_claim(kind: str, scope: str, body: dict) -> bool:
    env = {**os.environ, "DCC_AGENT": "athmaas"}
    r = subprocess.run(
        [str(DCC), "claim", kind, scope, json.dumps(body)],
        capture_output=True, text=True, env=env, timeout=30,
    )
    return r.returncode == 0


def attach_note(doc_id: str,
                block_id: str,
                target_url: str,
                signature_id: int,
                who: str,
                what: str,
                why: str,
                where_loc: str | None = None,
                state: str = "IS__",
                confidence: float = 1.0) -> dict[str, Any]:
    """Bind a note to a signature. Persists + emits DCC annotation claim.

    Returns `{annotation_id, block_id, signature_id}`.
    """
    when_iso = _now()
    where_loc = where_loc or f"{doc_id}#{block_id}"

    annotation_id = a.upsert_annotation({
        "doc_id": doc_id,
        "block_id": block_id,
        "target_url": target_url,
        "target_signature_id": signature_id,
        "who": who,
        "what": what,
        "why": why,
        "where_loc": where_loc,
        "when_iso": when_iso,
        "kind": "annotation",
        "state": state,
        "confidence": confidence,
    })

    body = {
        "doc_id": doc_id,
        "block_id": block_id,
        "target_url": target_url,
        "signature_id": signature_id,
        "who": who,
        "what": what,
        "why": why,
        "where_loc": where_loc,
        "when_iso": when_iso,
        "state": state,
        "confidence": confidence,
    }
    _emit_claim("annotation", f"annotation/{block_id}", body)
    return {
        "annotation_id": annotation_id,
        "block_id": block_id,
        "signature_id": signature_id,
    }