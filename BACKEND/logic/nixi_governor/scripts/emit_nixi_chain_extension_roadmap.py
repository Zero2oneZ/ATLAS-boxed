#!/data/Projects/ATLAS/.venv/bin/python3
"""emit_nixi_chain_extension_roadmap.py — XML-referenceable chain +
semantic callable address inside <|> + model-understanding map.

Per the latest spec (verbatim):
  - "the shape should be xml referenceable so agents can have whole
    logic queried"
  - "nixi must add those labels cores in the cl<> which is the
    semantic callable address as well"
  - "as a map of a models understood over time"

USAGE:
  BACKEND/logic/nixi_governor/scripts/emit_nixi_chain_extension_roadmap.py

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations
import json, os, subprocess, sys
from datetime import datetime, timezone

DCC = "/data/Projects/ATLAS/bin/dcc"
ENV = {**os.environ, "DCC_AGENT": "nixi_chain_builder"}
NOW = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


ITEMS = [
    # ──── A. Token-as-XML — referenceable shape ────
    ("checkpoint", "chain/xml_shape_defined", {
        "status": "done", "who": "nixi_chain_builder",
        "what": "Token shape is XML — every chain token renders as a queryable <token> element",
        "why": "per spec: 'the shape should be xml referenceable so agents can have whole logic queried'",
        "where_loc": "BACKEND/logic/nixi_governor/chain.py → stores/chain/program.xml + program.jsonl",
        "when_iso": NOW,
        "xml_schema": """<chain>
  <token seq="N" symbol="file_change" jurisdiction="0.066"
         code_output="BACKEND/logic/lennox/server.py"
         session="cc-3" agent_id="nixi_governor"
         ts="2026-07-28T00:07:51Z"
         steps="1" edits="2" change="42">
    <label weight="0.8">insurance-domain</label>
    <label weight="0.6">carrier-routing</label>
    <scores>
      <score key="jurisdiction" value="0.066"/>
      <score key="decay_steps" value="3"/>
      <score key="decay_edits" value="13"/>
    </scores>
    <body>...</body>
    <pattern_ref>file_change@BACKEND/logic/lennox/server.py</pattern_ref>
    <callable_address>nixi://chain/file_change/seq/3</callable_address>
    <model_understanding>
      <model id="claude-main"  scope="lennox/**" confidence="0.92" last_seen="..."/>
      <model id="mm-tick"      scope="lennox/**" confidence="0.74" last_seen="..."/>
      <model id="qwen3.5:0.8b" scope="lennox/**" confidence="0.21" last_seen="..."/>
    </model_understanding>
  </token>
</chain>""",
        "query_examples": [
            "xpath //token[@symbol='file_change' and @code_output='lennox/server.py']",
            "xpath //label[text()='insurance-domain']/parent::token",
            "xpath //token[@jurisdiction>'0.05']",
            "xpath //token/callable_address[contains(text(), 'nixi://')]",
        ],
    }),

    # ──── B. Labels inside <|> — semantic callable address ────
    ("intent", "chain/semantic_callable_address", {
        "status": "pending", "who": "nixi_chain_builder",
        "what": "<|> carries labels + scores + code_output — semantic callable address",
        "why": "per spec: 'nixi must add those labels cores in the cl<> which is the semantic callable address as well'",
        "where_loc": "BACKEND/logic/nixi_governor/chain.py → label_table + callable_address generation",
        "when_iso": NOW,
        "address_form": (
            "nixi://chain/<symbol>/<code_output_hash[:12]>/seq/<seq>"
            "  → resolves to the full <token>...</token>"
        ),
        "label_source": [
            "from LLM on-chain (ollama qwen3.5:0.8b labels each token on emit)",
            "from rule-based extractors (regex on code_output → domain, layer, hub)",
            "from agent-supplied labels (via bin/chain_emit --label=foo --label-weight=0.9)",
        ],
        "label_format": "<label weight='0.8'>insurance-domain</label>",
        "score_format": "<score key='jurisdiction' value='0.066'/>",
    }),

    # ──── C. Label table + label scorer ────
    ("intent", "chain/label_table", {
        "status": "pending", "who": "nixi_chain_builder",
        "what": "Label table — labels applied to scopes, with aggregate confidence + decay",
        "why": "design-pattern collection needs labels to find reusable axes",
        "where_loc": "BACKEND/logic/nixi_governor/labels.py → stores/nixi_labels.sqlite",
        "when_iso": NOW,
        "schema": {
            "labels": "(name TEXT PRIMARY KEY, total_count INTEGER DEFAULT 0, mean_confidence REAL DEFAULT 0, last_seen_at TEXT)",
            "label_applications": "(label_name TEXT, token_seq INTEGER, weight REAL, source TEXT, applied_at TEXT, PRIMARY KEY(label_name, token_seq))",
        },
    }),

    # ──── D. Model-understanding map ────
    ("intent", "chain/model_understanding_map", {
        "status": "pending", "who": "nixi_chain_builder",
        "what": "Model understanding map — which model understands which scope, decays over time",
        "why": "per spec: 'as a map of a models understood over time' — 'mm-tick understands lennox/** at 0.74, claude-main understands nixstream/** at 0.92' etc.",
        "where_loc": "BACKEND/logic/nixi_governor/model_understanding.py → stores/nixi_models.sqlite",
        "when_iso": NOW,
        "schema": {
            "model_scopes": "(model_id TEXT, scope_pattern TEXT, confidence REAL DEFAULT 0, last_seen_at TEXT, observations INTEGER DEFAULT 0, decay_rate REAL DEFAULT 0.05, PRIMARY KEY(model_id, scope_pattern))",
        },
        "update_rule": (
            "every token emit updates the row for (agent_id, code_output's scope): "
            "if observation was successful (chain token used by another agent, "
            "or DCC reconciler advanced) → confidence += 0.05; "
            "if token was rejected (reconciler chose other side) → confidence -= 0.10; "
            "decay_rate applied daily."
        ),
        "nixi_uses": (
            "when a user query arrives, nixi ranks scopes by confidence across "
            "all models and routes to the best-fit agent or pulls the highest-"
            "confidence pattern from the model_understanding map."
        ),
    }),

    # ──── E. bin/chain_query — XML query CLI ────
    ("intent", "chain/query_cli", {
        "status": "pending", "who": "nixi_chain_builder",
        "what": "bin/chain_query — xpath-style query over the live token store",
        "why": "agents need a standard way to query whole logic without writing python",
        "where_loc": "bin/chain_query",
        "when_iso": NOW,
        "examples": [
            "bin/chain_query --symbol=file_change --code-output=lennox/server.py",
            "bin/chain_query --label=insurance-domain --min-score=0.5",
            "bin/chain_query --model=claude-main --scope=lennox/**",
            "bin/chain_query --callable-address=nixi://chain/file_change/seq/3",
        ],
        "output_formats": ["xml (raw)", "json (parsed)", "summary (counts only)"],
    }),

    # ──── F. nixi tick integration for labels + model map ────
    ("intent", "chain/nixi_tick_integration_extended", {
        "status": "pending", "who": "nixi_chain_builder",
        "what": "nixi governor tick loop extends to read labels + update model_understanding map",
        "why": "labels + model map are the long-term memory; nixi maintains them automatically",
        "where_loc": "BACKEND/logic/nixi_governor/server.py",
        "when_iso": NOW,
        "tick_addition": [
            "12. SELECT * FROM chain_tokens since last tick → score + label each one",
            "13. UPDATE model_scopes for (agent_id, scope) based on token outcome",
            "14. SELECT top-N model_scopes where confidence > 0.7 → emit kind=model_understanding claim",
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
         "nixi chain — runtime trace + jurisdiction + design patterns + labels + model understanding map"],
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
    print(f"viewable via: bin/dcc claims nixi_chain_builder | grep 'chain/'")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())