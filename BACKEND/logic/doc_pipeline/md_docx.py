#!/usr/bin/env python3
"""md_docx — markdown → .docx converter (python-docx).

The fuller sibling of the research export's inline loop: real tables, nested
bullets, numbered lists, bold/italic/inline-code runs, fenced code blocks,
blockquotes, horizontal rules. Used by the doc_render_docx MCP tool and any
surface that needs a document, not a fallback.

CLI:
  .venv/bin/python3 md_docx.py --in notes.md --out out.docx [--title "T"]
  cat notes.md | .venv/bin/python3 md_docx.py --out out.docx

Module:
  from md_docx import convert
  convert(md_text, "/path/out.docx", title="Optional Title")
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path("/data/Projects/ATLAS")
_VENV_PY = ROOT / ".venv" / "bin" / "python3"
if _VENV_PY.exists() and sys.executable != str(_VENV_PY):
    try:
        import docx  # noqa: F401
    except ImportError:
        os.execv(str(_VENV_PY), [str(_VENV_PY), __file__, *sys.argv[1:]])

try:
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
except ImportError:
    sys.stderr.write("md_docx: python-docx not installed in venv\n")
    sys.exit(2)

_INLINE_RE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)")


def _add_runs(par, text):
    """Bold / italic / inline-code runs for one paragraph."""
    for part in _INLINE_RE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            r = par.add_run(part[2:-2]); r.bold = True
        elif part.startswith("`") and part.endswith("`"):
            r = par.add_run(part[1:-1]); r.font.name = "Consolas"
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            r = par.add_run(part[1:-1]); r.italic = True
        else:
            par.add_run(part)


def _is_table_sep(line):
    return bool(re.match(r"^\s*\|?[\s:|-]+\|?[\s:| -]*$", line)) and "-" in line


def _split_row(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def convert(md_text: str, out_path: str, title: str | None = None) -> str:
    doc = Document()
    if title:
        doc.add_heading(title, 0)

    lines = (md_text or "").split("\n")
    i = 0
    in_code = False
    code_buf: list[str] = []

    while i < len(lines):
        line = lines[i]

        # fenced code
        if line.strip().startswith("```"):
            if in_code:
                p = doc.add_paragraph()
                r = p.add_run("\n".join(code_buf))
                r.font.name = "Consolas"; r.font.size = Pt(9)
                code_buf = []
                in_code = False
            else:
                in_code = True
            i += 1
            continue
        if in_code:
            code_buf.append(line)
            i += 1
            continue

        # table block: header row, separator, body rows
        if "|" in line and i + 1 < len(lines) and _is_table_sep(lines[i + 1]):
            headers = _split_row(line)
            rows = []
            j = i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                rows.append(_split_row(lines[j]))
                j += 1
            t = doc.add_table(rows=1 + len(rows), cols=len(headers))
            t.style = "Table Grid"
            for ci, h in enumerate(headers):
                cell = t.rows[0].cells[ci]
                cell.text = ""
                r = cell.paragraphs[0].add_run(h); r.bold = True
            for ri, row in enumerate(rows):
                for ci in range(len(headers)):
                    t.rows[ri + 1].cells[ci].text = row[ci] if ci < len(row) else ""
            doc.add_paragraph()
            i = j
            continue

        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", stripped):
            p = doc.add_paragraph("─" * 30)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            i += 1
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if m:
            doc.add_heading(m.group(2), level=min(len(m.group(1)), 4))
            i += 1
            continue
        m = re.match(r"^(\s*)[-•]\s+(.*)$", line)
        if m:
            depth = len(m.group(1)) // 2
            style = "List Bullet" if depth == 0 else f"List Bullet {min(depth + 1, 3)}"
            try:
                p = doc.add_paragraph(style=style)
            except KeyError:
                p = doc.add_paragraph(style="List Bullet")
            _add_runs(p, m.group(2))
            i += 1
            continue
        m = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if m:
            p = doc.add_paragraph(style="List Number")
            _add_runs(p, m.group(1))
            i += 1
            continue
        if stripped.startswith("> "):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Pt(18)
            r = p.add_run(stripped[2:]); r.italic = True
            i += 1
            continue

        p = doc.add_paragraph()
        _add_runs(p, stripped)
        i += 1

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    doc.save(out_path)
    return out_path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="infile")
    ap.add_argument("--out", required=True)
    ap.add_argument("--title")
    a = ap.parse_args()
    md = open(a.infile).read() if a.infile else sys.stdin.read()
    print(convert(md, a.out, title=a.title))
