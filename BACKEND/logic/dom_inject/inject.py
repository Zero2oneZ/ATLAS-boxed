"""inject — file-level orchestration for the DOM injection tool.

Public API:
    inject_file(src, dst=None, profile="manifest", tag_set="block", sidecar=True)
    strip_file(src, dst=None)
    inventory(src)  -> dict (no writes)
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from .payloads import script_for
from .rewriter import LEGACY_SIGNATURES, MARKER, TAG_SETS, CLRewriter

SUFFIX = "_dominject"
SIDECAR_SUFFIX = ".dominject.json"

_BODY_CLOSE = re.compile(r"</body\s*>", re.IGNORECASE)


def _read(src: Path) -> str:
    return src.read_text(encoding="utf-8", errors="replace")


def _resolve_tags(tag_set: str) -> set[str] | None:
    if tag_set in TAG_SETS:
        return TAG_SETS[tag_set]
    # Comma list, e.g. "div,form,a"
    tags = {t.strip().lower() for t in tag_set.split(",") if t.strip()}
    if not tags:
        raise ValueError(f"empty tag set: {tag_set!r}")
    return tags


def _run(raw: str, tags, strip_only: bool) -> CLRewriter:
    rw = CLRewriter(tags=tags, strip_only=strip_only)
    rw.feed(raw)
    rw.close()
    return rw


def _splice(html: str, script: str) -> str:
    """Insert the payload immediately before </body>, else append."""
    if not script:
        return html
    m = _BODY_CLOSE.search(html)
    if m:
        return html[: m.start()] + script + html[m.start():]
    return html + script


def _report(rw: CLRewriter, src: Path, profile: str, tag_set: str, out_html: str) -> dict:
    roles = Counter(n["role"] for n in rw.nodes)
    tags = Counter(n["tag"] for n in rw.nodes)
    return {
        "source": str(src),
        "source_sha256": hashlib.sha256(_read(src).encode("utf-8", "replace")).hexdigest(),
        "output_sha256": hashlib.sha256(out_html.encode("utf-8", "replace")).hexdigest(),
        "profile": profile,
        "tag_set": tag_set,
        "nodes_injected": rw.modified,
        "prior_layer_stripped": rw.stripped,
        "max_depth": rw.max_depth,
        "roles": dict(roles.most_common()),
        "tags": dict(tags.most_common()),
        "nodes": rw.nodes,
    }


def inject_file(src: Path, dst: Path | None = None, profile: str = "manifest",
                tag_set: str = "block", sidecar: bool = True) -> dict:
    """Inject the CL layer + profile runtime into src, writing dst.

    Re-running on an already-injected file strips the prior layer first, so the
    operation is idempotent rather than cumulative.
    """
    src = Path(src)
    if not src.is_file():
        raise FileNotFoundError(src)
    dst = Path(dst) if dst else src.with_name(src.stem + SUFFIX + ".html")

    rw = _run(_read(src), _resolve_tags(tag_set), strip_only=False)
    out = _splice(rw.html, script_for(profile))
    dst.write_text(out, encoding="utf-8", errors="replace")

    rep = _report(rw, src, profile, tag_set, out)
    rep["output"] = str(dst)
    if sidecar:
        side = dst.with_name(dst.stem + SIDECAR_SUFFIX)
        side.write_text(json.dumps(rep, indent=2), encoding="utf-8")
        rep["sidecar"] = str(side)
    return rep


def strip_file(src: Path, dst: Path | None = None) -> dict:
    """Remove every CL attribute and injected payload, restoring the page."""
    src = Path(src)
    if not src.is_file():
        raise FileNotFoundError(src)
    dst = Path(dst) if dst else src.with_name(src.stem + "_stripped.html")

    rw = _run(_read(src), None, strip_only=True)
    dst.write_text(rw.html, encoding="utf-8", errors="replace")
    return {
        "source": str(src),
        "output": str(dst),
        "removed": rw.stripped,
        "max_depth": rw.max_depth,
    }


def inventory(src: Path, tag_set: str = "block") -> dict:
    """Analyse a page's CL surface without writing anything."""
    src = Path(src)
    if not src.is_file():
        raise FileNotFoundError(src)
    raw = _read(src)
    rw = _run(raw, _resolve_tags(tag_set), strip_only=False)
    rep = _report(rw, src, "(inventory)", tag_set, raw)
    rep.pop("output_sha256", None)
    rep["already_injected"] = MARKER in raw or 'data-cl="manifest"' in raw
    rep["legacy_layer"] = any(sig in raw for sig in LEGACY_SIGNATURES)
    return rep
