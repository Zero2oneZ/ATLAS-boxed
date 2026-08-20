"""extract.py — Document extraction wrapper for the Document Intake Hub.

Wraps proven extraction from BACKEND/logic/lennox/form_extract.py:
  - PDF  → PyMuPDF → pdftotext fallback
  - DOCX → python-docx → pandoc fallback
  - Image → OpenAI vision OR local qwen3-vl (OCR)

Adds NEW parsers (no external deps):
  - CSV  → stdlib csv module (streaming, no pandas)
  - Email → stdlib email.parser (headers, body, attachments)
  - TXT  → direct read

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import csv
import email
import email.message
import email.policy
import io
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, BinaryIO

ATLAS = Path("/data/Projects/ATLAS")
sys.path.insert(0, str(ATLAS / "BACKEND/logic/lennox"))

try:
    import form_extract as _fe
except Exception:
    _fe = None  # type: ignore


def _safe_text(val: Any) -> str:
    """Coerce bytes/str/None to clean UTF-8 text."""
    if val is None:
        return ""
    if isinstance(val, bytes):
        try:
            return val.decode("utf-8", errors="ignore")
        except Exception:
            return ""
    return str(val)


# ── PDF / DOCX / Image (wrap existing) ──────────────────────────────────

def extract_pdf(path: str) -> tuple[str, str]:
    """Extract text from PDF. Returns (text, note)."""
    if _fe is None:
        return "", "form_extract module unavailable"
    return _fe._extract_pdf_text(path)


def extract_docx(path: str) -> tuple[str, str]:
    """Extract text from DOCX. Returns (text, note)."""
    if _fe is None:
        return "", "form_extract module unavailable"
    return _fe._extract_docx_text(path)


def extract_image(path: str) -> tuple[str, str, str]:
    """OCR from image. Returns (text, engine, note)."""
    if _fe is None:
        return "", "", "form_extract module unavailable"
    return _fe._ocr_image_openai(path)


# ── CSV (stdlib only, streaming) ────────────────────────────────────────

def extract_csv(path: str, max_rows: int = 5000) -> tuple[str, str]:
    """Extract CSV as structured text + markdown table. Returns (text, note).

    Streaming parse — no pandas, no large memory footprint.
    """
    note = "stdlib csv"
    try:
        with open(path, "r", encoding="utf-8", errors="ignore", newline="") as fh:
            sample = fh.read(8192)
            fh.seek(0)
            # sniff delimiter
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            except Exception:
                dialect = csv.excel
            reader = csv.reader(fh, dialect=dialect)
            rows = []
            for i, row in enumerate(reader):
                if i >= max_rows:
                    note = f"stdlib csv (truncated at {max_rows} rows)"
                    break
                rows.append(row)
        if not rows:
            return "", "csv: no rows"
        # Render as markdown table for downstream text models
        md_lines = []
        md_lines.append(" | ".join(c.strip() for c in rows[0]))
        md_lines.append(" | ".join("---" for _ in rows[0]))
        for r in rows[1:]:
            md_lines.append(" | ".join(c.strip() for c in r))
        return "\n".join(md_lines), note
    except Exception as e:
        return "", f"csv err: {e}"


def csv_to_dicts(path: str, max_rows: int = 5000) -> list[dict[str, str]]:
    """Return CSV as list of dicts (useful for contact extraction)."""
    out: list[dict[str, str]] = []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore", newline="") as fh:
            sample = fh.read(8192)
            fh.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            except Exception:
                dialect = csv.excel
            reader = csv.DictReader(fh, dialect=dialect)
            for i, row in enumerate(reader):
                if i >= max_rows:
                    break
                out.append({k: (v or "").strip() for k, v in row.items() if k})
    except Exception:
        pass
    return out


# ── Email (stdlib only) ─────────────────────────────────────────────────

def extract_email(path: str | None = None, raw_bytes: bytes | None = None) -> dict[str, Any]:
    """Parse email (.eml file or raw bytes). Returns structured dict.

    Fields:
      from, to, cc, bcc, subject, date, body_text, body_html,
      attachments: [{filename, content_type, size, payload_b64}]
    """
    if path:
        with open(path, "rb") as fh:
            raw_bytes = fh.read()
    if not raw_bytes:
        return {"ok": False, "error": "no email data"}

    try:
        msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
    except Exception as e:
        return {"ok": False, "error": f"email parse failed: {e}"}

    def _addr_list(field: Any) -> list[str]:
        if not field:
            return []
        return [a.strip() for a in str(field).split(",") if a.strip()]

    body_text = ""
    body_html = ""
    attachments: list[dict[str, Any]] = []

    for part in msg.walk():
        ctype = part.get_content_type()
        disp = str(part.get("Content-Disposition") or "").lower()
        if part.is_attachment() or "attachment" in disp:
            filename = part.get_filename() or "unnamed"
            payload = part.get_payload(decode=True) or b""
            attachments.append({
                "filename": filename,
                "content_type": ctype,
                "size": len(payload),
                "payload_b64": _b64(payload),
            })
        elif ctype == "text/plain" and not body_text:
            body_text = _safe_text(part.get_payload(decode=True))
        elif ctype == "text/html" and not body_html:
            body_html = _safe_text(part.get_payload(decode=True))

    # Fallback: if no body_text but has html, strip tags
    if not body_text and body_html:
        body_text = _strip_tags(body_html)

    return {
        "ok": True,
        "from": _safe_text(msg.get("From")),
        "to": _addr_list(msg.get("To")),
        "cc": _addr_list(msg.get("Cc")),
        "bcc": _addr_list(msg.get("Bcc")),
        "subject": _safe_text(msg.get("Subject")),
        "date": _safe_text(msg.get("Date")),
        "message_id": _safe_text(msg.get("Message-ID")),
        "body_text": body_text,
        "body_html": body_html,
        "attachments": attachments,
    }


def _b64(data: bytes) -> str:
    import base64
    return base64.b64encode(data).decode("ascii")


def _strip_tags(html: str) -> str:
    """Naïve HTML tag stripper. Good enough for email fallback."""
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


# ── TXT / plain text ────────────────────────────────────────────────────

def extract_txt(path: str) -> tuple[str, str]:
    """Read plain text file. Returns (text, note)."""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            return fh.read(), "txt"
    except Exception as e:
        return "", f"txt err: {e}"


# ── Unified dispatcher ────────────────────────────────────────────────

def extract(path: str) -> dict[str, Any]:
    """Unified extraction: detect mime by extension, route to parser.

    Returns:
      {
        ok: bool,
        text: str,           # canonical extracted text (markdown-ish)
        doc_kind: str,       # pdf | docx | csv | email | image | txt | unknown
        note: str,          # which engine succeeded
        meta: dict,         # parser-specific extras (email headers, csv row count, etc.)
      }
    """
    p = Path(path)
    ext = (p.suffix or "").lower().lstrip(".")

    meta: dict[str, Any] = {}

    if ext in ("pdf",):
        text, note = extract_pdf(path)
        doc_kind = "pdf"
    elif ext in ("docx", "doc"):
        text, note = extract_docx(path)
        doc_kind = "docx"
    elif ext in ("csv", "tsv"):
        text, note = extract_csv(path)
        doc_kind = "csv"
        meta["rows"] = len(csv_to_dicts(path)) if text else 0
    elif ext in ("eml", "msg"):
        email_result = extract_email(path=path)
        if not email_result.get("ok"):
            return {"ok": False, "error": email_result.get("error", "email parse failed")}
        text = email_result.get("body_text", "")
        note = "email"
        doc_kind = "email"
        meta = {k: v for k, v in email_result.items() if k != "ok"}
    elif ext in ("txt", "md", "rst", "log"):
        text, note = extract_txt(path)
        doc_kind = "txt"
    elif ext in ("png", "jpg", "jpeg", "webp", "gif", "bmp", "tiff"):
        text, engine, note = extract_image(path)
        doc_kind = "image"
        meta["ocr_engine"] = engine
    else:
        # Unknown — try txt fallback
        text, note = extract_txt(path)
        doc_kind = "unknown"
        if not text:
            return {"ok": False, "error": f"unsupported extension: {ext}", "doc_kind": "unknown"}

    return {
        "ok": True,
        "text": text,
        "doc_kind": doc_kind,
        "note": note,
        "meta": meta,
    }
