"""chain_xml.py — render chain tokens as XML; queryable via xpath/symbol/scope.

Per spec: 'the shape should be xml referenceable so agents can have whole
logic queried'.

A token renders as:

<chain>
  <token seq="N" symbol="file_change" jurisdiction="0.066"
         code_output="..." session="..." agent_id="..."
         ts="..." steps="N" edits="N" change="N">
    <label weight="0.8">insurance-domain</label>
    <label weight="0.6">carrier-routing</label>
    <scores>
      <score key="jurisdiction" value="0.066"/>
    </scores>
    <callable_address>nixi://chain/file_change/seq/3</callable_address>
    <model_understanding>
      <model id="claude-main" scope="..." confidence="0.92"/>
    </model_understanding>
    <body>...</body>
  </token>
</chain>

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import fnmatch
import html
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterable

ATLAS = Path("/data/Projects/ATLAS")
sys.path.insert(0, str(ATLAS / "BACKEND/logic"))
from nixi_governor import chain, labels, model_understanding  # noqa: E402


def _esc(s: Any) -> str:
    return html.escape(str(s), quote=True)


def token_to_xml(seq: int) -> ET.Element:
    """Render one token from program.jsonl as an XML element."""
    # find token
    tok_path = chain.PROGRAM_JSONL
    if not tok_path.exists():
        raise FileNotFoundError(tok_path)
    target = None
    with tok_path.open("rb") as f:
        for line in f:
            t = chain.parse_token(line.decode("utf-8", errors="ignore"))
            if t and t.get("seq") == seq:
                target = t
                break
    if target is None:
        raise KeyError(f"no token with seq={seq}")

    el = ET.Element("token", {
        "seq": str(target["seq"]),
        "symbol": target["symbol"],
        "jurisdiction": str(target.get("jurisdiction_score", "?")),
        "code_output": _esc(target.get("code_output", "")),
        "session": _esc(target.get("session", "")),
        "agent_id": _esc(target.get("agent_id", "")),
        "ts": target.get("ts", ""),
        "steps": str(target.get("steps", 1)),
        "edits": str(target.get("edit_count", 1)),
        "change": str(target.get("change_magnitude", 1)),
        "parent_seq": str(target.get("parent_seq") or ""),
    })

    # labels
    label_rows = labels.labels_for(seq)
    if label_rows:
        labels_el = ET.SubElement(el, "labels")
        for r in label_rows:
            ET.SubElement(labels_el, "label", {
                "weight": str(r["weight"]),
                "source": r["source"],
            }).text = r["label_name"]

    # scores
    scores_el = ET.SubElement(el, "scores")
    ET.SubElement(scores_el, "score", {
        "key": "jurisdiction",
        "value": str(target.get("jurisdiction_score", "?")),
    })
    ET.SubElement(scores_el, "score", {
        "key": "decay_steps",
        "value": str(target.get("steps", 1)),
    })
    ET.SubElement(scores_el, "score", {
        "key": "decay_edits",
        "value": str(target.get("edit_count", 1)),
    })

    # callable address (semantic address via <|>)
    scope_hash = hash(target.get("code_output", "")) & 0xFFFFFFFF
    addr = f"nixi://chain/{target['symbol']}/seq/{target['seq']}/scope/{scope_hash:08x}"
    ET.SubElement(el, "callable_address").text = addr

    # model understanding for this scope
    code_out = target.get("code_output", "")
    if code_out:
        best = model_understanding.best_model_for_path(code_out)
        if best:
            mu_el = ET.SubElement(el, "model_understanding")
            ET.SubElement(mu_el, "model", {
                "id": best["model_id"],
                "scope": best["scope_pattern"],
                "confidence": str(best["confidence"]),
            })

    return el


def chain_to_xml(seqs: Iterable[int] | None = None,
                 output_file: Path | None = None) -> ET.ElementTree:
    """Render a chain of tokens (or all tokens) as an XML tree."""
    root = ET.Element("chain", {
        "xmlns": "nixi://chain/v1",
        "generated_at": chain._now(),
    })
    target_seqs = list(seqs) if seqs is not None else None
    seen = 0
    if chain.PROGRAM_JSONL.exists():
        with chain.PROGRAM_JSONL.open("rb") as f:
            for line in f:
                tok = chain.parse_token(line.decode("utf-8", errors="ignore"))
                if tok is None:
                    continue
                if target_seqs is not None and tok["seq"] not in target_seqs:
                    continue
                # render full token (which calls into labels/model_understanding)
                try:
                    sub = token_to_xml(tok["seq"])
                    # overwrite the existing element's children with our richer version
                    root.append(sub)
                    seen += 1
                except Exception:  # noqa: BLE001
                    pass
    if output_file:
        ET.ElementTree(root).write(str(output_file), encoding="utf-8", xml_declaration=True)
    return ET.ElementTree(root)


def query_tokens(symbol: str | None = None, code_output: str | None = None,
                 min_score: float = 0.0, label: str | None = None,
                 model_id: str | None = None) -> list[dict]:
    """Query the live chain. Returns matching token dicts."""
    out: list[dict] = []
    tokens = chain.tail(n=1000)
    for t in tokens:
        if symbol and t.get("symbol") != symbol:
            continue
        if code_output and not fnmatch.fnmatch(t.get("code_output", ""), f"*{code_output}*"):
            continue
        if min_score and t.get("jurisdiction_score", 0) < min_score:
            continue
        if label:
            token_labels = labels.labels_for(t["seq"])
            label_names = [r["label_name"] for r in token_labels]
            if label not in label_names:
                continue
        if model_id:
            mu = model_understanding.best_model_for_path(t.get("code_output", ""))
            if mu is None or mu["model_id"] != model_id:
                continue
        out.append(t)
    return out


def resolve_callable_address(address: str) -> dict | None:
    """Resolve nixi://chain/<symbol>/seq/<N>/scope/<hash> back to a token."""
    m = re.match(r"^nixi://chain/([^/]+)/seq/(\d+)/scope/([0-9a-f]+)$", address)
    if not m:
        return None
    seq = int(m.group(2))
    return chain.tail(n=500) and next((t for t in chain.tail(n=500) if t["seq"] == seq), None)


def render_token_xml(seq: int) -> str:
    el = token_to_xml(seq)
    ET.indent(el, space="  ")
    return ET.tostring(el, encoding="unicode")