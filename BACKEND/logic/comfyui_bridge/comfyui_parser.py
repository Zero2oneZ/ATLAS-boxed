"""comfyui_parser — read ComfyUI workflow JSON → ATLAS node/edge list.

Supports two ComfyUI JSON shapes:
  A. Prompt API:   {"prompt": {node_id: {class_type, inputs}, ...}}
  B. Workflow UI:  {"nodes": [...], "links": [[from_id, from_slot, to_id, to_slot, type], ...]}
  C. Dict nodes:   {"nodes": {node_id: {type, ...}, ...}}
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class ComfyNode:
    def __init__(self, node_id: str, class_type: str, inputs: dict | None = None, meta: dict | None = None):
        self.id = str(node_id)
        self.class_type = class_type
        self.inputs = inputs or {}
        self.meta = meta or {}

    def to_dag(self) -> dict:
        return {
            "id": self.id,
            "class_type": self.class_type,
            "role": self.meta.get("role", "middle"),
            "inputs": self.inputs,
        }


class ComfyEdge:
    def __init__(self, from_node: str, from_slot: str, to_node: str, to_slot: str):
        self.from_node = str(from_node)
        self.from_slot = str(from_slot)
        self.to_node = str(to_node)
        self.to_slot = str(to_slot)

    def to_dag(self) -> dict:
        return {
            "from": self.from_node,
            "from_slot": self.from_slot,
            "to": self.to_node,
            "to_slot": self.to_slot,
        }


def _infer_asset_kind(class_type: str) -> str:
    """Guess ATLAS asset_kind from ComfyUI node class_type."""
    ct = class_type.lower()
    if any(k in ct for k in ("sampler", "vae", "checkpoint", "unet", "model", "flux", "sdxl")):
        return "image"
    if any(k in ct for k in ("loadvideo", "videocombine", "imagesequence")):
        return "video"
    if any(k in ct for k in ("loadaudio", "audiocombine", "audiowaveform")):
        return "audio"
    if any(k in ct for k in ("load3d", "mesh", "trellis", "tripo", "obj", "gltf", "usd")):
        return "mesh"
    if any(k in ct for k in (" conditioning", "prompt", "clip", "textencode")):
        return "edit"
    return "image"  # default


def _parse_prompt_format(data: dict) -> tuple[list[ComfyNode], list[ComfyEdge]]:
    """Parse ComfyUI prompt API JSON."""
    nodes = []
    edges = []
    prompt = data.get("prompt", {})
    for nid, nbody in prompt.items():
        class_type = nbody.get("class_type", "unknown")
        inputs = nbody.get("inputs", {})
        nodes.append(ComfyNode(nid, class_type, inputs))
        for slot_name, val in inputs.items():
            if isinstance(val, list) and len(val) == 2:
                edges.append(ComfyEdge(val[0], val[1], nid, slot_name))
    return nodes, edges


def _parse_workflow_format(data: dict) -> tuple[list[ComfyNode], list[ComfyEdge]]:
    """Parse ComfyUI workflow UI JSON (nodes + links arrays)."""
    nodes = []
    edges = []
    raw_nodes = data.get("nodes", [])
    if isinstance(raw_nodes, dict):
        for nid, nbody in raw_nodes.items():
            nodes.append(ComfyNode(nid, nbody.get("type", "unknown"), nbody.get("inputs", {}), nbody))
    elif isinstance(raw_nodes, list):
        for n in raw_nodes:
            nid = n.get("id", n.get("node_id", ""))
            ctype = n.get("type", n.get("class_type", "unknown"))
            nodes.append(ComfyNode(nid, ctype, n.get("inputs", {}), n))
    for link in data.get("links", []):
        if isinstance(link, (list, tuple)) and len(link) >= 4:
            edges.append(ComfyEdge(link[0], link[1], link[2], link[3]))
    return nodes, edges


def parse_json(path_or_text: str | Path) -> dict:
    """Parse a ComfyUI workflow JSON file or string. Returns ATLAS-shaped dict."""
    p = Path(path_or_text)
    if p.is_file():
        data = json.loads(p.read_text("utf-8"))
    else:
        data = json.loads(path_or_text)

    nodes = []
    edges = []
    wf_name = data.get("workflow_name") or data.get("name") or (p.stem if p.is_file() else "comfyui_workflow")

    if "prompt" in data:
        nodes, edges = _parse_prompt_format(data)
    elif "nodes" in data or "links" in data:
        nodes, edges = _parse_workflow_format(data)
    else:
        # Fallback: treat top-level keys as node IDs if values look like nodes
        for k, v in data.items():
            if isinstance(v, dict) and ("class_type" in v or "type" in v):
                nodes.append(ComfyNode(k, v.get("class_type", v.get("type", "unknown")), v.get("inputs", {}), v))
                for slot_name, val in v.get("inputs", {}).items():
                    if isinstance(val, list) and len(val) == 2:
                        edges.append(ComfyEdge(val[0], val[1], k, slot_name))

    # Infer overall asset_kind from the majority of nodes
    kinds = [_infer_asset_kind(n.class_type) for n in nodes]
    asset_kind = max(set(kinds), key=kinds.count) if kinds else "image"

    return {
        "ok": True,
        "workflow_name": wf_name,
        "asset_kind": asset_kind,
        "nodes": [n.to_dag() for n in nodes],
        "edges": [e.to_dag() for e in edges],
        "node_count": len(nodes),
        "edge_count": len(edges),
    }


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("usage: python3 comfyui_parser.py <workflow.json>")
        sys.exit(1)
    result = parse_json(sys.argv[1])
    print(json.dumps(result, indent=2))
