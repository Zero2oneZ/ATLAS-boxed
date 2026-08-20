"""
lock_regions.py — verbatim/lock/transform mode enforcement.

Used by composition_runtime.py to enforce regulated-industry rules
(insurance disclosures, MA license #, carrier disclaimers, etc.).

Per docs/architecture/transformer-sites.md §"Lock regions":
  - transform : LLM may rewrite under prompt constraints
  - verbatim  : LLM may SEE in prompt but MUST NOT rewrite
  - lock      : LLM may NOT see, MUST NOT rewrite

apply_overlay_patch is the security gate. If the overlay LLM returns
a patch touching a verbatim/lock region (or an unknown region), the
patch is REJECTED for that region and the baseline is retained.
Violations are logged, never raised.

stdlib-only by design — importable from composition_runtime without
pulling in heavyweight deps.
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone
from typing import Any

# ---------------------------------------------------------------------------
# Mode vocabulary
# ---------------------------------------------------------------------------

LOCK_MODES = {"transform", "verbatim", "lock"}


class LockViolationError(Exception):
    """Raised only by validate_regions when the spec itself is malformed.

    NOTE: apply_overlay_patch NEVER raises this — patch violations are
    returned in the `violations` list so the caller can keep serving the
    baseline and log the incident to the chain ledger.
    """

    pass


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> bytes:
    """Stable JSON serialization for hashing.

    Sort keys + no whitespace so two semantically-equal dicts hash the same.
    """
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")


def _sha256(obj: Any) -> str:
    """SHA-256 hex of canonical-JSON of obj."""
    return hashlib.sha256(_canonical_json(obj)).hexdigest()


def _iso_now() -> str:
    """UTC ISO-8601 timestamp with trailing Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def validate_regions(regions: list[dict]) -> list[dict]:
    """Normalize and validate the `regions` array from a Case spec.

    Required field per region: `name` (str), `mode` (one of LOCK_MODES).
    Content rules:
      - mode='transform'  : MUST carry a `baseline` (LLM rewrites from it)
      - mode='verbatim'   : MUST carry `content` (LLM sees, must not change)
      - mode='lock'       : MUST carry `content` (LLM never sees)

    Returns a normalized list of dicts (one per region) with deterministic
    key order. Raises ValueError on any structural problem.

    Region names must be unique within a spec.
    """
    if not isinstance(regions, list):
        raise ValueError(f"regions must be a list, got {type(regions).__name__}")

    normalized: list[dict] = []
    seen_names: set[str] = set()

    for idx, raw in enumerate(regions):
        if not isinstance(raw, dict):
            raise ValueError(
                f"regions[{idx}] must be a dict, got {type(raw).__name__}"
            )

        name = raw.get("name")
        if not name or not isinstance(name, str):
            raise ValueError(f"regions[{idx}] missing or non-string 'name'")

        if name in seen_names:
            raise ValueError(f"regions[{idx}] duplicate name {name!r}")
        seen_names.add(name)

        mode = raw.get("mode")
        if mode not in LOCK_MODES:
            raise ValueError(
                f"regions[{idx}] ({name!r}) invalid mode {mode!r}; "
                f"must be one of {sorted(LOCK_MODES)}"
            )

        entry: dict = {"name": name, "mode": mode}

        if mode == "transform":
            baseline = raw.get("baseline")
            if baseline is None:
                raise ValueError(
                    f"regions[{idx}] ({name!r}) mode='transform' requires 'baseline'"
                )
            entry["baseline"] = baseline
            # transform regions MAY also carry a current 'content' (rendered
            # form of the latest overlay); preserve if present
            if "content" in raw:
                entry["content"] = raw["content"]
        else:  # verbatim / lock
            content = raw.get("content")
            if content is None:
                raise ValueError(
                    f"regions[{idx}] ({name!r}) mode={mode!r} requires 'content'"
                )
            entry["content"] = content

        # pass through optional metadata (constraints, max_chars, etc.)
        for k, v in raw.items():
            if k not in entry and k not in {"name", "mode", "baseline", "content"}:
                entry[k] = v

        normalized.append(entry)

    return normalized


def regions_for_prompt(regions: list[dict]) -> dict:
    """Project the regions list into the shape the overlay LLM prompt expects.

    {
        "transform_regions": [
            {"name": "hero", "baseline": "..."},
            ...
        ],
        "verbatim_regions": [
            {"name": "disclosures", "content": "..."},
            ...
        ],
        # NOTE: regions with mode='lock' are intentionally EXCLUDED.
        # The LLM must not even know they exist.
    }

    Assumes `regions` has already been through validate_regions (caller's
    responsibility). Defensive on mode lookup nonetheless.
    """
    transform_regions: list[dict] = []
    verbatim_regions: list[dict] = []

    for r in regions:
        mode = r.get("mode")
        if mode == "transform":
            entry = {"name": r["name"], "baseline": r.get("baseline", "")}
            # forward optional constraints (max_chars, tone, etc.) if present
            for k in ("constraints", "max_chars", "tone", "hint"):
                if k in r:
                    entry[k] = r[k]
            transform_regions.append(entry)
        elif mode == "verbatim":
            verbatim_regions.append(
                {"name": r["name"], "content": r.get("content", "")}
            )
        elif mode == "lock":
            # excluded from prompt by design
            continue
        # unknown modes silently skipped here — validate_regions is the gate

    return {
        "transform_regions": transform_regions,
        "verbatim_regions": verbatim_regions,
    }


def apply_overlay_patch(
    baseline: dict,
    patch: dict,
    regions: list[dict],
) -> tuple[dict, list[str]]:
    """Apply an LLM-returned region_patches dict to baseline composition.

    Args:
        baseline : the deterministic baseline composition keyed by region name.
                   May carry extra non-region keys (theme, meta) which are
                   passed through untouched.
        patch    : {"region_patches": {<name>: <new_content>, ...}} OR a flat
                   {<name>: <new_content>} dict. We accept both shapes — LLM
                   output isn't always disciplined.
        regions  : the validated regions spec for the Case.

    Returns:
        (merged_composition, violations)
          - merged_composition : deep copy of baseline with allowed patches applied
          - violations         : list of human-readable strings
                                 ("<region>: <reason>")

    Rules:
      - region with mode='transform' : patch overwrites baseline content
      - region with mode='verbatim'  : patch REJECTED + violation logged
      - region with mode='lock'      : patch REJECTED + violation logged
                                       (LLM should never have seen it)
      - region NOT in regions list   : patch REJECTED as unknown

    NEVER raises on violation — returns baseline for that region and keeps going.
    The caller (composition_runtime / server.py) decides whether to alert.
    """
    merged = copy.deepcopy(baseline) if isinstance(baseline, dict) else {}
    violations: list[str] = []

    # Normalize patch shape: accept {"region_patches": {...}} or flat {<name>: ...}
    if isinstance(patch, dict) and "region_patches" in patch and isinstance(
        patch["region_patches"], dict
    ):
        patches = patch["region_patches"]
    elif isinstance(patch, dict):
        patches = patch
    else:
        # patch isn't a dict at all — refuse everything
        violations.append(
            f"<patch>: non-dict patch ({type(patch).__name__}); ignored entirely"
        )
        return merged, violations

    # Build region lookup keyed by name
    by_name: dict[str, dict] = {}
    for r in regions:
        # defensive: skip malformed entries instead of raising — caller may
        # have skipped validate_regions in a hotpath
        name = r.get("name")
        if isinstance(name, str):
            by_name[name] = r

    for region_name, new_content in patches.items():
        if not isinstance(region_name, str):
            violations.append(
                f"<patch>: non-string region key {region_name!r}; ignored"
            )
            continue

        region = by_name.get(region_name)
        if region is None:
            violations.append(
                f"{region_name}: unknown region (not in Case spec); patch rejected"
            )
            continue

        mode = region.get("mode")
        if mode == "transform":
            merged[region_name] = new_content
        elif mode == "verbatim":
            violations.append(
                f"{region_name}: mode=verbatim, patch rejected; baseline retained"
            )
            # ensure baseline content is present in merged
            if region_name not in merged:
                merged[region_name] = region.get("content")
        elif mode == "lock":
            violations.append(
                f"{region_name}: mode=lock, patch rejected "
                f"(LLM should not have seen this region); baseline retained"
            )
            if region_name not in merged:
                merged[region_name] = region.get("content")
        else:
            # unknown mode — should have been caught by validate_regions
            violations.append(
                f"{region_name}: unknown mode {mode!r}; patch rejected"
            )

    # Guarantee every spec'd region exists in the output (fills any region the
    # LLM didn't touch with the spec's baseline/content). Keeps consumers
    # downstream from doing key-presence checks.
    for name, region in by_name.items():
        if name in merged:
            continue
        if region.get("mode") == "transform":
            merged[name] = region.get("baseline")
        else:
            merged[name] = region.get("content")

    return merged, violations


def audit_trail(
    case_id: str,
    baseline: dict,
    patch: dict,
    applied: dict,
    violations: list[str],
) -> dict:
    """Build an audit record for one overlay composition.

    This module does NOT write to disk — the caller (server.py) decides where
    the record lives (chain ledger row, audit log file, alexandria-core, etc.).

    Shape:
        {
            "case_id":       <case_id>,
            "ts":            <ISO-8601 UTC>,
            "baseline_hash": sha256(baseline),
            "patch_hash":    sha256(patch),
            "applied_hash":  sha256(applied),
            "violations":    [<str>, ...]
        }
    """
    return {
        "case_id": case_id,
        "ts": _iso_now(),
        "baseline_hash": _sha256(baseline),
        "patch_hash": _sha256(patch),
        "applied_hash": _sha256(applied),
        "violations": list(violations) if violations else [],
    }


__all__ = [
    "LOCK_MODES",
    "LockViolationError",
    "validate_regions",
    "regions_for_prompt",
    "apply_overlay_patch",
    "audit_trail",
]
