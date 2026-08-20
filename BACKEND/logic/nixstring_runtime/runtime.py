"""nixstring_runtime/runtime.py — profile-driven chain runtime for ATLAS.

nixstring is a place where technology and people mix. A user passes an array of
profiles into the runtime; the runtime composes capability chains and emits a
runnable manifest. The manifest follows the APP_SHELL model:

    bucket → chain → post → share

Profiles:
  - user      identity, preferences, packages
  - tenant    e.g. homerender3d.com, lennoxrisk.com, nixstring.com
  - capability  tools/skills this composition can invoke
  - chain     a pre-built chain template

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
ATLAS = ROOT.parents[2]

STORE_DIR = ATLAS / "stores" / "nixstring_runtime"
STORE_DIR.mkdir(parents=True, exist_ok=True)

DCC_BIN = ATLAS / "bin" / "dcc"


@dataclass
class Profile:
    profile_id: str
    kind: str  # user | tenant | capability | chain
    scope: str
    data: dict
    source: str = "runtime"


@dataclass
class Composition:
    composition_id: str
    profiles: list[Profile]
    manifest: dict
    created_at: float


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _cid_from_profiles(profiles: list[Profile]) -> str:
    canonical = json.dumps(
        [{"id": p.profile_id, "kind": p.kind, "scope": p.scope} for p in profiles],
        sort_keys=True,
    ).encode()
    return _sha256(canonical)[:32]


def _dcc_claim(agent_id: str, kind: str, scope: str, body: dict) -> None:
    try:
        env = os.environ.copy()
        env["DCC_AGENT"] = agent_id
        subprocess.run(
            [str(DCC_BIN), "claim", kind, scope, json.dumps(body)],
            capture_output=True,
            text=True,
            cwd=str(ATLAS),
            env=env,
            check=False,
            timeout=10,
        )
    except Exception:
        pass


def load_profile(profile_id: str, kind: str | None = None) -> Profile | None:
    """Load a profile from the runtime store or from a tenant/hub scope."""
    path = STORE_DIR / f"profile_{profile_id}.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        return Profile(
            profile_id=profile_id,
            kind=data.get("kind", kind or "user"),
            scope=data.get("scope", "nixstring.com/runtime"),
            data=data.get("data", {}),
            source=data.get("source", "store"),
        )
    # Fallback: tenant profiles can be inferred from hub scopes.
    tenant_map = {
        "homerender3d": "homerender3d.com",
        "lennox": "lennoxrisk.com",
        "lyv": "lyv-realty-ai.com",
        "nixstring": "nixstring.com",
        "3xonnel": "3xonnel.com",
        "guild": "guilds.nixstring.com",
        "component": "components.nixstring.com",
    }
    for key, domain in tenant_map.items():
        if key in profile_id.lower() or domain in profile_id.lower():
            return Profile(
                profile_id=profile_id,
                kind="tenant",
                scope=domain,
                data={"domain": domain, "buckets": _default_buckets(key)},
                source="inferred",
            )
    return None


def _default_buckets(tenant_key: str) -> list[dict]:
    buckets = {
        "homerender3d": [
            {"id": "camera", "label": "Camera", "icon": "camera", "tool": "camera_primitive"},
            {"id": "archviz", "label": "3D Room", "icon": "box", "tool": "doc_pipeline"},
            {"id": "blueprint", "label": "Blueprint", "icon": "layers", "tool": "doc_pipeline"},
            {"id": "contractor", "label": "Contractor", "icon": "hard-hat", "tool": "hub_network"},
        ],
        "lennox": [
            {"id": "form", "label": "Form", "icon": "file-text", "tool": "lyv_intake"},
            {"id": "policy", "label": "Policy", "icon": "shield", "tool": "legacy_7000"},
            {"id": "photo", "label": "Photo", "icon": "camera", "tool": "camera_primitive"},
        ],
        "lyv": [
            {"id": "camera", "label": "Capture", "icon": "camera", "tool": "camera_primitive"},
            {"id": "parcel", "label": "Parcel", "icon": "map-pin", "tool": "lyv_assessor"},
            {"id": "listing", "label": "Listing", "icon": "home", "tool": "do_app_publish"},
        ],
        "nixstring": [
            {"id": "profile", "label": "Profile", "icon": "user", "tool": "nixstring_identity"},
            {"id": "post", "label": "Post", "icon": "send", "tool": "nixstream"},
            {"id": "market", "label": "Market", "icon": "shopping-bag", "tool": "marketplace"},
        ],
    }
    return buckets.get(tenant_key, buckets["nixstring"])


def save_profile(profile: Profile) -> None:
    path = STORE_DIR / f"profile_{profile.profile_id}.json"
    payload = {
        "profile_id": profile.profile_id,
        "kind": profile.kind,
        "scope": profile.scope,
        "data": profile.data,
        "source": profile.source,
        "saved_at": _now(),
    }
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")


def compose(profiles: list[dict], owner: str = "anonymous") -> Composition:
    """Compose a chain manifest from an array of profile descriptors."""
    loaded: list[Profile] = []
    for p in profiles:
        if isinstance(p, Profile):
            loaded.append(p)
            continue
        pid = p.get("profile_id") or p.get("id")
        kind = p.get("kind")
        existing = load_profile(pid, kind) if pid else None
        if existing:
            loaded.append(existing)
        else:
            loaded.append(
                Profile(
                    profile_id=pid or f"inline-{uuid.uuid4().hex[:8]}",
                    kind=kind or "capability",
                    scope=p.get("scope", "nixstring.com/runtime"),
                    data=p.get("data", p),
                    source="inline",
                )
            )

    # Build manifest from the union of capabilities + tenant buckets + user prefs.
    tenant = next((p for p in loaded if p.kind == "tenant"), None)
    user = next((p for p in loaded if p.kind == "user"), None)
    capabilities = [p for p in loaded if p.kind == "capability"]
    chain_template = next((p for p in loaded if p.kind == "chain"), None)

    domain = tenant.scope if tenant else "nixstring.com"
    tenant_key = domain.split(".")[0]
    buckets = (tenant.data.get("buckets", []) if tenant else []) or _default_buckets(tenant_key)

    # Apply capability grants: a capability profile can enable/disable tools.
    enabled_tools: set[str] = set()
    for c in capabilities:
        enabled_tools.update(c.data.get("tools", []))
        enabled_tools.update(c.data.get("can", []))
    if not enabled_tools:
        enabled_tools = {b["tool"] for b in buckets}

    visible_buckets = [b for b in buckets if b["tool"] in enabled_tools]

    manifest = {
        "cid": _cid_from_profiles(loaded),
        "domain": domain,
        "owner": owner,
        "app_shell": {
            "layers": ["build", "market", "social", "app"],
            "active_layer": "build",
        },
        "buckets": visible_buckets,
        "chain": {
            "steps": [],
            "gates": [],
        },
        "post": {
            "kind": "chain",
            "audience": user.data.get("audience", ["self"]) if user else ["self"],
        },
        "share": {
            "slug": None,
            "networks": [],
        },
        "profiles": [
            {"profile_id": p.profile_id, "kind": p.kind, "scope": p.scope} for p in loaded
        ],
    }

    if chain_template:
        manifest["chain"]["steps"] = chain_template.data.get("steps", [])
        manifest["chain"]["gates"] = chain_template.data.get("gates", [])
    else:
        # Default chain: first bucket with a camera-like tool, then publish.
        first_bucket = next((b for b in visible_buckets if "camera" in b["id"]), visible_buckets[0] if visible_buckets else None)
        if first_bucket:
            manifest["chain"]["steps"].append({"bucket": first_bucket["id"], "tool": first_bucket["tool"], "order": "OPEN"})
        publish_bucket = next((b for b in visible_buckets if b["id"] in ("listing", "post", "blueprint")), None)
        if publish_bucket:
            manifest["chain"]["steps"].append({"bucket": publish_bucket["id"], "tool": publish_bucket["tool"], "order": "GATE"})

    comp = Composition(
        composition_id=f"cmp-{_cid_from_profiles(loaded)}",
        profiles=loaded,
        manifest=manifest,
        created_at=time.time(),
    )

    # Persist.
    (STORE_DIR / f"composition_{comp.composition_id}.json").write_text(
        json.dumps({"composition_id": comp.composition_id, "manifest": manifest, "created_at": comp.created_at}, indent=2, default=str),
        encoding="utf-8",
    )

    _dcc_claim(
        "agent:profile_runtime",
        "checkpoint",
        f"nixstring.com/runtime/{comp.composition_id}",
        {
            "event": "composed",
            "composition_id": comp.composition_id,
            "cid": manifest["cid"],
            "domain": domain,
            "owner": owner,
            "bucket_count": len(visible_buckets),
            "ts": _now(),
        },
    )
    return comp


def get_composition(comp_id: str) -> Composition | None:
    path = STORE_DIR / f"composition_{comp_id}.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return Composition(
        composition_id=data["composition_id"],
        profiles=[],
        manifest=data["manifest"],
        created_at=data.get("created_at", 0),
    )


def list_compositions(domain: str | None = None, limit: int = 50) -> list[dict]:
    rows = []
    for p in sorted(STORE_DIR.glob("composition_*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        data = json.loads(p.read_text(encoding="utf-8"))
        if domain and data.get("manifest", {}).get("domain") != domain:
            continue
        rows.append(
            {
                "composition_id": data["composition_id"],
                "domain": data.get("manifest", {}).get("domain"),
                "owner": data.get("manifest", {}).get("owner"),
                "created_at": data.get("created_at"),
            }
        )
    return rows[:limit]
