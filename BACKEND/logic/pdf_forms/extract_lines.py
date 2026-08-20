"""extract_lines.py — PDF form-field + line extraction via PyMuPDF.

Uses `fitz` (PyMuPDF 1.27.2.3, already in the venv). Two extraction modes:

  extract_form_fields(pdf_path)
    → [{field_name, field_value, page, bbox}]
    Uses `page.widgets()` for AcroForm fields.

  extract_lines(pdf_path)
    → [{page, line_no, text, bbox}]
    Uses `page.get_text("dict")["blocks"]` for line geometry.

Both emit DCC `kind=pdf_form_extracted` claims.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
DCC = ATLAS / "bin" / "dcc"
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


def _import_fitz():
    """Import PyMuPDF (fitz). Falls back to a clearer NixOS-aware message.

    NixOS note: the venv has PyMuPDF but linking against libstdc++.so.6
    fails because the nix store path isn't on LD_LIBRARY_PATH. Run via
        nix-shell -p python3Packages.pymupdf --run \
          "python3 BACKEND/api/nixi_annotate/server.py"
    or extract a libstdc++.so.6 into the venv's loader path.
    """
    try:
        import fitz  # PyMuPDF
        return fitz
    except ImportError as e:
        raise RuntimeError(
            "PyMuPDF not installed. Run: pip install pymupdf"
        ) from e
    except OSError as e:
        # libstdc++.so.6 missing — NixOS host
        raise RuntimeError(
            f"PyMuPDF link error ({e!r}). On NixOS, run the server under "
            "`nix-shell -p python3Packages.pymupdf` to get the bundled "
            "libstdc++.so.6 + glibc. See HUBS/nixstring/CLAUDE.md."
        ) from e


def extract_form_fields(pdf_path: str) -> list[dict[str, Any]]:
    """Extract AcroForm fields with bbox. Falls back gracefully if no form."""
    fitz = _import_fitz()
    doc = fitz.open(pdf_path)
    fields: list[dict[str, Any]] = []
    try:
        for page_idx in range(len(doc)):
            page = doc[page_idx]
            for widget in page.widgets() or []:
                fields.append({
                    "page": page_idx + 1,
                    "field_name": widget.field_name or "",
                    "field_value": widget.field_value or "",
                    "bbox": {
                        "x": widget.rect.x0,
                        "y": widget.rect.y0,
                        "w": widget.rect.width,
                        "h": widget.rect.height,
                    },
                    "type": str(widget.field_type_string) if hasattr(widget, "field_type_string") else "unknown",
                })
    finally:
        doc.close()
    return fields


def extract_lines(pdf_path: str) -> list[dict[str, Any]]:
    """Extract text lines with bbox."""
    fitz = _import_fitz()
    doc = fitz.open(pdf_path)
    lines: list[dict[str, Any]] = []
    try:
        for page_idx in range(len(doc)):
            page = doc[page_idx]
            d = page.get_text("dict")
            for block in d.get("blocks", []):
                for line in block.get("lines", []):
                    bbox = line.get("bbox", [0, 0, 0, 0])
                    text = "".join(span.get("text", "") for span in line.get("spans", []))
                    lines.append({
                        "page": page_idx + 1,
                        "text": text,
                        "bbox": {
                            "x": bbox[0], "y": bbox[1],
                            "w": bbox[2] - bbox[0],
                            "h": bbox[3] - bbox[1],
                        },
                    })
    finally:
        doc.close()
    return lines


def extract(pdf_path: str) -> dict[str, Any]:
    """Top-level: run both extractors, persist, emit DCC claim."""
    a.init_schema()
    fields = extract_form_fields(pdf_path)
    lines = extract_lines(pdf_path)
    pdf_pages = 0
    try:
        fitz = _import_fitz()
        doc = fitz.open(pdf_path)
        pdf_pages = len(doc)
        doc.close()
    except Exception:
        pass

    for f in fields:
        a.insert_pdf_extract({
            "pdf_path": pdf_path,
            "page": f.get("page"),
            "field_name": f.get("field_name"),
            "field_value": f.get("field_value"),
            "bbox": f.get("bbox"),
            "source": "pymupdf",
        })
    body = {
        "pdf_path": pdf_path,
        "field_count": len(fields),
        "line_count": len(lines),
        "page_count": pdf_pages,
        "who": "pdf_forms/extract_lines",
        "what": f"PDF form extracted ({len(fields)} fields, {len(lines)} lines)",
        "why": "MEGA-PLAN nixi_annotate §C.2",
        "where_loc": pdf_path,
        "when_iso": _now(),
    }
    _emit_claim("pdf_form_extracted", f"pdf/{pdf_path}", body)
    return {"fields": fields, "lines": lines, "page_count": pdf_pages}