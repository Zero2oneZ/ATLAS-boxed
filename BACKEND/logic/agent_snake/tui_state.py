"""Build the recursive ASCII master-plan state for agent_tui.

Combines:
  - DCC agents, claims, messages, conflicts
  - Identity manifests from stores/agent_identities/
  - mm identity blocks from MASTERMIND/blocks/
  - orchestrator_loop status
  - editable <#> scratch blocks from stores/agent_tui_blocks.json

Emits a tree that mirrors the user's diagram:
  <CHAT>
    /   <SESSION>|<SESSION>  \\
  <claude><PROMPT><AGREEMENT><RESPONSE><USER>
       \\    <TASK>    /
     <TASK><CONTEXT><PROMPT>
  <CONFUSION>>=?=<<SYNTHESIS>
              []
               |
               |----[FORK]
               |
  <CLAUDE><LABEL><<>-<|>-<>-<>-<>-{
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from store import get_tree as get_identity_tree, AgentNode

try:
    from .dcc_bridge import snapshot, claims_for_scope as dcc_claims_for_scope, post_claim as dcc_post_claim
except ImportError:
    from dcc_bridge import snapshot, claims_for_scope as dcc_claims_for_scope, post_claim as dcc_post_claim

ATLAS = Path("/data/Projects/ATLAS")
TUI_BLOCKS = ATLAS / "stores" / "agent_tui_blocks.json"
TUI_PROGRAM = ATLAS / "stores" / "agent_tui_program.jsonl"


@dataclass
class TUINode:
    id: str
    label: str
    kind: str = "node"          # chat, session, claude, task, confusion, fork, agent, defcon, block, out
    status: str = "draft"       # active, claimed, draft, conflict, sealed, defcon
    scope: str = ""
    role: str = ""
    model: str = ""
    parent: str | None = None
    children: list[str] = field(default_factory=list)
    text: list[str] = field(default_factory=list)   # for <#> blocks
    defcon: int = 0             # 0-9, 0 = none
    value: int = 0              # inference density / downstream count
    color: str = "dim"          # green, red, yellow, blue, dim
    row_hint: int = 0
    col_hint: int = 0


def _load_tui_blocks() -> dict[str, dict[str, Any]]:
    if not TUI_BLOCKS.exists():
        return {}
    try:
        return json.loads(TUI_BLOCKS.read_text())
    except Exception:
        return {}


def _load_program() -> list[dict[str, Any]]:
    out = []
    if not TUI_PROGRAM.exists():
        return out
    try:
        for line in TUI_PROGRAM.read_text().splitlines():
            if line.strip():
                out.append(json.loads(line))
    except Exception:
        pass
    return out


def _load_dcc_state() -> dict[str, Any]:
    """Try to read live DCC state; fall back to offline."""
    try:
        data = snapshot()
        if data.get("online"):
            return data
    except Exception:
        pass
    return {"online": False, "active_agents": [], "open_conflict_list": [], "messages": []}


def build_master_plan(use_demo: bool = False) -> dict[str, TUINode]:
    """Build the full recursive ASCII tree."""
    blocks = _load_tui_blocks()
    program = _load_program()

    nodes: dict[str, TUINode] = {}

    # Root: <CHAT>
    nodes["chat"] = TUINode(id="chat", label="CHAT", kind="chat", status="active", color="green",
                            children=["session", "claude-main"])

    # <SESSION>|<SESSION>
    nodes["session"] = TUINode(id="session", label="SESSION", kind="session", status="active",
                               children=["user-session", "claude-session"])
    nodes["user-session"] = TUINode(id="user-session", label="USER", kind="session", status="active")
    nodes["claude-session"] = TUINode(id="claude-session", label="CLAUDE", kind="session", status="active")

    # Agent identity tree from existing infrastructure
    id_nodes, id_root = get_identity_tree(use_demo or bool(os.environ.get("AGENT_TUI_DEMO")))
    nodes["claude-main"] = TUINode(
        id="claude-main", label="CLAUDE-MAIN", kind="claude", status="active",
        scope=id_root.scope or "ATLAS", role=id_root.role,
        children=["prompt-agreement", "task-node"]
    )

    # <claude><PROMPT><AGREEMENT><RESPONSE><USER>
    nodes["prompt-agreement"] = TUINode(
        id="prompt-agreement", label="PROMPT>AGREEMENT>RESPONSE>USER", kind="claude",
        status="active", children=[]
    )

    # <TASK><CONTEXT><PROMPT>
    nodes["task-node"] = TUINode(
        id="task-node", label="TASK>CONTEXT>PROMPT", kind="task", status="active",
        children=["confusion", "synthesis", "fork"]
    )

    # <CONFUSION>>=?=<<SYNTHESIS>  []
    nodes["confusion"] = TUINode(id="confusion", label="CONFUSION", kind="confusion", status="active",
                                 children=["synthesis"])
    nodes["synthesis"] = TUINode(id="synthesis", label="SYNTHESIS", kind="confusion", status="active",
                                 children=["fork-block"])
    nodes["fork-block"] = TUINode(id="fork-block", label="[]", kind="confusion", status="draft",
                                  children=["fork"])

    # [FORK]
    nodes["fork"] = TUINode(id="fork", label="FORK", kind="fork", status="active",
                            color="blue", children=["governor"])

    # Governor chain: <CLAUDE><LABEL><<>-<|>-<>-<>-<>-{
    governor = TUINode(
        id="governor", label="CLAUDE-LABEL", kind="governor", status="active",
        color="green", children=["agent-chain"]
    )
    nodes["governor"] = governor

    # Active agents from DCC + identities
    dcc = _load_dcc_state()
    agents = dcc.get("active_agents", [])
    agent_children = []
    if use_demo or not agents:
        demo_agents = ["database-claude", "task-in-progress"]
        for a in demo_agents:
            nodes[a] = TUINode(id=a, label=a, kind="agent", status="active", color="blue",
                               parent="agent-chain")
            agent_children.append(a)
    else:
        for a in agents:
            aid = a.get("agent_id", "unknown")
            nodes[aid] = TUINode(
                id=aid, label=aid, kind="agent", status="active",
                scope=a.get("declared_scope", ""), role=a.get("kind", ""),
                color="blue", parent="agent-chain"
            )
            agent_children.append(aid)

    nodes["agent-chain"] = TUINode(
        id="agent-chain", label="<>-<|>-<>-<>-<>-{", kind="chain", status="active",
        color="dim", children=agent_children
    )

    dcc = _load_dcc_state()

    # Conflicts become <[]>
    open_conflicts = dcc.get("open_conflict_list", [])
    if open_conflicts:
        conflict_children = []
        for c in open_conflicts:
            cid = f"conflict-{c.get('id', 'x')}"
            nodes[cid] = TUINode(
                id=cid, label=f"[] {c.get('scope', '?')}", kind="conflict",
                status="conflict", color="red", scope=c.get("scope", ""),
                parent="defcon-chain"
            )
            conflict_children.append(cid)
        nodes["defcon-chain"] = TUINode(
            id="defcon-chain", label="CONFLICTS", kind="chain", status="active",
            color="red", children=conflict_children, parent="governor"
        )
        governor.children.append("defcon-chain")

    # Defcon messages <%N> from DCC messages
    recent_messages = dcc.get("messages", []) if isinstance(dcc.get("messages"), list) else []
    defcon_children = []
    for m in recent_messages:
        body = m.get("body", "")
        import re
        match = re.search(r"<%(\d)>", body) or re.search(r"<%(\d)>", m.get("subject", ""))
        if match:
            level = int(match.group(1))
            mid = f"defcon-{m.get('id', 'x')}"
            nodes[mid] = TUINode(
                id=mid, label=f"%{level}", kind="defcon", status="defcon",
                defcon=level, color="red", parent="defcon-chain"
            )
            defcon_children.append(mid)

    # Editable <#> blocks from saved state
    for block_id, block_data in blocks.items():
        if block_id not in nodes:
            nodes[block_id] = TUINode(
                id=block_id, label=block_id, kind="block", status="draft",
                color="blue", text=block_data.get("text", [""]).splitlines() if isinstance(block_data.get("text"), str) else block_data.get("text", [""])
            )

    # Program tokens appended by agents
    for entry in program:
        token = entry.get("token", "")
        if token.startswith("<%") and token.endswith(">"):
            level = int(token[2:-1] or 0)
            did = f"prog-defcon-{len(nodes)}"
            nodes[did] = TUINode(
                id=did, label=f"%{level}", kind="defcon", status="defcon",
                defcon=level, color="red", parent="defcon-chain"
            )
            defcon_children.append(did)

    if defcon_children:
        if "defcon-chain" not in nodes:
            nodes["defcon-chain"] = TUINode(
                id="defcon-chain", label="DEFCON", kind="chain", status="active",
                color="red", children=defcon_children, parent="governor"
            )
            governor.children.append("defcon-chain")
        else:
            nodes["defcon-chain"].children.extend(defcon_children)

    # Output inference pass node <3><2><1><|>
    nodes["out-pass"] = TUINode(
        id="out-pass", label="<3><2><1><|>", kind="out", status="active",
        color="blue", parent="governor"
    )
    governor.children.append("out-pass")

    return nodes


def save_block(block_id: str, text: list[str]) -> None:
    TUI_BLOCKS.parent.mkdir(parents=True, exist_ok=True)
    data = _load_tui_blocks()
    data[block_id] = {"text": text, "updated": os.environ.get("ATLAS_SESSION_CID", "")}
    TUI_BLOCKS.write_text(json.dumps(data, indent=2))


def append_program(token: str, payload: dict | None = None) -> None:
    TUI_PROGRAM.parent.mkdir(parents=True, exist_ok=True)
    entry = {"token": token, "payload": payload or {}, "agent": os.environ.get("DCC_AGENT", "claude-main-z21")}
    with open(TUI_PROGRAM, "a") as f:
        f.write(json.dumps(entry) + "\n")
