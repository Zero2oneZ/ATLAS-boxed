"""Render the deep-level ASCII master plan into a clickable grid.

Output matches the user's recursive diagram exactly:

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
                     |
                     |----<|>agent:database
                     |----<|>agent:task-in-progress
                     |------------------<%9>----------------[FILE CHANGE DIRECTION]
                                          |
                                         <|>-<# editable block
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

try:
    from .tui_state import TUINode, build_master_plan
except ImportError:
    from tui_state import TUINode, build_master_plan


@dataclass
class Cell:
    text: str = " "
    node_id: str | None = None
    kind: str = ""


@dataclass
class Grid:
    rows: list[list[Cell]] = field(default_factory=list)

    def lines(self) -> list[str]:
        return ["".join(c.text for c in row).rstrip() for row in self.rows]


def _pad(grid: Grid, width: int):
    for row in grid.rows:
        while len(row) < width:
            row.append(Cell(text=" "))


def _put(grid: Grid, row: int, col: int, text: str, node_id: str | None = None, kind: str = ""):
    while len(grid.rows) <= row:
        grid.rows.append([])
    r = grid.rows[row]
    while len(r) < col + len(text):
        r.append(Cell(text=" "))
    for i, ch in enumerate(text):
        r[col + i] = Cell(text=ch, node_id=node_id, kind=kind)


def _vline(grid: Grid, start_row: int, end_row: int, col: int):
    for r in range(start_row, end_row + 1):
        _put(grid, r, col, "|", kind="edge")


def _hline(grid: Grid, row: int, start_col: int, end_col: int):
    for c in range(start_col, end_col + 1):
        _put(grid, row, c, "-", kind="edge")


def _branch_left(grid: Grid, row: int, col: int):
    _put(grid, row, col, "`", kind="edge")
    _put(grid, row, col + 1, "-", kind="edge")


def _branch_mid(grid: Grid, row: int, col: int):
    _put(grid, row, col, "|", kind="edge")
    _put(grid, row, col + 1, "-", kind="edge")


def _find_center(text: str) -> int:
    return len(text) // 2


def render_diagram(nodes: dict[str, TUINode], expanded_blocks: set[str], width: int = 100) -> Grid:
    grid = Grid()
    row = 0

    # --- <CHAT> ---
    chat = nodes.get("chat")
    chat_text = f"<{chat.label}>" if chat else "<CHAT>"
    chat_col = width // 2 - _find_center(chat_text)
    _put(grid, row, chat_col, chat_text, node_id="chat", kind="chat")
    chat_center = chat_col + _find_center(chat_text)
    row += 2

    # --- /   <SESSION>|<SESSION>   \ ---
    session = nodes.get("session")
    if session:
        left = nodes.get("user-session")
        right = nodes.get("claude-session")
        ltext = f"<{left.label}>" if left else "<USER>"
        rtext = f"<{right.label}>" if right else "<CLAUDE>"
        mid = f"<{session.label}>"
        line = f"/   {ltext}|{rtext}   \\"
        start = width // 2 - _find_center(line)
        _put(grid, row, start, line, node_id="session", kind="session")
        row += 1

    # --- <claude><PROMPT><AGREEMENT><RESPONSE><USER> ---
    prompt_text = "<claude><PROMPT><AGREEMENT><RESPONSE><USER>"
    pcol = width // 2 - _find_center(prompt_text)
    _put(grid, row, pcol, prompt_text, node_id="prompt-agreement", kind="claude")
    prompt_center = pcol + _find_center(prompt_text)
    row += 1

    # --- \    <TASK>    / ---
    _put(grid, row, prompt_center - 8, "\\", kind="edge")
    _put(grid, row, prompt_center + 8, "/", kind="edge")
    _put(grid, row, prompt_center - 2, "<TASK>", node_id="task-node", kind="task")
    row += 1

    # --- <TASK><CONTEXT><PROMPT> ---
    task_text = "<TASK><CONTEXT><PROMPT>"
    tcol = width // 2 - _find_center(task_text)
    _put(grid, row, tcol, task_text, node_id="task-node", kind="task")
    task_center = tcol + _find_center(task_text)
    row += 1

    # --- <CONFUSION>>=?=<<SYNTHESIS> ---
    conf_text = "<CONFUSION>>=?=<<SYNTHESIS>"
    ccol = width // 2 - _find_center(conf_text)
    _put(grid, row, ccol, conf_text, node_id="confusion", kind="confusion")
    conf_center = ccol + _find_center(conf_text)
    row += 1

    # --- [] ---
    fork_block = nodes.get("fork-block")
    if fork_block:
        _put(grid, row, conf_center - 1, "[]", node_id="fork-block", kind="confusion")
    row += 1

    # --- vertical line down from [] ---
    fork_start = row
    fork_row = row + 3
    _vline(grid, fork_start, fork_row, conf_center)

    # --- [FORK] branch to the right ---
    _hline(grid, fork_row, conf_center + 1, conf_center + 12)
    _put(grid, fork_row, conf_center + 13, "[FORK]", node_id="fork", kind="fork")

    # --- vertical line continues down ---
    _vline(grid, fork_row + 1, fork_row + 4, conf_center)
    gov_row = fork_row + 4

    # --- <CLAUDE><LABEL><<>-<|>-<>-<>-<>-{
    gov_text = "<CLAUDE><LABEL><<>-<|>-<>-<>-<>-{"
    gcol = width // 2 - _find_center(gov_text)
    _put(grid, gov_row, gcol, gov_text, node_id="governor", kind="governor")
    gov_center = gcol + _find_center(gov_text)
    row = gov_row + 1

    # --- active agents branching down ---
    agent_chain = nodes.get("agent-chain")
    agents = [nodes.get(c) for c in (agent_chain.children if agent_chain else [])]
    agents = [a for a in agents if a and a.kind == "agent"]

    for i, agent in enumerate(agents):
        is_last = (i == len(agents) - 1)
        branch_row = row + 1
        _vline(grid, row, branch_row, gov_center)
        # branch left from vertical
        branch_left_col = gov_center - 22
        _hline(grid, branch_row, branch_left_col + 1, gov_center - 1)
        _put(grid, branch_row, branch_left_col, "`" if is_last else "|", kind="edge")
        label = f"<|>agent:{agent.label}"
        _put(grid, branch_row, gov_center + 1, label, node_id=agent.id, kind="agent")
        row = branch_row + 1

    # --- defcon / conflict branch below agents ---
    defcon_chain = nodes.get("defcon-chain")
    dc_row = 0
    if defcon_chain and defcon_chain.children:
        dc_row = row + 1
        _vline(grid, row, dc_row, gov_center)
        # horizontal connector to the right
        _hline(grid, dc_row, gov_center + 1, gov_center + 20)
        _put(grid, dc_row, gov_center + 21, "|", kind="edge")
        # render defcon nodes
        for j, cid in enumerate(defcon_chain.children[:4]):
            cnode = nodes.get(cid)
            if not cnode:
                continue
            ctext = f"<%{cnode.defcon}>" if cnode.kind == "defcon" else cnode.label
            ccol = gov_center + 23 + j * 10
            _put(grid, dc_row, ccol, ctext, node_id=cid, kind=cnode.kind)
        row = dc_row + 1

    # --- editable <#> blocks ---
    blocks = [n for n in nodes.values() if n.kind == "block" and n.id in expanded_blocks]
    block_start_row = 0
    if blocks:
        block_start_row = row + 1
        _vline(grid, row, block_start_row, gov_center)
        _hline(grid, block_start_row, gov_center + 1, gov_center + 6)
        _put(grid, block_start_row, gov_center + 7, "<|>", kind="agent")
        _put(grid, block_start_row, gov_center + 10, "<#", kind="block")
        _put(grid, block_start_row, gov_center + 12, blocks[0].id[:12], node_id=blocks[0].id, kind="block")
        _put(grid, block_start_row, gov_center + 25, ">", kind="block")
        for ln in blocks[0].text[:8]:
            block_start_row += 1
            _put(grid, block_start_row, gov_center + 13, ln[:50], node_id=blocks[0].id, kind="block")
        row = block_start_row + 1

    # --- output inference pass node ---
    out = nodes.get("out-pass")
    if out:
        out_row = row + 1
        _vline(grid, row, out_row, gov_center)
        out_text = out.label or "<3><2><1><|>"
        ocol = width // 2 - _find_center(out_text)
        _put(grid, out_row, ocol, out_text, node_id="out-pass", kind="out")

    _pad(grid, width)
    return grid


def get_tui_grid(use_demo: bool = False, width: int = 100, expanded_blocks: list[str] | None = None) -> dict[str, Any]:
    nodes = build_master_plan(use_demo)
    expanded = set(expanded_blocks or [])
    grid = render_diagram(nodes, expanded, width)
    click_map = []
    for r_idx, row in enumerate(grid.rows):
        line_map = []
        current_id = None
        current_kind = ""
        start = 0
        for c_idx, cell in enumerate(row):
            if cell.node_id != current_id or cell.kind != current_kind:
                if current_id:
                    line_map.append({"id": current_id, "kind": current_kind, "start": start, "end": c_idx})
                current_id = cell.node_id
                current_kind = cell.kind
                start = c_idx
        if current_id:
            line_map.append({"id": current_id, "kind": current_kind, "start": start, "end": len(row)})
        click_map.append({"line": r_idx, "cells": line_map})
    return {
        "lines": grid.lines(),
        "click_map": click_map,
        "expanded_blocks": sorted(expanded),
        "width": width,
    }
