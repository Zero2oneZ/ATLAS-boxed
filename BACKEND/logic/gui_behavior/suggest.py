"""gui_behavior/suggest.py · a local-model pass over whatever is on the board.

Reads the current layout, then proposes what to add, rewire, or rearrange.
The model only decides *what* and *where it belongs* — this module decides the
geometry, because local models are reliable about intent and unreliable about
pixels.

Nothing is written. The proposal goes back to the board as ghost squares that
the human accepts or discards.
"""

import json
import os
import re
import urllib.error
import urllib.request

from . import spec, store

# The one inference→design gateway (2026-08-02). gui_behavior_server puts
# BACKEND/logic on sys.path; the file-path fallback covers other launchers.
try:
    from infer_design import gateway as _idg
except Exception:
    import importlib.util as _iu
    _s = _iu.spec_from_file_location(
        "_infer_design_gw", "/data/Projects/ATLAS/BACKEND/logic/infer_design/gateway.py")
    _idg = _iu.module_from_spec(_s); _s.loader.exec_module(_idg)

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
MODEL = os.environ.get("GUI_SUGGEST_MODEL", "qwen3.5:27b")
TIMEOUT = int(os.environ.get("GUI_SUGGEST_TIMEOUT", "180"))

SYSTEM = """You extend GUI behavior boards.

A board is squares and arrows:
- a square is one thing in the GUI, with a plain-language description of what it
  is or how it behaves
- a square drawn INSIDE another square is its child (a pane inside a tier)
- an arrow from A to B means A leads to / feeds / opens B — the arrows are the
  dataflow graph

You are given a board. Propose how to build on it. You may:
- add squares that are missing (error states, empty states, loading, controls,
  the next tier of a self-building surface)
- add arrows that are missing (a step nothing feeds, an output nothing consumes)
- rearrange: move a square under a different parent when it clearly belongs there

Reply with JSON ONLY, this exact shape:

{
  "note": "one or two sentences on what you noticed and why",
  "add_squares": [
    {"label": "short name",
     "description": "what it is or how it behaves, plain language",
     "parent": "label of the square it goes inside, or null for a new tier"}
  ],
  "add_arrows": [
    {"from": "label", "to": "label", "label": "what the arrow means"}
  ],
  "reparent": [
    {"square": "label", "into": "label of new parent"}
  ]
}

Rules:
- Refer to squares by their exact label as given. Never invent an id.
- Do not repeat squares or arrows that already exist.
- Never set coordinates. Placement is not yours to decide.
- Propose at most 6 squares and 6 arrows. Fewer is better.
- If the board is already complete, return empty lists and say so in the note.
"""

PALETTE = ["#4b9fd5", "#d5a24b", "#7ad57a", "#d56b6b", "#a67ad5",
           "#4bd5c8", "#d54b9f", "#d5d54b"]


def _ollama(prompt):
    r = _idg.generate(prompt, model=MODEL, caller="gui_suggest", intent="board_suggest",
                      system=SYSTEM, json_mode=True, timeout=TIMEOUT, temperature=0.4)
    if not r.get("ok"):
        raise RuntimeError(r.get("error", "ollama unreachable"))
    return r["text"]


def _parse(raw):
    try:
        return json.loads(raw)
    except Exception:
        pass
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise ValueError(f"model did not return JSON: {raw[:200]}")
    return json.loads(m.group(0))


# ── geometry is ours, not the model's ────────────────────────────────
def _children(blocks, pid):
    return [b for b in blocks if b.get("parent_id") == pid]


def _grow(parent, delta, blocks, tplbox):
    """Grow a tier downward, pushing everything below it down by the same amount.

    Without the push, a tier that grows eats the tier beneath it.
    """
    if delta <= 0:
        return
    old_bottom = parent["y"] + parent["h"]
    for b in blocks:
        if b is parent:
            continue
        if b["y"] >= old_bottom:              # strictly below — move it down
            b["y"] += delta
    parent["h"] += delta
    deepest = max(b["y"] + b["h"] for b in blocks)
    tplbox["height"] = max(tplbox["height"], deepest + 20)


def _place_in_parent(parent, blocks, tplbox):
    """Next free row inside a parent, growing the parent (and canvas) if needed."""
    kids = _children(blocks, parent["block_id"])
    x = parent["x"] + 25
    w = max(120, parent["w"] - 50)
    y = (max(k["y"] + k["h"] for k in kids) + 15) if kids else parent["y"] + 45
    h = 85
    overflow = (y + h) - (parent["y"] + parent["h"])
    if overflow > -10:
        _grow(parent, overflow + 25, blocks, tplbox)
    return {"x": x, "y": y, "w": w, "h": h}


def _place_new_tier(tpl, blocks):
    """A new top-level tier goes below everything — the board grows downward."""
    bottom = max((b["y"] + b["h"] for b in blocks), default=0)
    y = bottom + 30
    h = 150
    if y + h + 20 > tpl["height"]:
        tpl["height"] = y + h + 20
    return {"x": 20, "y": y, "w": max(200, tpl["width"] - 40), "h": h}


def propose(tid, ask=""):
    """Return a proposal for this board. Writes nothing."""
    t = store.get_template(tid)
    if not t:
        return None

    layout = spec.markdown_spec(tid)
    prompt = f"Here is the board:\n\n{layout}\n"
    if ask.strip():
        prompt += f"\nThe person asked specifically for:\n{ask.strip()}\n"
    prompt += "\nPropose what to build on. JSON only."

    try:
        raw = _ollama(prompt)
    except urllib.error.URLError as e:
        return {"error": f"ollama unreachable at {OLLAMA_URL} ({e.reason}). "
                         f"Start it, or set OLLAMA_URL.", "model": MODEL}
    except Exception as e:
        return {"error": f"model call failed: {e}", "model": MODEL}

    try:
        out = _parse(raw)
    except Exception as e:
        return {"error": str(e), "model": MODEL, "raw": raw[:400]}

    blocks = [dict(b) for b in t["blocks"]]
    by_label = {(b.get("label") or "").strip().lower(): b for b in blocks}
    tplbox = {"width": t["width"], "height": t["height"]}
    # remember where the real squares started, so we can report what moved
    origin = {b["block_id"]: (b["x"], b["y"], b["w"], b["h"]) for b in blocks}

    ghosts, arrows, moves = [], [], []
    seen_labels = set(by_label)

    # Place squares that go INSIDE something first: they grow their tier
    # downward, and a new bottom tier must be placed below the final bottom.
    requested = list(enumerate(out.get("add_squares") or []))
    requested.sort(key=lambda p: by_label.get(
        (p[1].get("parent") or "").strip().lower()) is None)

    proposed_by_label = {}          # a new tier can be the parent of a new pane

    for i, s in requested:
        label = (s.get("label") or "").strip()
        if not label or label.lower() in seen_labels:
            continue
        seen_labels.add(label.lower())
        pkey = (s.get("parent") or "").strip().lower()
        parent = by_label.get(pkey) or proposed_by_label.get(pkey)
        box = (_place_in_parent(parent, blocks, tplbox) if parent
               else _place_new_tier(tplbox, blocks))
        g = {
            "block_id": f"ghost_{i}",
            "label": label,
            "color": PALETTE[(len(blocks) + i) % len(PALETTE)],
            "behavior": {"description": (s.get("description") or "").strip()},
            "parent_label": parent.get("label") if parent else None,
            **box,
        }
        # carry parent_id so the NEXT ghost stacks below this one instead of on
        # it, and append the SAME object so a later tier-grow pushes it too
        g["parent_id"] = parent["block_id"] if parent else None
        ghosts.append(g)
        blocks.append(g)
        proposed_by_label[label.lower()] = g

    existing_edges = {(e["from_block"], e["to_block"]) for e in t.get("edges", [])}
    ghost_by_label = {g["label"].strip().lower(): g for g in ghosts}

    def resolve(lbl):
        k = (lbl or "").strip().lower()
        b = by_label.get(k) or ghost_by_label.get(k)
        return b["block_id"] if b else None

    for a in out.get("add_arrows") or []:
        f, to = resolve(a.get("from")), resolve(a.get("to"))
        if not f or not to or f == to or (f, to) in existing_edges:
            continue
        existing_edges.add((f, to))
        arrows.append({"from_block": f, "to_block": to,
                       "label": (a.get("label") or "").strip()})

    for m in out.get("reparent") or []:
        sq = by_label.get((m.get("square") or "").strip().lower())
        into = by_label.get((m.get("into") or "").strip().lower())
        if not sq or not into or sq["block_id"] == into["block_id"]:
            continue
        box = _place_in_parent(into, blocks, tplbox)
        moves.append({"block_id": sq["block_id"], "label": sq["label"],
                      "into": into.get("label"), **box})

    # Making room moves real squares. Report those shifts or accepting the
    # proposal would silently drop them and break containment.
    adjust = []
    moved_ids = {m["block_id"] for m in moves}
    for b in blocks:
        if b["block_id"] not in origin or b["block_id"] in moved_ids:
            continue
        if (b["x"], b["y"], b["w"], b["h"]) != origin[b["block_id"]]:
            adjust.append({"block_id": b["block_id"], "label": b.get("label", ""),
                           "x": b["x"], "y": b["y"], "w": b["w"], "h": b["h"]})

    return {
        "template_id": tid,
        "model": MODEL,
        "note": (out.get("note") or "").strip(),
        "add_squares": ghosts,
        "add_arrows": arrows,
        "reparent": moves,
        "adjust": adjust,
        "canvas": tplbox,
    }
