"""artifacts/svg.py — embed/extract the `<metadata>` nx block in an SVG face.

The face is a real SVG: a picture, a ticket, a mini-app. The nx block carries
{ "nx": { "cid", "commit", "genesis", "issued" } } inside a `<metadata>` child.

Rules:
  - embed() must not disturb the picture: existing elements keep their bytes,
    order and whitespace. Only the nx `<metadata>` block is inserted or replaced.
  - A `<metadata>` block that contains an "nx" JSON object is THE artifact
    block; other `<metadata>` blocks are left alone.
  - JSON is XML-escaped on embed (&, <, >) and unescaped on extract so arbitrary
    payloads inside the nx values cannot break the SVG's XML.
"""
from __future__ import annotations

import json, re
from typing import Optional

_META_RE = re.compile(r"<metadata\b[^>]*>(.*?)</metadata>", re.DOTALL | re.IGNORECASE)
_SVG_OPEN_RE = re.compile(r"<svg\b[^>]*>", re.IGNORECASE)


def _escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _unescape(s: str) -> str:
    return s.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _render_block(nx: dict) -> str:
    return "<metadata>" + _escape(json.dumps({"nx": nx}, sort_keys=True,
                                             separators=(",", ":"))) + "</metadata>"


def _parse_block(inner: str) -> Optional[dict]:
    """Return the nx dict if this metadata inner-text carries one, else None."""
    try:
        data = json.loads(_unescape(inner).strip())
    except (ValueError, TypeError):
        return None
    if isinstance(data, dict) and isinstance(data.get("nx"), dict):
        return data["nx"]
    return None


def embed(svg: str, nx: dict) -> str:
    """Insert or replace the nx metadata block. Picture bytes are untouched."""
    block = _render_block(nx)
    for m in _META_RE.finditer(svg):
        if _parse_block(m.group(1)) is not None:
            return svg[:m.start()] + block + svg[m.end():]
    # no existing nx block — insert right after the opening <svg …> tag
    m = _SVG_OPEN_RE.search(svg)
    if not m:
        raise ValueError("no <svg> opening tag found")
    return svg[:m.end()] + block + svg[m.end():]


def extract(svg: str) -> Optional[dict]:
    """Return the nx dict from the SVG's metadata, or None if absent."""
    for m in _META_RE.finditer(svg):
        nx = _parse_block(m.group(1))
        if nx is not None:
            return nx
    return None


def strip_metadata(svg: str) -> str:
    """Remove ONLY the nx artifact block, leaving the picture and any other
    metadata blocks byte-identical. Useful for cid recomputation."""
    for m in _META_RE.finditer(svg):
        if _parse_block(m.group(1)) is not None:
            return svg[:m.start()] + svg[m.end():]
    return svg
