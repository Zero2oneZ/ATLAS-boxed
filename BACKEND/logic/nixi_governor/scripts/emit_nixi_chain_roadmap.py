#!/data/Projects/ATLAS/.venv/bin/python3
"""emit_nixi_chain_roadmap.py — push the nixi CHAIN primitive to DCC.

Per the latest spec (verbatim):
  - "nixi makes thise />-<1>-<2>-<3>-{/ puts symbols in these and links
    code output and time stamp and the amount of change / the jurisdiction
    something operated in each frontend is a value .99"
  - "the operations every edit are divided by the amount of change they made
    aging that score and the amount of steps the hit that jurisdiction so
    more steps more edits that loop cycle or and effort weight the design
    pattern for future stuff because it will collect over time and can be
    updated by cold code from this process"

This is the agent_tui chain format (`─<>─<|>─<>─<>─<>-{`). nixi governor
becomes the collector + scorer + pattern-store for it.

USAGE:
  BACKEND/logic/nixi_governor/scripts/emit_nixi_chain_roadmap.py

Owner: Tom Lee (Zero2oneZ) · IP Confidential
"""
from __future__ import annotations
import json, os, subprocess, sys
from datetime import datetime, timezone

DCC = "/data/Projects/ATLAS/bin/dcc"
ENV = {**os.environ, "DCC_AGENT": "nixi_chain_builder"}
NOW = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


ITEMS = [
    # ──── A. CHAIN token format (the program primitive) ────
    ("checkpoint", "chain/format_defined", {
        "status": "done", "who": "nixi_chain_builder",
        "what": "CHAIN token format defined — `─<>─<|>─<>─<>─<>-{` is the runtime trace",
        "why": "per the diagram + spec: each token = symbol + code output link + timestamp + change magnitude + jurisdiction score",
        "where_loc": "BACKEND/logic/nixi_governor/chain.py",
        "when_iso": NOW,
        "token_glyphs": {
            "─<>─": "chain segment (portable thought-chunk)",
            "<|>": "symbol lane — file_change | fork | label | prompt | agent | task | context | confusion | synthesis | agreement | response | user | defcon",
            "─{": "block boundary (end of a chain)",
            "<#>": "editable block marker (agents can append/branch)",
            "<%N>": "defcon-level system notification (1=info, 9=critical)",
            "<3><2><1><|>": "collapsed inference pass",
        },
        "schema": {
            "seq": "int — sequence number (monotonic)",
            "ts": "iso8601 — when",
            "symbol": "string — one of the symbol-lanes",
            "code_output": "string — what the edit produced (file path, function name, error msg, etc.)",
            "change_magnitude": "float — lines/scopes touched",
            "jurisdiction_score": "float — max 0.99 (never 1.0)",
            "session": "string — agent session id",
            "agent_id": "string — who did the edit",
            "parent_seq": "int | null — for branch/fork tokens",
        },
    }),

    # ──── B. Token emitter — every edit becomes a token ────
    ("intent", "chain/token_emitter", {
        "status": "pending", "who": "nixi_chain_builder",
        "what": "Chain token emitter — wraps every file edit + agent reply + bin invocation as a token",
        "why": "per spec: 'puts symbols in these and links code output and time stamp and the amount of change'",
        "where_loc": "BACKEND/logic/nixi_governor/chain.py → bin/chain_emit",
        "when_iso": NOW,
        "plan_steps": [
            "1. bin/chain_emit --symbol=file_change --code-output=<path> --change=<lines>",
            "2. appends to stores/chain/program.jsonl (append-only)",
            "3. emits DCC kind=chain_token claim with the token body",
            "4. nixi tick reads these and computes jurisdiction + decay",
        ],
    }),

    # ──── C. Jurisdiction scorer (max .99) + decay ────
    ("intent", "chain/jurisdiction_scorer", {
        "status": "pending", "who": "nixi_chain_builder",
        "what": "Jurisdiction scorer — value ≤ 0.99, decayed by steps × edits × change magnitude",
        "why": "per spec: 'the jurisdiction something operated in each frontend is a value .99 the operations every edit are divided by the amount of change they made aging that score and the amount of steps'",
        "where_loc": "BACKEND/logic/nixi_governor/jurisdiction.py",
        "when_iso": NOW,
        "formula": "jurisdiction = 0.99 / (1 + steps * edit_count * change_magnitude)",
        "decay_curve": [
            "1 step, 1 edit, 1 line change → 0.99 / 2 = 0.495",
            "5 steps, 5 edits, 100 lines → 0.99 / (1 + 5*5*100) = 0.99 / 2501 ≈ 0.0004",
            "as loops grow, jurisdiction → 0 (older patterns naturally fade)",
        ],
    }),

    # ──── D. Design pattern collection (the long-term memory) ────
    ("intent", "chain/design_pattern_store", {
        "status": "pending", "who": "nixi_chain_builder",
        "what": "Design pattern store — collects successful CHAIN sequences as reusable patterns",
        "why": "per spec: 'the design pattern for future stuff because it will collect over time and can be updated by cold code from this process'",
        "where_loc": "BACKEND/logic/nixi_governor/patterns.py → stores/nixi_patterns.sqlite",
        "when_iso": NOW,
        "schema": {
            "patterns": "(id, name, jurisdiction_score, step_count, edit_count, total_change, last_seen_at, body_json)",
            "pattern_uses": "(pattern_id, session_id, ts, outcome)",
            "cold_code_refs": "(pattern_id, file_path, line_no, language)",
        },
        "promotion_rule": (
            "pattern promoted from chain_tokens → design_pattern when "
            "(a) it has been seen N times (N=3 default) and "
            "(b) its jurisdiction_score > 0.5 and "
            "(c) it has at least one cold_code_ref (a real file+line where the pattern lives)."
        ),
        "cold_code_update": (
            "POST /api/nixi/patterns/{id}/cold-code → updates the file:line, "
            "emits kind=pattern_update claim, nixi re-derives the pattern from "
            "the new code path"
        ),
    }),

    # ──── E. UI surface — the agent_tui.html extension for nixi ────
    ("intent", "chain/ui_integration", {
        "status": "pending", "who": "nixi_chain_builder",
        "what": "agent_tui.html — show live chain + jurisdiction decay + design patterns",
        "why": "operators see the runtime trace as it happens; see jurisdiction fade over time",
        "where_loc": "FRONTEND/navigator/agent_tui.html (extend the existing agent_tui)",
        "when_iso": NOW,
        "ui_widgets": [
            "live chain lane — recent 50 tokens streaming in",
            "jurisdiction heatmap — color-coded by score (green ≥ 0.7, yellow ≥ 0.3, red < 0.3)",
            "design patterns panel — promoted patterns sorted by score",
            "edit indicator — clicking a token shows the code-output diff",
        ],
    }),

    # ──── F. Connection to nixi_governor tick loop ────
    ("intent", "chain/nixi_tick_integration", {
        "status": "pending", "who": "nixi_chain_builder",
        "what": "nixi governor tick loop reads new chain tokens + recomputes patterns every cycle",
        "why": "the governor collects the tokens as they're emitted; designs the long-term memory automatically",
        "where_loc": "BACKEND/logic/nixi_governor/server.py — extend tick() to read kind=chain_token",
        "when_iso": NOW,
        "tick_addition": [
            "8. SELECT * FROM dcc.claims WHERE kind='chain_token' AND ts > last_seen_ts",
            "9. for each token → score jurisdiction + append to design_pattern candidate",
            "10. for each candidate that meets promotion_rule → promote to design_pattern",
            "11. emit kind=governance claim with chain stats (new_tokens, promoted_patterns, total_patterns)",
        ],
    }),

    # ──── G. Cold code from process ────
    ("intent", "chain/cold_code_loop", {
        "status": "pending", "who": "nixi_chain_builder",
        "what": "Cold code update loop — nixi re-derives patterns from source-of-truth files",
        "why": "per spec: 'can be updated by cold code from this process' — when a source file changes, patterns refresh from it",
        "where_loc": "BACKEND/logic/nixi_governor/cold_code.py",
        "when_iso": NOW,
        "plan_steps": [
            "on file modify (inotify) → parse file → find pattern hot-spots → update pattern.body",
            "emit kind=pattern_update claim with diff",
            "agent_tui shows the pattern refreshing in real time",
        ],
    }),
]


def emit(kind, scope, body):
    r = subprocess.run(
        [DCC, "claim", kind, scope, json.dumps(body)],
        capture_output=True, text=True, env=ENV, timeout=30,
    )
    ok = r.returncode == 0
    last = (r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "") or r.stderr.strip()
    return ok, last[:90]


def main():
    subprocess.run(
        [DCC, "register", "nixi_chain_builder", "system",
         "nixi chain — runtime trace + jurisdiction scorer + design pattern collector"],
        capture_output=True, text=True, env=ENV, timeout=30,
    )
    done = 0
    fail = 0
    for kind, scope, body in ITEMS:
        ok, last = emit(kind, scope, body)
        print(f"  {'OK' if ok else 'XX'}  {kind:11s} {scope:50s} {last}")
        if ok: done += 1
        else: fail += 1
    print(f"\n{'-' * 78}\n{ITEMS[0][0]} claims: {done} ok, {fail} failed (of {len(ITEMS)} items)")
    print(f"viewable via: bin/dcc claims nixi_chain_builder")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())