"""ATLAS — Case spec CRUD (Task 18a, wave-A agent 0).

Cases are the public-facing microsites operators launch from their chat-CRM.
This module is the storage + validation layer for Case specs. Spec lives at
`slugs/<tenant>.cases.json`. See:
    docs/architecture/cases-substrate.md
    docs/architecture/transformer-sites.md

Functional style mirrors server.py. No classes beyond CaseScopeError.
"""
import datetime
import glob
import json
import os
import secrets
import threading
from typing import Optional

ATLAS = "/data/Projects/ATLAS"
SLUGS_DIR = f"{ATLAS}/slugs"

# Extensible — wave-B + downstream tasks may add kinds via in-process update.
CASE_KINDS = {
    "insurance-quote",
    "rta-register",
    "yoga-booking",
    "roofing-estimate",
    "custom",
}

# Known intake validators. `case_validators.py` (wave-A agent 7) is the runtime
# resolver; we keep the name list mirrored here so we can validate spec at
# create/update time even before case_validators imports cleanly.
KNOWN_VALIDATORS = {"vin", "ma_zip", "email", "phone", "text"}

# Region transformation modes (transformer-sites.md §Lock regions).
REGION_MODES = {"transform", "verbatim", "lock"}

# Suffix used on disk for the per-tenant cases file. The base `<tenant>.json`
# file in slugs/ is the legacy branding file (atlas_tenant_v0) and is NOT
# touched by this module.
CASES_SUFFIX = ".cases.json"

_LOCK = threading.Lock()


class CaseScopeError(Exception):
    """Raised when a cross-tenant Case access / collision is attempted.
    Mirrors server.py:TenantScopeError. HTTP handlers translate to 403."""
    pass


# ─── path helpers ────────────────────────────────────────────────────────

def _safe_tenant(s: str) -> str:
    """Match server.py:_safe_tenant — alnum + - _ only."""
    return "".join(c for c in (s or "") if c.isalnum() or c in "-_") or "main"


def _cases_path(tenant: str) -> str:
    return f"{SLUGS_DIR}/{_safe_tenant(tenant)}{CASES_SUFFIX}"


def _now_iso() -> str:
    return datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_case_id(tenant: str, kind: str) -> str:
    """`<tenant>-<kind>-<6hex>` per spec."""
    rand = secrets.token_hex(3)  # 6 hex chars
    return f"{_safe_tenant(tenant)}-{kind}-{rand}"


# ─── tenant-file load/save (atomic) ──────────────────────────────────────

def _empty_store(tenant: str) -> dict:
    return {"tenant": _safe_tenant(tenant), "cases": {}, "versions": {}}


def _load_store(tenant: str) -> dict:
    """Load `<tenant>.cases.json`. Returns empty structure if missing or
    unreadable. Never raises on read."""
    p = _cases_path(tenant)
    if not os.path.exists(p):
        return _empty_store(tenant)
    try:
        with open(p, "r") as f:
            d = json.load(f) or {}
    except Exception:
        return _empty_store(tenant)
    # tolerate partially-formed files — fill missing keys
    d.setdefault("tenant", _safe_tenant(tenant))
    d.setdefault("cases", {})
    d.setdefault("versions", {})
    return d


def _save_store(tenant: str, store: dict) -> None:
    """Atomic write: tmp + rename. Caller holds _LOCK."""
    os.makedirs(SLUGS_DIR, exist_ok=True)
    p = _cases_path(tenant)
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(store, f, indent=2, sort_keys=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)


# ─── cross-tenant uniqueness (slug / domain) ─────────────────────────────

def _iter_all_stores():
    """Yield (tenant, store) for every `*.cases.json` in slugs/. Used for
    domain / slug uniqueness checks across tenants."""
    if not os.path.isdir(SLUGS_DIR):
        return
    for path in glob.glob(f"{SLUGS_DIR}/*{CASES_SUFFIX}"):
        base = os.path.basename(path)
        tenant = base[: -len(CASES_SUFFIX)]
        try:
            with open(path, "r") as f:
                store = json.load(f) or {}
        except Exception:
            continue
        yield tenant, store


def _domain_owner(domain: str) -> Optional[tuple]:
    """Return (tenant, case_id) of the case that owns `domain`, or None."""
    if not domain:
        return None
    d = domain.strip().lower()
    for tenant, store in _iter_all_stores():
        for cid, spec in (store.get("cases") or {}).items():
            if (spec.get("domain") or "").strip().lower() == d:
                return (tenant, cid)
    return None


def _slug_owner_in_tenant(tenant: str, slug: str) -> Optional[str]:
    """Return case_id within `tenant` that owns `slug`, or None."""
    if not slug:
        return None
    s = slug.strip().lower()
    store = _load_store(tenant)
    for cid, spec in (store.get("cases") or {}).items():
        if (spec.get("slug") or "").strip().lower() == s:
            return cid
    return None


# ─── validator ───────────────────────────────────────────────────────────

def _validate_spec(spec: dict, *, current_case_id: Optional[str] = None) -> None:
    """Validate a Case spec. Raises ValueError on schema problems,
    CaseScopeError on cross-tenant slug/domain collisions.

    `current_case_id` is passed during update so a case isn't flagged as
    colliding with itself.
    """
    if not isinstance(spec, dict):
        raise ValueError("case spec must be a dict")

    tenant = spec.get("tenant")
    kind = spec.get("kind")
    label = spec.get("label")

    if not tenant or not isinstance(tenant, str):
        raise ValueError("case spec missing required key 'tenant'")
    if not kind or not isinstance(kind, str):
        raise ValueError("case spec missing required key 'kind'")
    if not label or not isinstance(label, str):
        raise ValueError("case spec missing required key 'label'")

    if kind not in CASE_KINDS:
        raise ValueError(
            f"case kind '{kind}' not in CASE_KINDS {sorted(CASE_KINDS)}"
        )

    # ── regions ──
    regions = spec.get("regions") or []
    if not isinstance(regions, list):
        raise ValueError("case spec 'regions' must be a list")
    for i, r in enumerate(regions):
        if not isinstance(r, dict):
            raise ValueError(f"regions[{i}] must be a dict")
        mode = r.get("mode")
        if mode not in REGION_MODES:
            raise ValueError(
                f"regions[{i}].mode '{mode}' not in {sorted(REGION_MODES)}"
            )

    # ── intake ──
    intake = spec.get("intake") or []
    if not isinstance(intake, list):
        raise ValueError("case spec 'intake' must be a list")
    for i, fld in enumerate(intake):
        if not isinstance(fld, dict):
            raise ValueError(f"intake[{i}] must be a dict")
        if "field" not in fld:
            raise ValueError(f"intake[{i}] missing required key 'field'")
        v = fld.get("validator")
        if v is not None and v not in KNOWN_VALIDATORS:
            raise ValueError(
                f"intake[{i}].validator '{v}' not in KNOWN_VALIDATORS "
                f"{sorted(KNOWN_VALIDATORS)}"
            )

    # ── domain uniqueness across tenants ──
    domain = spec.get("domain")
    if domain:
        owner = _domain_owner(domain)
        if owner is not None and owner != (tenant, current_case_id):
            raise CaseScopeError(
                f"domain '{domain}' already owned by tenant "
                f"'{owner[0]}' case '{owner[1]}'"
            )

    # ── slug uniqueness within tenant ──
    slug = spec.get("slug")
    if slug:
        existing = _slug_owner_in_tenant(tenant, slug)
        if existing is not None and existing != current_case_id:
            raise CaseScopeError(
                f"slug '{slug}' already owned by case '{existing}' in tenant "
                f"'{tenant}'"
            )


# ─── public CRUD ─────────────────────────────────────────────────────────

def case_create(tenant: str, spec: dict) -> str:
    """Create a new Case. Returns case_id. Spec's tenant key is overwritten
    with the caller's `tenant` to prevent cross-tenant creation. Generates
    case_id, stamps created_at, validates, persists."""
    tenant = _safe_tenant(tenant)
    spec = dict(spec or {})
    spec["tenant"] = tenant  # authoritative
    kind = spec.get("kind", "custom")
    case_id = _new_case_id(tenant, kind)
    spec["case_id"] = case_id
    spec.setdefault("created_at", _now_iso())
    spec.setdefault("regions", [])
    spec.setdefault("intake", [])

    _validate_spec(spec, current_case_id=case_id)

    with _LOCK:
        store = _load_store(tenant)
        store["cases"][case_id] = spec
        _save_store(tenant, store)
    return case_id


def case_read(tenant: str, case_id: str) -> Optional[dict]:
    """Read one Case. Returns spec dict or None. Enforces tenant scope: if
    the case is found but owned by a different tenant, raises CaseScopeError."""
    tenant = _safe_tenant(tenant)
    store = _load_store(tenant)
    spec = (store.get("cases") or {}).get(case_id)
    if spec is None:
        return None
    if (spec.get("tenant") or tenant) != tenant:
        raise CaseScopeError(
            f"case '{case_id}' belongs to tenant '{spec.get('tenant')}'; "
            f"requesting tenant is '{tenant}'"
        )
    return spec


def case_update(tenant: str, case_id: str, patch: dict) -> dict:
    """Apply `patch` (shallow merge) to a Case. Re-validates. Returns the
    full updated spec. Raises KeyError if case doesn't exist."""
    tenant = _safe_tenant(tenant)
    if not isinstance(patch, dict):
        raise ValueError("patch must be a dict")

    with _LOCK:
        store = _load_store(tenant)
        cur = (store.get("cases") or {}).get(case_id)
        if cur is None:
            raise KeyError(f"case '{case_id}' not found in tenant '{tenant}'")
        if (cur.get("tenant") or tenant) != tenant:
            raise CaseScopeError(
                f"case '{case_id}' belongs to tenant '{cur.get('tenant')}'; "
                f"update from tenant '{tenant}' forbidden"
            )

        merged = {**cur, **patch}
        # Never allow patch to migrate the case to a different tenant or to
        # rewrite the case_id — those are immutable.
        merged["tenant"] = cur["tenant"]
        merged["case_id"] = case_id
        merged["updated_at"] = _now_iso()

        _validate_spec(merged, current_case_id=case_id)

        store["cases"][case_id] = merged
        _save_store(tenant, store)
        return merged


def case_list(tenant: str) -> list:
    """All Cases owned by `tenant`. Returns a list of spec dicts. Archived
    cases are included; filter on `status == 'archived'` if you want only
    live ones."""
    tenant = _safe_tenant(tenant)
    store = _load_store(tenant)
    return list((store.get("cases") or {}).values())


def case_publish(tenant: str, case_id: str) -> dict:
    """Stamp `published_at`, bump version, snapshot the current spec.
    Returns the published snapshot dict with its `version` int."""
    tenant = _safe_tenant(tenant)
    with _LOCK:
        store = _load_store(tenant)
        cur = (store.get("cases") or {}).get(case_id)
        if cur is None:
            raise KeyError(f"case '{case_id}' not found in tenant '{tenant}'")
        if (cur.get("tenant") or tenant) != tenant:
            raise CaseScopeError(
                f"case '{case_id}' belongs to tenant '{cur.get('tenant')}'; "
                f"publish from tenant '{tenant}' forbidden"
            )

        versions = store.setdefault("versions", {}).setdefault(case_id, [])
        next_version = (versions[-1]["version"] + 1) if versions else 1
        ts = _now_iso()

        cur["published_at"] = ts
        cur["version"] = next_version
        cur["status"] = "published"
        store["cases"][case_id] = cur

        # Deep-copy snapshot via json round-trip — cheap, isolates from
        # later in-place mutation.
        snapshot = json.loads(json.dumps(cur))
        entry = {"version": next_version, "published_at": ts, "snapshot": snapshot}
        versions.append(entry)

        _save_store(tenant, store)
        return entry


def case_archive(tenant: str, case_id: str) -> bool:
    """Mark a Case as archived. Spec is preserved (not deleted) so existing
    customer threads keep their case_id reference. Returns True if archived,
    False if the case didn't exist."""
    tenant = _safe_tenant(tenant)
    with _LOCK:
        store = _load_store(tenant)
        cur = (store.get("cases") or {}).get(case_id)
        if cur is None:
            return False
        if (cur.get("tenant") or tenant) != tenant:
            raise CaseScopeError(
                f"case '{case_id}' belongs to tenant '{cur.get('tenant')}'; "
                f"archive from tenant '{tenant}' forbidden"
            )
        cur["status"] = "archived"
        cur["archived_at"] = _now_iso()
        # Drop slug + domain claims so they free up for re-use.
        cur.pop("slug", None)
        cur.pop("domain", None)
        store["cases"][case_id] = cur
        _save_store(tenant, store)
        return True


# ─── cross-tenant resolution (public-surface entrypoints) ────────────────

def case_resolve_by_slug(slug: str) -> Optional[dict]:
    """Cross-tenant lookup used by /s/<slug> handler. Returns the Case spec
    or None. Skips archived cases. Caller is the public surface — it does
    NOT enforce tenant scope (that's the WHOLE POINT of public surfaces)."""
    if not slug:
        return None
    s = slug.strip().lower()
    for tenant, store in _iter_all_stores():
        for cid, spec in (store.get("cases") or {}).items():
            if (spec.get("status") == "archived"):
                continue
            if (spec.get("slug") or "").strip().lower() == s:
                return spec
    return None


def case_resolve_by_domain(host: str) -> Optional[dict]:
    """Cross-tenant lookup used by Caddy's tenant resolution for custom
    domains. `host` is the Host header (possibly with port). Skips archived
    cases. Returns spec or None."""
    if not host:
        return None
    h = host.strip().lower()
    # Strip port suffix if present (e.g. "lennoxautoquote.com:443").
    if ":" in h:
        h = h.split(":", 1)[0]
    for tenant, store in _iter_all_stores():
        for cid, spec in (store.get("cases") or {}).items():
            if (spec.get("status") == "archived"):
                continue
            if (spec.get("domain") or "").strip().lower() == h:
                return spec
    return None
