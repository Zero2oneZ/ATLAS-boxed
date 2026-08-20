#!/usr/bin/env python3
"""L1 — Crate census sharder.

Reads crates_ssot.json + gently/REGISTRY.md, re-buckets rows by canonical
domain (REGISTRY headings for gently-side; structural for gos-rm and
atlas-bin), packs into shards of ~SHARD_SIZE entries, writes manifests to
.chain/census/shards/shard_<NN>.json so L2 Explore agents have everything
needed in one file.

Each shard manifest is self-contained: schema text inline, crate list,
output path, prompt fragment. L2 agent reads ONE file and writes ONE file.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

SSOT = Path("/data/Projects/ATLAS/crates_ssot.json")
REGISTRY = Path("/data/Projects/gently/REGISTRY.md")
SHARD_DIR = Path("/data/Projects/ATLAS/.chain/census/shards")
RESULT_DIR = Path("/data/Projects/ATLAS/.chain/census/results")
CHAIN_FILE = Path("/data/Projects/ATLAS/.chain/census/chain.jsonl")

SHARD_SIZE = 14  # target crates per shard

DOMAIN_SHORT = {
    "CORE / CRYPTO": "core",
    "INTELLIGENCE / AI": "ai",
    "RUNTIME / AGENT LIFECYCLE": "runtime",
    "IDENTITY / VAULT": "identity",
    "FACE-SVG / EMBASSY FORMAT": "face",
    "TENSORCHAIN.IO — MCP SERVICE + DROPLET INFRASTRUCTURE": "tensorchain",
    "NETWORK / FACE": "network",
    "CHAIN / FINANCE / DEFI": "defi",
    "MCP / TOOLS": "mcp",
    "MODELS / ML": "ml",
    "SOCIAL / MEDIA": "social",
    "DOCUMENTS / KNOWLEDGE": "docs",
    "IDE / SHELL / BROWSER": "ide",
    "MESH / NETWORK": "mesh",
    "WALLET / KEYS": "wallet",
    "MISC / UTILS": "misc",
    "SECURITY": "security",
    "DISCOVERY / ANALYSIS": "discovery",
}


def parse_registry_domains(md: str) -> dict[str, str]:
    """Returns {crate_name: domain_short}."""
    out: dict[str, str] = {}
    current_domain: str | None = None
    for line in md.splitlines():
        m = re.match(r"^###\s+(.+?)\s*(\(\d+\))?\s*(←.*)?$", line)
        if m:
            heading = m.group(1).strip().rstrip("—").strip()
            short = DOMAIN_SHORT.get(heading)
            current_domain = short
            continue
        if current_domain is None:
            continue
        # Find backtick-quoted crate names on this line
        for crate in re.findall(r"`([a-z][a-z0-9\-]+)`", line):
            if crate.startswith(("gently-", "telos-", "codie-", "bb-",
                                 "orc-", "spawn-", "app-", "trollz-",
                                 "lasso", "kitchen-")):
                out.setdefault(crate, current_domain)
            elif crate in {
                "ggml", "orchestrator", "fool.svg",
            }:
                continue
            else:
                # Single-word names like "ggml" — accept if it looks like a crate
                if re.match(r"^[a-z][a-z0-9\-]*$", crate) and len(crate) > 2:
                    out.setdefault(crate, current_domain)
    return out


def gos_rm_bucket(path: str, name: str) -> str:
    """Sub-bucket for GentlyOS-Rusted-Metal archive crates by path hint."""
    p = path.lower()
    if "/cli-tools/" in p or p.startswith("cli-tools"):
        return "archive-cli"
    if "/apps/" in p or p.startswith("apps"):
        return "archive-apps"
    if "/codie/" in p.lower() or "codie" in name.lower():
        return "archive-codie"
    if "/doc-builder/" in p or "/docs/" in p:
        return "archive-docs"
    if "trade" in name.lower() or "/biz/" in p:
        return "archive-trade"
    if name.startswith("gently-"):
        return "archive-gently"
    if name.startswith("telos-"):
        return "archive-telos"
    return "archive-misc"


def atlas_bin_bucket(name: str) -> str:
    """Sub-bucket atlas-bin scripts by prefix."""
    n = name.lower()
    if n.startswith("_decompose"):
        return "atlas-bin-decompose"
    if n.startswith("_"):
        return "atlas-bin-internal"
    if "scene" in n or "image" in n or "mesh" in n or "decompose" in n:
        return "atlas-bin-scene"
    if "hf" in n or "drop" in n or "push" in n or "sync" in n or "intake" in n:
        return "atlas-bin-corpus"
    if "gpu" in n:
        return "atlas-bin-gpu"
    if "claude" in n or "chain" in n or "conductor" in n:
        return "atlas-bin-chain"
    if "render" in n or "audit" in n or "state" in n or "pair" in n:
        return "atlas-bin-eval"
    if "blender" in n or "rig" in n or "skin" in n or "retopo" in n:
        return "atlas-bin-3d"
    if "ltx" in n or "video" in n or "bake" in n:
        return "atlas-bin-video"
    if "card" in n or "deck" in n or "factory" in n or "creature" in n:
        return "atlas-bin-content"
    return "atlas-bin-misc"


def heuristic_domain(name: str, root: str) -> str:
    n = name.lower()
    if n.startswith("telos-"):
        return "telos"
    if n.startswith("codie-"):
        return "ai"
    if n.startswith("bb-"):
        return "runtime"
    if n.startswith("orc-"):
        return "runtime"
    if n.startswith("trollz-"):
        return "social"
    if n.startswith("lasso"):
        return "discovery"
    if "vault" in n or "key" in n or "wallet" in n:
        return "identity"
    if "face" in n or "embassy" in n:
        return "face"
    if "alex" in n or "rag" in n or "brain" in n or "inference" in n:
        return "ai"
    if "wire" in n or "mesh" in n or "net" in n:
        return "network"
    if "audit" in n or "scan" in n or "guard" in n or "monitor" in n:
        return "security"
    return "misc"


def pack_shards(rows: list[dict]) -> list[dict]:
    """Group rows by domain → split oversize → merge tiny → emit shards."""
    by_dom: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_dom[r["assigned_domain"]].append(r)

    shards: list[dict] = []
    leftovers: list[dict] = []

    # Sort domain keys deterministically
    for dom in sorted(by_dom.keys()):
        items = sorted(by_dom[dom], key=lambda r: r["name"])
        if len(items) >= SHARD_SIZE:
            # Split into chunks of SHARD_SIZE
            for i in range(0, len(items), SHARD_SIZE):
                chunk = items[i:i + SHARD_SIZE]
                shards.append({"domain": dom, "items": chunk})
        else:
            leftovers.extend(items)

    # Pack leftovers into mixed-domain shards
    leftovers.sort(key=lambda r: (r["assigned_domain"], r["name"]))
    while leftovers:
        chunk = leftovers[:SHARD_SIZE]
        leftovers = leftovers[SHARD_SIZE:]
        doms = sorted({r["assigned_domain"] for r in chunk})
        label = "mixed-" + "-".join(doms)[:40]
        shards.append({"domain": label, "items": chunk})

    return shards


SCHEMA_TEXT = """\
Return a JSON array of objects, one per crate in your shard. Each object MUST match:

{
  "crate_hash": "<copy from input>",
  "root": "<copy from input>",
  "path": "<copy from input>",
  "name": "<copy from input>",
  "version": "0.1.0",
  "domain": "<short domain key>",
  "status": "active | archive | stub | broken",
  "purpose_one_line": "<<=25 words plain English>",
  "purpose_paragraph": "<2-3 sentences>",
  "inputs":  [{"name": "", "type": "", "required": true}],
  "outputs": [{"name": "", "type": ""}],
  "key_apis": ["..."],
  "depends_on": ["..."],
  "used_by":    ["..."],
  "dispatch": {
    "kind": "mcp_tool | bin_script | http_rpc | bb_program | none",
    "id":   "<dotted handle>",
    "ready": true
  },
  "card": {
    "primary_kind": "status_pill_row | toggle_list | action_button_row | bar_chart_mini | progress_bar_list | tag_cloud | slider | text_block | composite | none",
    "state_keys": [{"key": "", "type": "bool|int|float|str|enum|list", "default": null}],
    "buttons":    [{"label": "", "prompt_template": ""}],
    "context_tag": "<short tag for active-context pool>",
    "sample_card_json": { }
  },
  "scores": {
    "wire_readiness": 0.0,
    "card_complexity": 0.0,
    "leverage": 0.0
  },
  "flags": [],
  "confidence": 0.0
}

Closed enums — do not invent values outside these:
  card.primary_kind ∈ {status_pill_row, toggle_list, action_button_row,
                        bar_chart_mini, progress_bar_list, tag_cloud,
                        slider, text_block, composite, none}
  dispatch.kind     ∈ {mcp_tool, bin_script, http_rpc, bb_program, none}
  state_keys.type   ∈ {bool, int, float, str, enum, list}
  status            ∈ {active, archive, stub, broken}

Rules:
- READ-ONLY. Do not modify any crate.
- For each crate, read: Cargo.toml, lib.rs or main.rs (top 200 lines),
  CLAUDE.md if present, README.md if present.
- If a crate looks like a stub (no real logic), mark status="stub",
  card.primary_kind="none", scores all 0, and move on.
- For atlas-bin scripts (kind="atlas-bin-script"), read the script directly;
  treat the file as the "crate" and infer inputs/outputs from argv parsing.
- For GentlyOS-Rusted-Metal (root="gos-rm"), mark status="archive".
- Be conservative on confidence: 0.8 only if you read full lib.rs + CLAUDE.md.
- sample_card_json must be valid JSON that an HTMX/React renderer could draw
  without further inference. Mirror the closed vocabulary in §4a.
- Write your output as a JSON array to the output_path field on this shard
  manifest. Do NOT pretty-print — one row per line is fine.
- Return a brief one-line confirmation of: count written + output path.
"""


def main() -> int:
    SHARD_DIR.mkdir(parents=True, exist_ok=True)
    RESULT_DIR.mkdir(parents=True, exist_ok=True)

    ssot = json.loads(SSOT.read_text())
    registry_map = parse_registry_domains(REGISTRY.read_text())

    # Assign canonical domain per row
    domain_counts: dict[str, int] = defaultdict(int)
    enriched = []
    for r in ssot["rows"]:
        name = r["name"]
        root = r["root"]
        if root == "gos-rm":
            assigned = gos_rm_bucket(r["path"], name)
        elif root == "atlas-bin":
            assigned = atlas_bin_bucket(name)
        elif name in registry_map:
            assigned = registry_map[name]
        else:
            assigned = heuristic_domain(name, root)
        r2 = dict(r)
        r2["assigned_domain"] = assigned
        enriched.append(r2)
        domain_counts[assigned] += 1

    # Pack into shards
    raw_shards = pack_shards(enriched)

    # Write shard manifests
    manifest_index = []
    for i, sh in enumerate(raw_shards):
        sid = f"shard_{i:03d}"
        out_path = RESULT_DIR / f"{sid}.json"
        # Trim items to dive-essentials
        dive_items = [
            {
                "crate_hash": r["crate_hash"],
                "root": r["root"],
                "path": r["path"],
                "abs_path": r["abs_path"],
                "name": r["name"],
                "version": r["version"],
                "kind": r["kind"],
                "raw_deps": r["raw_deps"][:20],
                "description_cargo": r["description_cargo"],
                "assigned_domain": r["assigned_domain"],
            }
            for r in sh["items"]
        ]
        manifest = {
            "shard_id": sid,
            "domain": sh["domain"],
            "n_crates": len(dive_items),
            "schema_version": "crate_descriptor_v1_card",
            "output_path": str(out_path),
            "schema_text": SCHEMA_TEXT,
            "crates": dive_items,
        }
        manifest_path = SHARD_DIR / f"{sid}.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
        manifest_index.append({
            "shard_id": sid,
            "domain": sh["domain"],
            "n_crates": len(dive_items),
            "manifest_path": str(manifest_path),
            "output_path": str(out_path),
        })

    # Top-level index
    index_payload = {
        "version": "shard_index_v0",
        "n_shards": len(manifest_index),
        "total_crates": sum(m["n_crates"] for m in manifest_index),
        "by_domain": dict(domain_counts),
        "shards": manifest_index,
    }
    (SHARD_DIR / "INDEX.json").write_text(json.dumps(index_payload, indent=2) + "\n")

    # Chain link
    link = {
        "layer": "L1",
        "op": "shard",
        "n_shards": len(manifest_index),
        "total_crates": index_payload["total_crates"],
        "by_domain": dict(domain_counts),
        "ts": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).isoformat(),
    }
    with CHAIN_FILE.open("a") as f:
        f.write(json.dumps(link) + "\n")

    # Summary
    print(f"[L1] wrote {len(manifest_index)} shard manifests → {SHARD_DIR}")
    print(f"[L1] total crates in shards: {index_payload['total_crates']}")
    print()
    print("=== DOMAIN COUNTS ===")
    for k, v in sorted(domain_counts.items(), key=lambda x: -x[1]):
        print(f"  {k:>32}: {v}")
    print()
    print("=== SHARDS ===")
    for m in manifest_index:
        print(f"  {m['shard_id']}  [{m['domain']:<24}] {m['n_crates']:>3} crates")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
