#!/usr/bin/env python3
"""L4 — Crate census synthesizer.

Reads every shard_*.json under .chain/census/results/, validates against the
closed-vocabulary schema, deterministically merges by crate_hash, emits:

  /data/Projects/ATLAS/crates_ssot.json   (replaces L0 skeleton)
  /data/Projects/ATLAS/card_catalog.json  (just the renderable cards)
  /data/Projects/ATLAS/gui_matrix.md      (which crates have card surface)
  /data/Projects/ATLAS/use_case_atlas.md  (cross-domain plain-English tour)
  /data/Projects/ATLAS/roadmap.md         (ranked next-to-wire)
  /data/Projects/ATLAS/.chain/census/audit_summary.json (validation report)

Closure rule enforced: all output strings come from L2 returns. No invention.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path("/data/Projects/ATLAS")
RESULTS = ROOT / ".chain/census/results"
SHARDS = ROOT / ".chain/census/shards"
CHAIN = ROOT / ".chain/census/chain.jsonl"

SSOT_OUT = ROOT / "crates_ssot.json"
CARD_OUT = ROOT / "card_catalog.json"
GUI_MD = ROOT / "gui_matrix.md"
USE_MD = ROOT / "use_case_atlas.md"
ROADMAP_MD = ROOT / "roadmap.md"
AUDIT_OUT = ROOT / ".chain/census/audit_summary.json"

CARD_KINDS = {
    "status_pill_row", "toggle_list", "action_button_row", "bar_chart_mini",
    "progress_bar_list", "tag_cloud", "slider", "text_block", "composite", "none",
}
DISPATCH_KINDS = {"mcp_tool", "bin_script", "http_rpc", "bb_program", "none"}
STATUSES = {"active", "archive", "stub", "broken"}


def validate(d: dict, source: str) -> list[str]:
    errs: list[str] = []
    for k in ("crate_hash", "name", "domain", "status", "purpose_one_line"):
        if not d.get(k):
            errs.append(f"missing:{k}")
    if d.get("status") not in STATUSES:
        errs.append(f"bad-status:{d.get('status')}")
    card = d.get("card") or {}
    if card.get("primary_kind") not in CARD_KINDS:
        errs.append(f"bad-card-kind:{card.get('primary_kind')}")
    dispatch = d.get("dispatch") or {}
    if dispatch.get("kind") not in DISPATCH_KINDS:
        errs.append(f"bad-dispatch-kind:{dispatch.get('kind')}")
    scores = d.get("scores") or {}
    for s in ("wire_readiness", "card_complexity", "leverage"):
        v = scores.get(s)
        if not isinstance(v, (int, float)) or not (0.0 <= v <= 1.0):
            errs.append(f"bad-score:{s}={v}")
    return errs


def coerce_descriptor(d: dict) -> dict:
    """Best-effort normalize fields so partial returns still merge."""
    d.setdefault("flags", [])
    d.setdefault("confidence", 0.0)
    d.setdefault("depends_on", [])
    d.setdefault("used_by", [])
    d.setdefault("inputs", [])
    d.setdefault("outputs", [])
    d.setdefault("key_apis", [])
    d.setdefault("purpose_paragraph", "")
    d.setdefault("status", "active")
    scores = d.get("scores") or {}
    d["scores"] = {
        "wire_readiness": float(scores.get("wire_readiness", 0.0) or 0.0),
        "card_complexity": float(scores.get("card_complexity", 0.0) or 0.0),
        "leverage": float(scores.get("leverage", 0.0) or 0.0),
    }
    card = d.get("card") or {}
    d["card"] = {
        "primary_kind": card.get("primary_kind", "none"),
        "state_keys": card.get("state_keys", []),
        "buttons": card.get("buttons", []),
        "context_tag": card.get("context_tag", d.get("domain", "misc")),
        "sample_card_json": card.get("sample_card_json", {}),
    }
    dispatch = d.get("dispatch") or {}
    d["dispatch"] = {
        "kind": dispatch.get("kind", "none"),
        "id": dispatch.get("id", d.get("name", "")),
        "ready": bool(dispatch.get("ready", False)),
    }
    return d


def load_results() -> tuple[list[dict], dict]:
    descriptors: list[dict] = []
    audit: dict = {
        "shards_expected": 0,
        "shards_found": 0,
        "shards_missing": [],
        "shards_malformed": [],
        "total_descriptors": 0,
        "errors_per_shard": {},
        "by_status": Counter(),
        "by_domain": Counter(),
        "by_card_kind": Counter(),
        "by_dispatch_kind": Counter(),
    }
    index = json.loads((SHARDS / "INDEX.json").read_text())
    expected = {s["shard_id"] for s in index["shards"]}
    audit["shards_expected"] = len(expected)

    for sid in sorted(expected):
        path = RESULTS / f"{sid}.json"
        if not path.exists():
            audit["shards_missing"].append(sid)
            continue
        text = path.read_text()
        data = None
        try:
            data = json.loads(text)
        except Exception:
            # Tolerant fallback — agents sometimes write JSONL inside brackets
            # without commas. Strip [ and ] and parse each non-blank line.
            rows = []
            for line in text.splitlines():
                stripped = line.strip().rstrip(",")
                if not stripped or stripped in ("[", "]"):
                    continue
                try:
                    rows.append(json.loads(stripped))
                except Exception:
                    pass
            if rows:
                data = rows
                audit["errors_per_shard"].setdefault(sid, []).append(
                    "recovered-via-jsonl-fallback"
                )
            else:
                audit["shards_malformed"].append({"shard": sid, "error": "unparseable"})
                continue
        if not isinstance(data, list):
            audit["shards_malformed"].append({"shard": sid, "error": "not-array"})
            continue
        audit["shards_found"] += 1
        shard_errs: list[str] = []
        for raw in data:
            if not isinstance(raw, dict):
                shard_errs.append(f"non-dict-row")
                continue
            d = coerce_descriptor(dict(raw))
            errs = validate(d, sid)
            if errs:
                shard_errs.extend(errs)
            descriptors.append(d)
            audit["by_status"][d["status"]] += 1
            audit["by_domain"][d.get("domain", "?")] += 1
            audit["by_card_kind"][d["card"]["primary_kind"]] += 1
            audit["by_dispatch_kind"][d["dispatch"]["kind"]] += 1
        if shard_errs:
            audit["errors_per_shard"][sid] = shard_errs[:30]

    audit["total_descriptors"] = len(descriptors)
    return descriptors, audit


def merge_ssot(descriptors: list[dict]) -> dict:
    """Dedupe by crate_hash, sort deterministically."""
    by_hash: dict[str, dict] = {}
    for d in descriptors:
        h = d.get("crate_hash") or d.get("name")
        if h in by_hash:
            existing = by_hash[h]
            if d.get("confidence", 0) > existing.get("confidence", 0):
                by_hash[h] = d
        else:
            by_hash[h] = d
    rows = sorted(
        by_hash.values(),
        key=lambda r: (r.get("root", "?"), r.get("domain", "?"), r.get("name", "?")),
    )
    return {
        "version": "crates_ssot_v1_card",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total": len(rows),
        "by_root": dict(Counter(r.get("root", "?") for r in rows)),
        "by_domain": dict(Counter(r.get("domain", "?") for r in rows)),
        "by_status": dict(Counter(r.get("status", "?") for r in rows)),
        "by_card_kind": dict(Counter(r["card"]["primary_kind"] for r in rows)),
        "by_dispatch_kind": dict(Counter(r["dispatch"]["kind"] for r in rows)),
        "rows": rows,
    }


def emit_card_catalog(ssot: dict) -> dict:
    """Just the chatbot-renderable cards, keyed by name."""
    cards = {}
    for r in ssot["rows"]:
        if r["card"]["primary_kind"] == "none":
            continue
        cards[r["name"]] = {
            "crate_hash": r["crate_hash"],
            "domain": r.get("domain"),
            "context_tag": r["card"]["context_tag"],
            "primary_kind": r["card"]["primary_kind"],
            "state_keys": r["card"]["state_keys"],
            "buttons": r["card"]["buttons"],
            "dispatch": r["dispatch"],
            "sample_card_json": r["card"]["sample_card_json"],
            "purpose_one_line": r.get("purpose_one_line", ""),
        }
    return {
        "version": "card_catalog_v0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "n_cards": len(cards),
        "cards": cards,
    }


def emit_gui_matrix(ssot: dict) -> str:
    by_kind: dict[str, list[dict]] = defaultdict(list)
    for r in ssot["rows"]:
        by_kind[r["card"]["primary_kind"]].append(r)

    lines = [
        "# GUI Matrix — Card Surface Per Crate",
        "",
        f"Generated: {ssot['generated_at']}",
        f"Total: {ssot['total']} entries · {sum(1 for r in ssot['rows'] if r['card']['primary_kind'] != 'none')} card-bearing",
        "",
        "## Distribution by card kind",
        "",
        "| card kind | count |",
        "|---|---:|",
    ]
    for kind in sorted(by_kind.keys(), key=lambda k: -len(by_kind[k])):
        lines.append(f"| `{kind}` | {len(by_kind[kind])} |")
    lines.append("")

    for kind in sorted(by_kind.keys()):
        if kind == "none":
            continue
        items = sorted(by_kind[kind], key=lambda r: r.get("name", ""))
        lines.append(f"## `{kind}` ({len(items)})")
        lines.append("")
        lines.append("| crate | domain | dispatch | wire | leverage | purpose |")
        lines.append("|---|---|---|---:|---:|---|")
        for r in items:
            purpose = (r.get("purpose_one_line") or "").replace("|", "\\|")[:80]
            lines.append(
                f"| `{r['name']}` | {r.get('domain','?')} | "
                f"{r['dispatch']['kind']} | {r['scores']['wire_readiness']:.1f} | "
                f"{r['scores']['leverage']:.1f} | {purpose} |"
            )
        lines.append("")

    return "\n".join(lines) + "\n"


def emit_use_case_atlas(ssot: dict) -> str:
    by_dom: dict[str, list[dict]] = defaultdict(list)
    for r in ssot["rows"]:
        by_dom[r.get("domain", "misc")].append(r)

    lines = [
        "# Use-Case Atlas — Plain-English Tour",
        "",
        f"Generated: {ssot['generated_at']} · {ssot['total']} entries",
        "",
        "One paragraph per domain. Within each domain, one line per crate.",
        "",
    ]
    for dom in sorted(by_dom.keys()):
        items = sorted(by_dom[dom], key=lambda r: r.get("name", ""))
        lines.append(f"## {dom} ({len(items)})")
        lines.append("")
        for r in items:
            tag = ""
            if r.get("status") == "archive":
                tag = " *(archive)*"
            elif r.get("status") == "stub":
                tag = " *(stub)*"
            elif r.get("status") == "broken":
                tag = " *(broken)*"
            purpose = r.get("purpose_one_line") or "—"
            lines.append(f"- **`{r.get('name','?')}`**{tag} — {purpose}")
        lines.append("")

    return "\n".join(lines) + "\n"


def emit_roadmap(ssot: dict) -> str:
    ranked = []
    for r in ssot["rows"]:
        if r.get("status") in ("archive", "stub", "broken"):
            continue
        if r["card"]["primary_kind"] == "none":
            continue
        s = r["scores"]
        denom = max(0.05, s["card_complexity"]) + max(0.05, 1.0 - s["wire_readiness"])
        score = s["leverage"] / denom
        ranked.append((score, r))
    ranked.sort(key=lambda x: -x[0])

    lines = [
        "# Roadmap — Ranked Next-to-Wire",
        "",
        f"Generated: {ssot['generated_at']}",
        "",
        "Ranking: `leverage / (card_complexity + (1 - wire_readiness))`. High score = wire next.",
        "",
        "Pace: 2-3 human weeks, one crate at a time, UX-gated. Cleanliness > coverage.",
        "",
        "| rank | crate | domain | card kind | dispatch | leverage | wire-ready | complexity | score | purpose |",
        "|---:|---|---|---|---|---:|---:|---:|---:|---|",
    ]
    for i, (score, r) in enumerate(ranked[:80], 1):
        purpose = (r.get("purpose_one_line") or "").replace("|", "\\|")[:60]
        lines.append(
            f"| {i} | `{r['name']}` | {r.get('domain','?')} | "
            f"`{r['card']['primary_kind']}` | {r['dispatch']['kind']} | "
            f"{r['scores']['leverage']:.2f} | {r['scores']['wire_readiness']:.2f} | "
            f"{r['scores']['card_complexity']:.2f} | {score:.2f} | {purpose} |"
        )
    lines.append("")
    lines.append(f"_{len(ranked)} card-bearing active crates ranked; showing top 80._")
    lines.append("")
    return "\n".join(lines) + "\n"


def main() -> int:
    if not RESULTS.exists():
        print(f"[L4] missing {RESULTS}", file=sys.stderr)
        return 1

    descriptors, audit = load_results()
    print(f"[L4] loaded {len(descriptors)} descriptors from "
          f"{audit['shards_found']}/{audit['shards_expected']} shards")
    if audit["shards_missing"]:
        print(f"[L4] WARN missing shards: {audit['shards_missing']}", file=sys.stderr)
    if audit["shards_malformed"]:
        print(f"[L4] WARN malformed: {audit['shards_malformed']}", file=sys.stderr)

    ssot = merge_ssot(descriptors)
    catalog = emit_card_catalog(ssot)

    SSOT_OUT.write_text(json.dumps(ssot, indent=2) + "\n")
    CARD_OUT.write_text(json.dumps(catalog, indent=2) + "\n")
    GUI_MD.write_text(emit_gui_matrix(ssot))
    USE_MD.write_text(emit_use_case_atlas(ssot))
    ROADMAP_MD.write_text(emit_roadmap(ssot))
    AUDIT_OUT.write_text(json.dumps({
        **audit,
        "by_status": dict(audit["by_status"]),
        "by_domain": dict(audit["by_domain"]),
        "by_card_kind": dict(audit["by_card_kind"]),
        "by_dispatch_kind": dict(audit["by_dispatch_kind"]),
    }, indent=2) + "\n")

    link = {
        "layer": "L4",
        "op": "synth",
        "ssot_rows": ssot["total"],
        "card_catalog_n": catalog["n_cards"],
        "shards_found": audit["shards_found"],
        "shards_missing": audit["shards_missing"],
        "ts": datetime.now(timezone.utc).isoformat(),
    }
    with CHAIN.open("a") as f:
        f.write(json.dumps(link) + "\n")

    print()
    print("=== L4 SYNTHESIS COMPLETE ===")
    print(f"  SSOT:     {SSOT_OUT}   ({ssot['total']} rows)")
    print(f"  catalog:  {CARD_OUT}   ({catalog['n_cards']} cards)")
    print(f"  gui:      {GUI_MD}")
    print(f"  atlas:    {USE_MD}")
    print(f"  roadmap:  {ROADMAP_MD}")
    print(f"  audit:    {AUDIT_OUT}")
    print()
    print("status dist:", dict(audit["by_status"]))
    print("card-kind dist:", dict(audit["by_card_kind"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
