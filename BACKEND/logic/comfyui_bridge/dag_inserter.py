"""dag_inserter — write parsed ComfyUI DAG into ATLAS sqlite substrate.

Uses the same bot_memory.sqlite that _bot_db() in bin/server.py opens.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path

DB = Path("/data/Projects/ATLAS/stores/bot_memory.sqlite")


def _db():
    c = sqlite3.connect(str(DB), isolation_level=None, timeout=8.0)
    c.row_factory = sqlite3.Row
    return c


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:16]


def insert_workflow(name: str, nodes: list[dict], edges: list[dict],
                    asset_kind: str = "image", engine: str = "comfyui",
                    installed_by: str = "comfyui_bridge") -> dict:
    """Insert workflow + nodes + edges. Returns {ok, workflow_cid} or {error}."""
    wf_cid = _hash(f"{name}|{time.time()}")
    c = _db()
    try:
        c.execute(
            """
            INSERT INTO dag_workflows
              (workflow_cid, name, path, engine, gpu_slot, vram_peak_mb, intent_tags, asset_kind, installed_at, installed_by)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (wf_cid, name, f"comfyui/{name}", engine, 0, 8000,
             json.dumps(["comfyui", asset_kind]), asset_kind, time.time(), installed_by))
        for n in nodes:
            c.execute(
                """
                INSERT INTO dag_nodes
                  (workflow_cid, node_id, class_type, role, patchable, defaults_json)
                VALUES (?,?,?,?,?,?)
                """,
                (wf_cid, n["id"], n["class_type"], n.get("role", "middle"), 0,
                 json.dumps(n.get("inputs", {}))))
        for e in edges:
            c.execute(
                """
                INSERT INTO dag_edges
                  (workflow_cid, from_node, from_slot, to_node, to_slot)
                VALUES (?,?,?,?,?)
                """,
                (wf_cid, e["from"], e.get("from_slot", ""), e["to"], e.get("to_slot", "")))
        c.execute(
            """
            INSERT INTO comfyui_dag_registry
              (registry_id, comfyui_workflow_name, dag_workflow_cid, node_count, edge_count, imported_at)
            VALUES (?,?,?,?,?,?)
            """,
            (_hash(f"reg|{wf_cid}"), name, wf_cid, len(nodes), len(edges), time.time()))
        return {"ok": True, "workflow_cid": wf_cid, "nodes": len(nodes), "edges": len(edges)}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}
    finally:
        c.close()


def workflow_exists(workflow_cid: str) -> bool:
    c = _db()
    row = c.execute("SELECT 1 FROM dag_workflows WHERE workflow_cid = ?", (workflow_cid,)).fetchone()
    c.close()
    return bool(row)
