"""dom_inject — inject the ATLAS CL (control layer) into captured HTML pages.

Generalization of bin/atlas_manifest_html: tag-agnostic, idempotent, with
strip + inventory passes, pluggable runtime profiles, and a JSON sidecar
describing every annotated node.
"""
from .inject import SIDECAR_SUFFIX, SUFFIX, inject_file, inventory, strip_file
from .payloads import PROFILE_HELP, PROFILES
from .rewriter import MARKER, TAG_SETS
from .roles import ROLE_COLORS, color_for, infer_role

__all__ = [
    "inject_file", "strip_file", "inventory",
    "PROFILES", "PROFILE_HELP", "TAG_SETS", "MARKER",
    "ROLE_COLORS", "infer_role", "color_for",
    "SUFFIX", "SIDECAR_SUFFIX",
]
