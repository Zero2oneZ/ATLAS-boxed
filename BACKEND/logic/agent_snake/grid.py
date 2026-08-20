"""ASCII grid builder for the agent_snake identity map.

Produces a text matrix where each cell can be annotated with a node id,
so the frontend can overlay clickable regions on top of <...> nodes and # bangs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

try:
    from .store import AgentNode, Artifact
except ImportError:
    from store import AgentNode, Artifact


@dataclass
class Cell:
    text: str = " "
    node_id: str | None = None
    kind: str = ""  # node, bang, edge, artifact, conflict, text
    clickable: bool = False


@dataclass
class Grid:
    rows: list[list[Cell]] = field(default_factory=list)
    click_map: list[dict] = field(default_factory=list)

    def lines(self) -> list[str]:
        return ["".join(c.text for c in row) for row in self.rows]


def _status_color(status: str) -> str:
    if status in ("active", "claimed"):
        return "green"
    if status == "draft":
        return "dim"
    if status == "conflict":
        return "red"
    if status == "error":
        return "red"
    if status in ("sealed", "frozen"):
        return "yellow"
    return "dim"


def _node_symbol(status: str) -> tuple[str, str]:
    """Return (open, close) brackets for a node."""
    if status in ("sealed", "frozen"):
        return "{", "}"
    if status == "conflict":
        return "[", "]"
    return "<", ">"


def _artifact_symbol(a: Artifact) -> str:
    if a.path.endswith(".html") or a.path.endswith(".css") or a.path.endswith(".js"):
        return "{file}"
    if a.cid:
        return "{cid}"
    return "{art}"


def _render_node_line(node: AgentNode, width: int = 80) -> tuple[list[Cell], list[dict]]:
    """Render one node's horizontal line with clickable parts."""
    line: list[Cell] = []
    clicks: list[dict] = []
    col = 0

    def push(text: str, kind: str = "", node_id: str | None = None):
        nonlocal col
        for ch in text:
            line.append(Cell(text=ch, node_id=node_id, kind=kind, clickable=bool(node_id) and kind in ("node", "bang", "artifact")))
            col += 1

    # label
    o, c = _node_symbol(node.status)
    label = f"{o}{node.label}{c}"
    push(label, kind="node", node_id=node.label)

    # bang (expand/collapse slot) — only when there are children to reveal
    if node.children:
        push("#", kind="bang", node_id=node.label)
    else:
        push("-")

    # role badge
    role = f"[{node.role}]" if node.role else ""
    push(role, kind="text")

    # status badge
    status = f"[{node.status}]" if node.status else ""
    push(status, kind="status")

    # special / reason
    if node.special:
        special = f" {node.special[:30]}"
        push(special, kind="text")

    # artifacts
    for a in node.artifacts[:2]:
        sym = _artifact_symbol(a)
        if a.path:
            push(sym, kind="artifact", node_id=f"{node.label}::{a.path}")
        else:
            push(sym, kind="artifact")

    # conflicts
    for conf in node.conflicts[:1]:
        push(f" [CONFLICT:{conf[:20]}]", kind="conflict")

    # stale flag
    if node.stale:
        push(" !stale", kind="warn")

    # pad
    while len(line) < width:
        line.append(Cell(text=" "))

    # build click_map for this line
    buf = ""
    current: tuple[str | None, str] | None = None
    start = 0
    for i, cell in enumerate(line):
        key = (cell.node_id, cell.kind)
        if key != current:
            if current and current[0]:
                clicks.append({"id": current[0], "kind": current[1], "start": start, "end": i})
            current = key if cell.node_id else None
            start = i
        buf += cell.text
    if current and current[0]:
        clicks.append({"id": current[0], "kind": current[1], "start": start, "end": len(line)})

    return line[:width], clicks


def _tree_layout(nodes: dict[str, AgentNode], root: AgentNode, expanded: set[str], width: int = 80) -> Grid:
    """Simple vertical tree: depth-first with indentation edges."""
    grid = Grid()
    depth = 0

    def walk(node_id: str, depth: int, prefix: str = ""):
        node = nodes.get(node_id)
        if node is None:
            return
        indent = "  " * depth
        line, clicks = _render_node_line(node, width)
        # prepend indent to the line cells
        indented = [Cell(text=" ") for _ in range(len(indent))]
        # add prefix connector if not root
        if depth > 0:
            if prefix:
                indented[-2].text = prefix[0]
                indented[-1].text = prefix[1] if len(prefix) > 1 else "-"
            else:
                indented[-2].text = "|"
                indented[-1].text = "-"
        new_clicks = []
        for c in clicks:
            new_clicks.append({
                "id": c["id"],
                "kind": c["kind"],
                "start": c["start"] + len(indent),
                "end": c["end"] + len(indent),
            })
        grid.rows.append(indented + line[:width - len(indent)])
        grid.click_map.append({"line": len(grid.rows) - 1, "cells": new_clicks})

        if node.label in expanded:
            children = [c for c in node.children if c in nodes]
            for i, child in enumerate(children):
                is_last = (i == len(children) - 1)
                connector = "`" if is_last else "|"
                walk(child, depth + 1, prefix=connector + "-")

    walk(root.label, 0)
    return grid


def build_grid(nodes: dict[str, AgentNode], root: AgentNode, expanded: set[str], width: int = 80) -> Grid:
    """Public: build an ASCII grid for the current agent tree."""
    return _tree_layout(nodes, root, expanded, width)


def toggle(expanded: set[str], label: str) -> set[str]:
    """Toggle expansion of a node."""
    new = set(expanded)
    if label in new:
        new.discard(label)
    else:
        new.add(label)
    return new


def expand_all(nodes: dict[str, AgentNode], root: AgentNode) -> set[str]:
    """Expand every node that has children."""
    expanded = set()

    def walk(label: str):
        node = nodes.get(label)
        if node and node.children:
            expanded.add(label)
            for c in node.children:
                walk(c)

    walk(root.label)
    return expanded
