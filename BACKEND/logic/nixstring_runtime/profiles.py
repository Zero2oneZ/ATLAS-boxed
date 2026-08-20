"""nixstring_runtime/profiles.py — prefab profile registry for client onboarding.

Every tenant can offer a set of sick-looking prefab profiles that the browser
auto-detects or lets the user swipe through. A prefab is just a profile array
fragment: tenant + user + capabilities + optional chain template.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent

PREFABS: list[dict] = [
    {
        "prefab_id": "homerender3d/realtor_pro",
        "tenant": "homerender3d.com",
        "role": "Realtor Pro",
        "tagline": "Capture listings, design rooms, chain contractors.",
        "accent": "#00ff9d",
        "icon": "home",
        "profiles": [
            {"profile_id": "homerender3d", "kind": "tenant"},
            {"profile_id": "realtor-pro", "kind": "user", "data": {"audience": ["buyers", "contractors"], "tier": "pro"}},
            {"profile_id": "can-capture", "kind": "capability", "data": {"tools": ["camera_primitive", "doc_pipeline"]}},
        ],
        "chain": {
            "steps": [
                {"bucket": "camera", "tool": "camera_primitive", "order": "OPEN"},
                {"bucket": "archviz", "tool": "doc_pipeline", "order": "OPEN"},
                {"bucket": "blueprint", "tool": "doc_pipeline", "order": "GATE"},
            ]
        },
    },
    {
        "prefab_id": "homerender3d/homeowner",
        "tenant": "homerender3d.com",
        "role": "Homeowner",
        "tagline": "Plan your space, find pros, get quotes.",
        "accent": "#58a6ff",
        "icon": "key",
        "profiles": [
            {"profile_id": "homerender3d", "kind": "tenant"},
            {"profile_id": "homeowner", "kind": "user", "data": {"audience": ["contractors"], "tier": "free"}},
            {"profile_id": "can-plan", "kind": "capability", "data": {"tools": ["doc_pipeline"]}},
        ],
        "chain": {
            "steps": [
                {"bucket": "blueprint", "tool": "doc_pipeline", "order": "OPEN"},
                {"bucket": "contractor", "tool": "hub_network", "order": "GATE"},
            ]
        },
    },
    {
        "prefab_id": "homerender3d/contractor",
        "tenant": "homerender3d.com",
        "role": "Contractor",
        "tagline": "Win jobs, bid on blueprints, share your work.",
        "accent": "#ffd93d",
        "icon": "tool",
        "profiles": [
            {"profile_id": "homerender3d", "kind": "tenant"},
            {"profile_id": "contractor", "kind": "user", "data": {"audience": ["homeowners"], "tier": "pro"}},
            {"profile_id": "can-bid", "kind": "capability", "data": {"tools": ["hub_network", "camera_primitive"]}},
        ],
        "chain": {
            "steps": [
                {"bucket": "blueprint", "tool": "doc_pipeline", "order": "OPEN"},
                {"bucket": "camera", "tool": "camera_primitive", "order": "GATE"},
            ]
        },
    },
    {
        "prefab_id": "lennoxrisk/agent",
        "tenant": "lennoxrisk.com",
        "role": "Insurance Agent",
        "tagline": "Intake clients, bind policies, manage renewals.",
        "accent": "#ff6b6b",
        "icon": "shield",
        "profiles": [
            {"profile_id": "lennox", "kind": "tenant"},
            {"profile_id": "agent", "kind": "user", "data": {"audience": ["customers"], "tier": "agency"}},
            {"profile_id": "can-bind", "kind": "capability", "data": {"tools": ["legacy_7000", "camera_primitive"]}},
        ],
        "chain": {
            "steps": [
                {"bucket": "form", "tool": "lyv_intake", "order": "OPEN"},
                {"bucket": "policy", "tool": "legacy_7000", "order": "GATE"},
            ]
        },
    },
    {
        "prefab_id": "lennoxrisk/customer",
        "tenant": "lennoxrisk.com",
        "role": "Customer",
        "tagline": "Get a quote, upload docs, chat your agent.",
        "accent": "#ff9d3c",
        "icon": "user",
        "profiles": [
            {"profile_id": "lennox", "kind": "tenant"},
            {"profile_id": "customer", "kind": "user", "data": {"audience": ["agent"], "tier": "free"}},
            {"profile_id": "can-quote", "kind": "capability", "data": {"tools": ["lyv_intake", "camera_primitive"]}},
        ],
        "chain": {
            "steps": [
                {"bucket": "form", "tool": "lyv_intake", "order": "OPEN"},
                {"bucket": "photo", "tool": "camera_primitive", "order": "OPEN"},
            ]
        },
    },
    {
        "prefab_id": "lyv/seller",
        "tenant": "lyv-realty-ai.com",
        "role": "Seller",
        "tagline": "Price your home, list it, schedule showings.",
        "accent": "#00d2d3",
        "icon": "home",
        "profiles": [
            {"profile_id": "lyv", "kind": "tenant"},
            {"profile_id": "seller", "kind": "user", "data": {"audience": ["buyers"], "tier": "free"}},
            {"profile_id": "can-list", "kind": "capability", "data": {"tools": ["camera_primitive", "lyv_assessor", "do_app_publish"]}},
        ],
        "chain": {
            "steps": [
                {"bucket": "camera", "tool": "camera_primitive", "order": "OPEN"},
                {"bucket": "parcel", "tool": "lyv_assessor", "order": "OPEN"},
                {"bucket": "listing", "tool": "do_app_publish", "order": "GATE"},
            ]
        },
    },
    {
        "prefab_id": "lyv/buyer",
        "tenant": "lyv-realty-ai.com",
        "role": "Buyer",
        "tagline": "Browse listings, compare prices, book tours.",
        "accent": "#9b59b6",
        "icon": "search",
        "profiles": [
            {"profile_id": "lyv", "kind": "tenant"},
            {"profile_id": "buyer", "kind": "user", "data": {"audience": ["agents"], "tier": "free"}},
            {"profile_id": "can-search", "kind": "capability", "data": {"tools": ["lyv_assessor"]}},
        ],
        "chain": {
            "steps": [
                {"bucket": "parcel", "tool": "lyv_assessor", "order": "OPEN"},
                {"bucket": "listing", "tool": "do_app_publish", "order": "OPEN"},
            ]
        },
    },
    {
        "prefab_id": "nixstring/creator",
        "tenant": "nixstring.com",
        "role": "Creator",
        "tagline": "Build posts, chain apps, share your audience.",
        "accent": "#00ff9d",
        "icon": "sparkles",
        "profiles": [
            {"profile_id": "nixstring", "kind": "tenant"},
            {"profile_id": "creator", "kind": "user", "data": {"audience": ["followers"], "tier": "free"}},
            {"profile_id": "can-create", "kind": "capability", "data": {"tools": ["component_studio", "nixstream"]}},
        ],
        "chain": {
            "steps": [
                {"bucket": "profile", "tool": "nixstring_identity", "order": "OPEN"},
                {"bucket": "post", "tool": "nixstream", "order": "OPEN"},
            ]
        },
    },
]


def list_prefabs(tenant: str | None = None) -> list[dict]:
    if tenant:
        return [p for p in PREFABS if p["tenant"] == tenant]
    return PREFABS


def get_prefab(prefab_id: str) -> dict | None:
    for p in PREFABS:
        if p["prefab_id"] == prefab_id:
            return p
    return None


def pick_prefab(hostname: str, path: str = "/", stored_prefab: str | None = None) -> dict | None:
    """Pick the most likely prefab from client context."""
    if stored_prefab:
        stored = get_prefab(stored_prefab)
        if stored:
            return stored
    tenant_map = {
        "homerender3d.com": "homerender3d",
        "lennoxrisk.com": "lennoxrisk",
        "lyv-realty-ai.com": "lyv",
        "nixstring.com": "nixstring",
        "3xonnel.com": "3xonnel",
        "guilds.nixstring.com": "guild",
        "components.nixstring.com": "component",
    }
    tenant_key = None
    for domain, key in tenant_map.items():
        if domain in hostname or hostname.endswith(domain.split(".")[0]):
            tenant_key = key
            break
    if not tenant_key:
        tenant_key = "nixstring"

    # Path intent hints.
    if "realtor" in path or "agent" in path or "dashboard" in path:
        prefab_id = f"{tenant_key}/agent" if tenant_key == "lennoxrisk" else f"{tenant_key}/realtor_pro"
    elif "contractor" in path or "pro" in path:
        prefab_id = f"{tenant_key}/contractor"
    elif "sell" in path or "seller" in path:
        prefab_id = f"{tenant_key}/seller"
    elif "buy" in path or "search" in path:
        prefab_id = f"{tenant_key}/buyer"
    else:
        # Defaults per tenant.
        defaults = {
            "homerender3d": "homerender3d/realtor_pro",
            "lennoxrisk": "lennoxrisk/customer",
            "lyv": "lyv/buyer",
            "nixstring": "nixstring/creator",
        }
        prefab_id = defaults.get(tenant_key, "nixstring/creator")

    return get_prefab(prefab_id)
