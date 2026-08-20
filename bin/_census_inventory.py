#!/usr/bin/env python3
"""L0 — Crate census inventory.

Walks gently/, GentlyOS-Rusted-Metal/, and ATLAS/bin/ to produce a skeleton
crates_ssot.json with one row per Rust crate / bin script.

Deterministic hash: sha1(root|relpath|name|sorted_deps)[:16].
Skeleton rows have status="unread"; L2 dives populate the rest.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

try:
    import tomllib  # py311+
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore

ROOTS = {
    "gently": Path("/data/Projects/gently"),
    "gos-rm": Path("/data/Projects/GentlyOS-Rusted-Metal"),
    "atlas-bin": Path("/data/Projects/ATLAS/bin"),
}

SKIP_DIRS = {
    "target", "node_modules", ".git", ".venv", "result", "dist",
    ".nerfstudio.venv", "__pycache__",
}

ATLAS_OUT = Path("/data/Projects/ATLAS/crates_ssot.json")
CHAIN_DIR = Path("/data/Projects/ATLAS/.chain/census")


def crate_hash(root: str, rel: str, name: str, deps: list[str]) -> str:
    h = hashlib.sha1()
    h.update(root.encode())
    h.update(b"|")
    h.update(rel.encode())
    h.update(b"|")
    h.update(name.encode())
    h.update(b"|")
    h.update(",".join(sorted(deps)).encode())
    return h.hexdigest()[:16]


def find_cargo_tomls(root: Path, max_depth: int = 4) -> list[Path]:
    """Walk root finding Cargo.toml, skipping SKIP_DIRS and respecting depth."""
    out: list[Path] = []
    root = root.resolve()
    base_depth = len(root.parts)

    def walk(p: Path) -> None:
        depth = len(p.parts) - base_depth
        if depth > max_depth:
            return
        try:
            for child in p.iterdir():
                if child.is_dir():
                    if child.name in SKIP_DIRS:
                        continue
                    walk(child)
                elif child.name == "Cargo.toml":
                    out.append(child)
        except (PermissionError, OSError):
            pass

    walk(root)
    return out


def parse_cargo(path: Path) -> dict | None:
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except Exception as exc:
        return {"_parse_error": str(exc)}
    pkg = data.get("package")
    if not isinstance(pkg, dict):
        return None  # workspace root, not a crate
    name = pkg.get("name")
    if not name:
        return None
    deps = sorted({
        *data.get("dependencies", {}).keys(),
        *data.get("dev-dependencies", {}).keys(),
    })
    return {
        "name": name,
        "version": pkg.get("version", ""),
        "description": pkg.get("description", ""),
        "deps": deps,
    }


def domain_guess(name: str, rel: str) -> str:
    """Heuristic domain bucket from name prefix + path."""
    lower = name.lower()
    rl = rel.lower()
    for prefix in (
        "telos", "codie", "gently", "bb-", "metabolism", "crystal",
        "alexandria", "scope", "lasso", "trollz", "kitchen", "kernel",
        "mcp", "watchdog", "foam", "ml-", "telos-",
    ):
        if lower.startswith(prefix) or lower.startswith(prefix.rstrip("-") + "-"):
            return prefix.rstrip("-")
    if "/archive/" in rl:
        return "archive"
    if "/skills/" in rl:
        return "skills"
    if "/apps/" in rl:
        return "apps"
    if "/mcp/" in rl:
        return "mcp"
    return "misc"


def inventory_rust(root_label: str, root_path: Path) -> list[dict]:
    rows: list[dict] = []
    for ct in find_cargo_tomls(root_path):
        parsed = parse_cargo(ct)
        if not parsed:
            continue
        if "_parse_error" in parsed:
            continue
        rel = str(ct.parent.relative_to(root_path))
        h = crate_hash(root_label, rel, parsed["name"], parsed["deps"])
        rows.append({
            "crate_hash": h,
            "root": root_label,
            "path": rel,
            "abs_path": str(ct.parent),
            "name": parsed["name"],
            "version": parsed["version"],
            "domain": domain_guess(parsed["name"], rel),
            "status": "unread",
            "n_deps": len(parsed["deps"]),
            "raw_deps": parsed["deps"],
            "description_cargo": parsed["description"],
            "kind": "rust-crate",
        })
    return rows


def inventory_atlas_bin(root_path: Path) -> list[dict]:
    rows: list[dict] = []
    for child in sorted(root_path.iterdir()):
        if not child.is_file():
            continue
        if child.suffix in {".json", ".md"}:
            continue
        name = child.name
        h = crate_hash("atlas-bin", name, name, [])
        rows.append({
            "crate_hash": h,
            "root": "atlas-bin",
            "path": name,
            "abs_path": str(child),
            "name": name,
            "version": "",
            "domain": "atlas-bin",
            "status": "unread",
            "n_deps": 0,
            "raw_deps": [],
            "description_cargo": "",
            "kind": "atlas-bin-script",
        })
    return rows


def main() -> int:
    all_rows: list[dict] = []
    for label, path in ROOTS.items():
        if not path.exists():
            print(f"[L0] missing root: {label} {path}", file=sys.stderr)
            continue
        if label == "atlas-bin":
            rows = inventory_atlas_bin(path)
        else:
            rows = inventory_rust(label, path)
        print(f"[L0] {label}: {len(rows)} entries")
        all_rows.extend(rows)

    # Dedupe by hash (path + name + deps) — telos crates inside gently shouldn't double-count
    seen: dict[str, dict] = {}
    for r in all_rows:
        if r["crate_hash"] in seen:
            continue
        seen[r["crate_hash"]] = r
    rows_final = sorted(seen.values(), key=lambda r: (r["root"], r["domain"], r["name"]))

    CHAIN_DIR.mkdir(parents=True, exist_ok=True)

    payload = {
        "version": "crates_ssot_v0",
        "generated_at": __import__("datetime").datetime.utcnow().isoformat() + "Z",
        "total": len(rows_final),
        "by_root": dict(Counter(r["root"] for r in rows_final)),
        "by_domain": dict(Counter(r["domain"] for r in rows_final)),
        "by_kind": dict(Counter(r["kind"] for r in rows_final)),
        "rows": rows_final,
    }
    ATLAS_OUT.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"[L0] wrote {ATLAS_OUT} ({len(rows_final)} rows)")

    # Append a chain link recording the L0 event
    link = {
        "layer": "L0",
        "op": "inventory",
        "n_rows": len(rows_final),
        "by_root": payload["by_root"],
        "by_domain": payload["by_domain"],
        "ts": payload["generated_at"],
    }
    chain_file = CHAIN_DIR / "chain.jsonl"
    with chain_file.open("a") as f:
        f.write(json.dumps(link) + "\n")
    print(f"[L0] appended chain link → {chain_file}")

    # Summary to stdout
    print()
    print("=== SUMMARY ===")
    print(f"total entries:  {payload['total']}")
    print("by root:")
    for k, v in sorted(payload["by_root"].items(), key=lambda x: -x[1]):
        print(f"  {k:>12}: {v}")
    print("top domains:")
    for k, v in sorted(payload["by_domain"].items(), key=lambda x: -x[1])[:15]:
        print(f"  {k:>14}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
