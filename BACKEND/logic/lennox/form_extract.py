"""form_extract.py — PDF, DOCX, and image OCR extraction for insurance intake forms.

Ports the proven extraction pipeline from legacy server.py Phase 8/13h:
  - PyMuPDF (fitz) → pdftotext fallback for PDFs
  - python-docx → pandoc fallback for DOCX
  - OpenAI vision (gpt-4o-mini) for scanned-image OCR when key available
  - Local qwen3-vl via Ollama for image OCR when OpenAI key absent
  - 4-word cheap digest when all else fails
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path


def _extract_pdf_text(path: str) -> tuple[str, str]:
    """Try pymupdf first, fall back to pdftotext. Return (text, note)."""
    note = ""
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(path)
        chunks = []
        for pg in doc:
            chunks.append(pg.get_text() or "")
        doc.close()
        return ("\n".join(chunks), "pymupdf")
    except ImportError:
        note = "pymupdf not installed; try: pip install pymupdf"
    except Exception as e:
        note = f"pymupdf err: {e}"
    # fallback: pdftotext subprocess (poppler)
    try:
        r = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True, timeout=30)
        if r.returncode == 0 and r.stdout:
            return (r.stdout, "pdftotext")
        note = note or f"pdftotext exit={r.returncode}"
    except FileNotFoundError:
        note = note or "neither pymupdf nor pdftotext available"
    except Exception as e:
        note = note or f"pdftotext err: {e}"
    return ("", note)


def _extract_docx_text(path: str) -> tuple[str, str]:
    """Try python-docx first, fall back to pandoc. Return (text, note)."""
    note = ""
    try:
        import docx
        d = docx.Document(path)
        return ("\n".join(p.text for p in d.paragraphs), "python-docx")
    except ImportError:
        note = "python-docx not installed"
    except Exception as e:
        note = f"python-docx err: {e}"
    try:
        r = subprocess.run(["pandoc", path, "-t", "plain"], capture_output=True, text=True, timeout=30)
        if r.returncode == 0 and r.stdout:
            return (r.stdout, "pandoc")
        note = note or f"pandoc exit={r.returncode}"
    except FileNotFoundError:
        note = note or "neither python-docx nor pandoc available"
    except Exception as e:
        note = note or f"pandoc err: {e}"
    return ("", note)


def _four_word_summary(text: str) -> str:
    """Cheap 4-word digest = first 4 word-shaped tokens."""
    toks = re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", text or "")
    return " ".join(toks[:4]) if toks else "(no extractable text)"


def _secret_get(key_name: str) -> str | None:
    """Read from ATLAS secret store. Fallback to env var."""
    try:
        # Try the ATLAS secret store first
        atlas = Path("/data/Projects/ATLAS")
        env_file = atlas / ".env"
        if env_file.exists():
            with open(env_file) as f:
                for line in f:
                    if line.strip().startswith(f"{key_name}="):
                        return line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return os.environ.get(key_name)


def _ocr_image_openai(path: str) -> tuple[str, str, str]:
    """Scanned-image OCR via OpenAI vision (gpt-4o-mini). Falls back gracefully."""
    key = _secret_get("OPENAI_API_KEY")
    if not key:
        return ("", "", "vision-LLM deferred: no OPENAI_API_KEY")
    try:
        with open(path, "rb") as g:
            b64 = base64.b64encode(g.read()).decode("ascii")
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext or 'png'}"
        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=json.dumps({
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": "Transcribe the text in this image verbatim. Return only the text content, no commentary."},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ]}],
                "max_tokens": 1500,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.loads(r.read().decode("utf-8"))
        txt = ((d.get("choices") or [{}])[0].get("message") or {}).get("content", "") or ""
        return (txt.strip(), "openai-vision-gpt-4o-mini", "" if txt.strip() else "empty response")
    except Exception as e:
        return ("", "", f"openai vision err: {type(e).__name__}: {e}")


def _ocr_image_ollama(path: str) -> tuple[str, str, str]:
    """Local vision OCR via Ollama qwen3-vl. No API key needed."""
    try:
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext or 'png'}"
        with open(path, "rb") as g:
            b64 = base64.b64encode(g.read()).decode("ascii")
        req = urllib.request.Request(
            "http://localhost:11434/api/generate",
            data=json.dumps({
                "model": "qwen3-vl:2b",
                "prompt": "Transcribe ALL text visible in this image. Return only the text, no commentary.",
                "images": [b64],
                "stream": False,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.loads(r.read().decode("utf-8"))
        txt = d.get("response", "")
        return (txt.strip(), "ollama-qwen3-vl", "" if txt.strip() else "empty response")
    except Exception as e:
        return ("", "", f"ollama vision err: {type(e).__name__}: {e}")


def extract_document(path: str) -> dict:
    """Dispatch to the right extractor by file extension."""
    p = Path(path)
    ext = p.suffix.lower()

    if ext == ".pdf":
        text, note = _extract_pdf_text(str(p))
        return {
            "ok": bool(text.strip()),
            "text": text,
            "method": note or "pdf",
            "summary": _four_word_summary(text),
        }

    if ext in (".docx", ".doc"):
        text, note = _extract_docx_text(str(p))
        return {
            "ok": bool(text.strip()),
            "text": text,
            "method": note or "docx",
            "summary": _four_word_summary(text),
        }

    if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"):
        # Try OpenAI first (if key available), then Ollama local
        text, via, err = _ocr_image_openai(str(p))
        if text.strip():
            return {
                "ok": True,
                "text": text,
                "method": via,
                "summary": _four_word_summary(text),
            }
        # Fallback to Ollama
        text2, via2, err2 = _ocr_image_ollama(str(p))
        if text2.strip():
            return {
                "ok": True,
                "text": text2,
                "method": via2,
                "summary": _four_word_summary(text2),
            }
        return {
            "ok": False,
            "text": "",
            "method": f"{via}/{via2}",
            "error": f"OpenAI: {err}; Ollama: {err2}",
            "summary": "(OCR failed)",
        }

    # Plain text files
    if ext in (".txt", ".md", ".csv", ".json"):
        try:
            text = p.read_text(encoding="utf-8")
            return {
                "ok": True,
                "text": text,
                "method": "plaintext",
                "summary": _four_word_summary(text),
            }
        except Exception as e:
            return {
                "ok": False,
                "text": "",
                "method": "plaintext",
                "error": str(e),
                "summary": "(read failed)",
            }

    return {
        "ok": False,
        "text": "",
        "method": "unsupported",
        "error": f"Unsupported file type: {ext}",
        "summary": "(unsupported)",
    }


def extract_insurance_fields(text: str) -> dict:
    """Heuristic extraction of common insurance form fields from raw text."""
    fields = {}
    t = text or ""

    # Name
    m = re.search(r"(?:Name|Applicant|Insured)\s*[:\-]?\s*([A-Z][a-z]+\s+[A-Z][a-z]+)", t, re.I)
    if m:
        fields["client_name"] = m.group(1)

    # Email
    m = re.search(r"([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})", t)
    if m:
        fields["client_email"] = m.group(1)

    # Phone
    m = re.search(r"(?:Phone|Tel|Mobile)\s*[:\-]?\s*[(\d]?\d{3}[).\-]?\s*\d{3}[.\-]?\s*\d{4}", t, re.I)
    if m:
        fields["client_phone"] = m.group(0).split(":")[-1].strip() if ":" in m.group(0) else m.group(0)

    # Address
    m = re.search(r"(?:Address|Street)\s*[:\-]?\s*(\d+\s+[^,\n]{3,50})", t, re.I)
    if m:
        fields["risk_address"] = m.group(1).strip()

    # City/State/ZIP
    m = re.search(r"([^,\n]{2,30}),?\s*(MA|NH|RI|CT|VT|ME)\s*(\d{5}(-\d{4})?)", t, re.I)
    if m:
        fields["risk_city"] = m.group(1).strip()
        fields["risk_state"] = m.group(2).upper()
        fields["risk_zip"] = m.group(3)

    # Vehicle
    m = re.search(r"(?:Vehicle|Auto|Car)\s*[:\-]?\s*(\d{4}\s+[A-Za-z]+\s+[^\n,]{2,30})", t, re.I)
    if m:
        fields["vehicle"] = m.group(1).strip()

    # VIN
    m = re.search(r"\b([A-HJ-NPR-Z0-9]{17})\b", t)
    if m:
        fields["vin"] = m.group(1)

    # Driver age
    m = re.search(r"(?:Age|Driver Age|DOB)\s*[:\-]?\s*(\d{1,2})\s*(?:years? old)?", t, re.I)
    if m:
        fields["driver_age"] = int(m.group(1))

    # Line of business
    lob_patterns = [
        (r"\bauto\s+insurance\b", "auto"),
        (r"\bhome(owners?)?\s+insurance\b", "home"),
        (r"\bpersonal\s+lines\b", "pl"),
        (r"\bcommercial\s+(auto|general liability)\b", "commercial"),
        (r"\bund?erella\b", "umbrella"),
        (r"\b(workers'?\s*comp|work\s*comp)\b", "workers_comp"),
    ]
    for pat, lob in lob_patterns:
        if re.search(pat, t, re.I):
            fields["lob"] = lob
            break

    # Coverage limits
    m = re.search(r"(?:Coverage|Limit)\s*[:\-]?\s*([$\d,/.\s]+(?:/[$\d,/.\s]+)*)", t, re.I)
    if m:
        fields["coverage_limits"] = m.group(1).strip()

    # Deductible
    m = re.search(r"(?:Deductible)\s*[:\-]?\s*\$?([\d,]+)", t, re.I)
    if m:
        fields["deductible"] = int(m.group(1).replace(",", ""))

    fields["_confidence"] = min(1.0, len(fields) / 10)  # rough heuristic
    return fields
