"""nixi_annotate — Annotation Lock-in (ATH-MaaS) storage layer.

Companion: bin/nixstring_annotate_seed, BACKEND/api/nixi_annotate/server.py.
DB:        stores/nixi_annotate.sqlite

Tables:
  annotations        one row per (doc, block) binding to a target signature
  page_signatures    one row per (url, selector, visual_hash) element sign
  allowed_domains    one row per allowlisted domain (builtin or DCC-approved)
  pdf_extracts       one row per AcroForm field or PDF line we extracted
"""
from __future__ import annotations