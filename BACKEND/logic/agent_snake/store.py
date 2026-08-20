"""Data layer for agent_snake map.

Reads identity manifests, mm identity blocks, DCC claims, and orchestrator
status, then returns a normalized tree of agent nodes.
"""
from __future__ import annotations

import json
import os
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

ATLAS = Path("/data/Projects/ATLAS")
IDENTITY_DIR = ATLAS / "stores" / "agent_identities"
MM_BLOCK_DIR = ATLAS / "MASTERMIND" / "blocks"


@dataclass
class Artifact:
    path: str = ""
    cid: str = ""
    reason: str = ""


@dataclass
class AgentNode:
    id: str
    label: str
    role: str = ""
    model: str = ""
    scope: str = ""
    jurisdiction: str = ""
    authority: str = "assume"
    status: str = "draft"
    special: str = ""
    prompt: str = ""
    parent: str | None = None
    children: list[str] = field(default_factory=list)
    artifacts: list[Artifact] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    stale: bool = False
    expanded: bool = False


def _ns_tag(tag: str) -> str:
    return "{urn:atlas:agent:1.0}" + tag


def _text(el, tag: str) -> str:
    child = el.find(_ns_tag(tag))
    return (child.text or "").strip() if child is not None else ""


def _attr(el, attr: str, default: str = "") -> str:
    return el.get(attr, default)


def load_xml_identities() -> list[AgentNode]:
    nodes: list[AgentNode] = []
    if not IDENTITY_DIR.exists():
        return nodes
    for p in sorted(IDENTITY_DIR.glob("*.xml")):
        try:
            tree = ET.parse(p)
            root = tree.getroot()
            cid = root.get("cid", "")
            jurisdiction = root.get("jurisdiction", "")
            authority = root.get("authority", "assume")
            status = root.get("status", "draft")

            outer = root.find(_ns_tag("ID"))
            if outer is None:
                continue
            agent = outer.get("agent", "cc-main")
            scope = outer.get("scope", jurisdiction)

            session = outer.find(_ns_tag("SESSION")) if outer is not None else None
            session_cid = session.get("cid", "") if session is not None else ""
            session_id = session.get("id", "") if session is not None else ""

            claude = session.find(_ns_tag("CLAUDE")) if session is not None else None
            role = claude.get("role", "") if claude is not None else ""
            model = claude.get("model", "") if claude is not None else ""
            prompt = _text(claude, "PROMPT") if claude is not None else ""
            special = _text(claude, "SPECIAL") if claude is not None else ""

            label = agent
            nodes.append(
                AgentNode(
                    id=session_id or cid or p.stem,
                    label=label,
                    role=role,
                    model=model,
                    scope=scope or jurisdiction,
                    jurisdiction=jurisdiction,
                    authority=authority,
                    status=status,
                    special=special,
                    prompt=prompt,
                    artifacts=[Artifact(path=str(p), cid=cid)] + [Artifact(path=session_cid)],
                )
            )
        except Exception as e:
            nodes.append(
                AgentNode(
                    id=p.stem,
                    label="?" + p.stem[:8],
                    role="error",
                    special=str(e)[:60],
                    status="error",
                    artifacts=[Artifact(path=str(p))],
                )
            )
    return nodes


def load_mm_identity_blocks() -> list[AgentNode]:
    nodes: list[AgentNode] = []
    if not MM_BLOCK_DIR.exists():
        return nodes
    for p in sorted(MM_BLOCK_DIR.glob("MASTERMIND_*_identity.json")):
        try:
            data = json.loads(p.read_text())
            label = data.get("label", p.stem)
            nodes.append(
                AgentNode(
                    id=data.get("id", p.stem),
                    label=label,
                    role=data.get("role", ""),
                    model=data.get("model", ""),
                    scope=data.get("scope", data.get("jurisdiction", "")),
                    jurisdiction=data.get("jurisdiction", ""),
                    authority=data.get("authority", "assume"),
                    status=data.get("status", "draft"),
                    special=data.get("special", ""),
                    prompt=data.get("prompt", ""),
                    parent=data.get("parent"),
                    children=data.get("children", []),
                    artifacts=[Artifact(path=a.get("path", ""), cid=a.get("cid", ""), reason=a.get("reason", "")) for a in data.get("artifacts", [])],
                    conflicts=data.get("conflicts", []),
                )
            )
        except Exception as e:
            nodes.append(
                AgentNode(
                    id=p.stem,
                    label="?" + p.stem[:8],
                    role="error",
                    special=str(e)[:60],
                    status="error",
                    artifacts=[Artifact(path=str(p))],
                )
            )
    return nodes


def _run(cmd: list[str], timeout: int = 15) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else ""
    except Exception:
        return ""


def _dcc_json(args: list[str]) -> list[dict] | dict:
    """Run `bin/dcc <args...> --json` and parse the JSON blob."""
    out = _run([str(ATLAS / "bin" / "dcc"), *args, "--json"])
    if not out.strip():
        return [] if "status" not in args else {}
    try:
        return json.loads(out)
    except Exception:
        return [] if "status" not in args else {}


def load_dcc_claims() -> list[dict]:
    return _dcc_json(["claims"])  # type: ignore[return-value]


def load_dcc_agents() -> list[dict]:
    return _dcc_json(["agents"])  # type: ignore[return-value]


def load_dcc_conflicts() -> list[dict]:
    return _dcc_json(["conflicts"])  # type: ignore[return-value]


def load_dcc_status() -> dict:
    return _dcc_json(["status"])  # type: ignore[return-value]


def load_orchestrator_status() -> dict:
    out = _run([str(ATLAS / "bin" / "orchestrator_loop"), "status"])
    if not out.strip():
        return {}
    try:
        return json.loads(out)
    except Exception:
        return {}


def merge_nodes(nodes: Iterable[AgentNode]) -> dict[str, AgentNode]:
    by_label: dict[str, AgentNode] = {}
    for n in nodes:
        if n.label in by_label:
            existing = by_label[n.label]
            if n.role:
                existing.role = n.role
            if n.model:
                existing.model = n.model
            if n.scope:
                existing.scope = n.scope
            if n.jurisdiction:
                existing.jurisdiction = n.jurisdiction
            if n.status not in ("draft", ""):
                existing.status = n.status
            existing.artifacts.extend(n.artifacts)
            existing.conflicts.extend(n.conflicts)
            if n.children:
                existing.children = list(dict.fromkeys(existing.children + n.children))
            if n.parent and not existing.parent:
                existing.parent = n.parent
        else:
            by_label[n.label] = n
    return by_label


def load_agent_tree() -> tuple[dict[str, AgentNode], AgentNode]:
    """Return all nodes plus a synthetic root."""
    raw = load_xml_identities() + load_mm_identity_blocks()
    by_label = merge_nodes(raw)

    # Apply DCC: registered agents become nodes, claims set status,
    # open tri-1 conflicts flag the matching scope.
    for a in load_dcc_agents():
        label = a.get("agent_id", "")
        if not label or label in by_label:
            if label in by_label:
                by_label[label].status = a.get("status", by_label[label].status) or by_label[label].status
            continue
        by_label[label] = AgentNode(
            id=label,
            label=label,
            role=a.get("kind", ""),
            scope=a.get("declared_scope", ""),
            jurisdiction=a.get("declared_scope", ""),
            status=a.get("status", "active") or "active",
            special="dcc-registered",
        )

    for claim in load_dcc_claims():
        scope = claim.get("scope", "")
        kind = claim.get("kind", "")
        for n in by_label.values():
            if n.scope == scope or n.jurisdiction == scope:
                if kind == "intent":
                    n.status = "claimed" if n.status == "draft" else n.status

    for conf in load_dcc_conflicts():
        scope = conf.get("scope", "")
        summary = conf.get("summary", "tri-1")
        for n in by_label.values():
            if n.scope == scope or n.jurisdiction == scope:
                n.status = "conflict"
                if summary not in n.conflicts:
                    n.conflicts.append(summary)

    # Apply orchestrator staleness
    orch = load_orchestrator_status()
    stale = {s.get("domain", "") for s in orch.get("stale_domains", [])}
    for n in by_label.values():
        if n.jurisdiction in stale or n.scope in stale:
            n.stale = True

    # Build synthetic root if no parent links exist
    root_label = "claude-main"
    root = by_label.get(root_label)
    if root is None:
        root = AgentNode(id="root", label=root_label, role="governor", scope="ATLAS", jurisdiction="ATLAS", status="active")

    # Attach unparented nodes to root
    for n in by_label.values():
        if n.label == root_label:
            continue
        if not n.parent:
            if n.label not in root.children:
                root.children.append(n.label)
            n.parent = root_label

    by_label[root_label] = root
    return by_label, root


def demo_tree() -> tuple[dict[str, AgentNode], AgentNode]:
    """Fallback demo tree when no real data exists."""
    nodes = {
        "claude-main": AgentNode(
            id="root", label="claude-main", role="governor", scope="ATLAS", status="active",
            children=["chat-claude", "database-claude", "frontend-claude"]
        ),
        "chat-claude": AgentNode(
            id="c1", label="chat-claude", role="requirements", scope="nixstring.com/chat", status="claimed",
            parent="claude-main", children=[]
        ),
        "database-claude": AgentNode(
            id="d1", label="database-claude", role="schema", scope="BACKEND/db", status="draft",
            parent="claude-main", children=[]
        ),
        "frontend-claude": AgentNode(
            id="f1", label="frontend-claude", role="ui", scope="FRONTEND/web", status="claimed",
            parent="claude-main", children=["navbar-claude", "stripe-claude"]
        ),
        "navbar-claude": AgentNode(
            id="n1", label="navbar-claude", role="ui-component", scope="chrome.html#tool-shelf", status="active",
            parent="frontend-claude",
            artifacts=[Artifact(path="_NIXSTRING_BROWSER/.nixstring_shell/chrome.html", cid="abc123")],
            special="owns-navbar; owner requires left rail"
        ),
        "stripe-claude": AgentNode(
            id="s1", label="stripe-claude", role="payments", scope="nixstring.com/checkout", status="conflict",
            parent="frontend-claude",
            conflicts=["left-rail-vs-bottom"],
            special="payment gate"
        ),
    }
    return nodes, nodes["claude-main"]


def get_tree(use_demo: bool = False) -> tuple[dict[str, AgentNode], AgentNode]:
    if use_demo or os.environ.get("AGENT_SNAKE_DEMO"):
        return demo_tree()
    by_label, root = load_agent_tree()
    if len(by_label) <= 1:
        return demo_tree()
    return by_label, root
