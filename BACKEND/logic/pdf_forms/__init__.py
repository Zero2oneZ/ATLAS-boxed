"""pdf_forms — PDF form-line extraction + spawn-intake bridge.

Companion: BACKEND/api/nixi_annotate/server.py.
Submodules:
  extract_lines  — fitz.Page.widgets() + page.get_text(dict)
  spawn_intake   — POSTs to nixstring_intake :7831 (or stubs if absent)
"""