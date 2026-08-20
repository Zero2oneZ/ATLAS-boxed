"""
Automation Graph Store — workflows, nodes, edges, executions, intake, tasks.

Schema v2 additions:
- pipeline_templates   reusable workflow blueprints
- documents            intake queue (mirrors document_hub dh_documents lightly)
- tasks                HITL + agent task queue
- executions           pipeline run with step-level tracking
- execution_steps    individual step state + logs
- lookups              multi-site lookup cache
- decisions            scored outcomes from decision nodes

Agnostic labels: case=workflow, entity=contact, review=hitl_gate.
Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any

ATLAS = Path(__file__).resolve().parents[4]
DB_PATH = ATLAS / "stores" / "automation_graph.sqlite"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

# ── lazy P1 system imports ─────────────────────────────────────────────────
_ATLAS_LOGIC = str(ATLAS / "BACKEND" / "logic")
if _ATLAS_LOGIC not in sys.path:
    sys.path.insert(0, _ATLAS_LOGIC)
try:
    from northstar import scorer as _northstar
except Exception:
    _northstar = None

NODE_KINDS = {
    "trigger", "action", "condition", "transform", "delay",
    "intake_trigger", "data_lookup", "decision", "hitl_gate",
    "document_extract", "notification", "merge", "split",
    "agent_dispatch", "score",
}

TRIGGER_TYPES = {"timer", "webhook", "social_mention", "new_order", "new_signup",
                   "email_arrival", "document_upload", "manual"}
ACTION_TYPES = {
    "send_email", "post_social", "send_dm", "update_profile",
    "create_task", "notify_push", "stripe_charge", "grant_pro",
    "dispatch_agent", "run_lookup", "emit_decision",
}


def _conn():
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init():
    conn = _conn()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS workflows (
            workflow_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            owner_id TEXT,
            status TEXT DEFAULT 'draft' CHECK(status IN ('draft','active','paused','archived')),
            created_at REAL,
            updated_at REAL
        );
        CREATE TABLE IF NOT EXISTS nodes (
            node_id TEXT PRIMARY KEY,
            workflow_id TEXT NOT NULL REFERENCES workflows(workflow_id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK(kind IN ('trigger','action','condition','transform','delay',
                                                'intake_trigger','data_lookup','decision','hitl_gate',
                                                'document_extract','notification','merge','split',
                                                'agent_dispatch','score')),
            label TEXT,
            config TEXT,
            x REAL DEFAULT 0,
            y REAL DEFAULT 0,
            created_at REAL
        );
        CREATE TABLE IF NOT EXISTS edges (
            edge_id TEXT PRIMARY KEY,
            workflow_id TEXT NOT NULL REFERENCES workflows(workflow_id) ON DELETE CASCADE,
            source_id TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
            target_id TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
            label TEXT,
            created_at REAL
        );
        CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY,
            workflow_id TEXT NOT NULL REFERENCES workflows(workflow_id),
            status TEXT DEFAULT 'pending' CHECK(status IN ('pending','running','completed','failed','cancelled')),
            triggered_by TEXT,
            payload TEXT,
            result TEXT,
            started_at REAL,
            ended_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_nodes_wf ON nodes(workflow_id);
        CREATE INDEX IF NOT EXISTS idx_edges_wf ON edges(workflow_id);
        CREATE INDEX IF NOT EXISTS idx_runs_wf ON runs(workflow_id);

        -- v2: pipeline templates
        CREATE TABLE IF NOT EXISTS pipeline_templates (
            template_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            category TEXT DEFAULT 'general',
            graph_json TEXT NOT NULL,   -- {nodes:[], edges:[]}
            owner_id TEXT,
            created_at REAL
        );

        -- v2: intake documents (light mirror of document_hub, auto-linked)
        CREATE TABLE IF NOT EXISTS documents (
            doc_id TEXT PRIMARY KEY,
            workflow_id TEXT,
            source TEXT DEFAULT 'upload',
            original_name TEXT,
            mime_type TEXT,
            file_size INTEGER,
            file_path TEXT,
            extracted_text TEXT,
            doc_class TEXT DEFAULT 'unknown',
            confidence REAL DEFAULT 0.0,
            status TEXT DEFAULT 'pending' CHECK(status IN ('pending','extracting','review','approved','rejected','archived')),
            feature_json TEXT,
            assigned_to TEXT,
            created_at REAL,
            processed_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_docs_wf ON documents(workflow_id);
        CREATE INDEX IF NOT EXISTS idx_docs_status ON documents(status);

        -- v2: task queue (HITL + agent tasks)
        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            workflow_id TEXT,
            run_id TEXT,
            node_id TEXT,
            task_kind TEXT DEFAULT 'hitl' CHECK(task_kind IN ('hitl','agent','data_entry','validation')),
            title TEXT,
            description TEXT,
            context_json TEXT,
            status TEXT DEFAULT 'open' CHECK(status IN ('open','claimed','resolved','rejected','expired')),
            assigned_to TEXT,
            resolution_json TEXT,
            due_at REAL,
            created_at REAL,
            resolved_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_wf ON tasks(workflow_id);
        CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
        CREATE INDEX IF NOT EXISTS idx_tasks_run ON tasks(run_id);

        -- v2: executions (step-level pipeline runs)
        CREATE TABLE IF NOT EXISTS executions (
            execution_id TEXT PRIMARY KEY,
            workflow_id TEXT NOT NULL,
            run_id TEXT,
            status TEXT DEFAULT 'pending' CHECK(status IN ('pending','running','paused','completed','failed','cancelled')),
            payload TEXT,
            result_summary TEXT,
            started_at REAL,
            ended_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_exec_wf ON executions(workflow_id);

        -- v2: execution steps
        CREATE TABLE IF NOT EXISTS execution_steps (
            step_id TEXT PRIMARY KEY,
            execution_id TEXT NOT NULL REFERENCES executions(execution_id) ON DELETE CASCADE,
            node_id TEXT,
            step_kind TEXT,
            status TEXT DEFAULT 'pending' CHECK(status IN ('pending','running','paused','completed','failed','skipped')),
            input_json TEXT,
            output_json TEXT,
            log TEXT,
            started_at REAL,
            ended_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_steps_exec ON execution_steps(execution_id);

        -- v2: multi-site lookups
        CREATE TABLE IF NOT EXISTS lookups (
            lookup_id TEXT PRIMARY KEY,
            execution_id TEXT,
            node_id TEXT,
            query TEXT,
            sources TEXT,           -- JSON array of source names
            results_json TEXT,      -- JSON array of results
            best_result_idx INTEGER DEFAULT -1,
            scored_by TEXT,
            created_at REAL
        );

        -- v2: decision outcomes
        CREATE TABLE IF NOT EXISTS decisions (
            decision_id TEXT PRIMARY KEY,
            execution_id TEXT,
            node_id TEXT,
            options_json TEXT,
            chosen_idx INTEGER DEFAULT -1,
            chosen_reason TEXT,
            confidence REAL DEFAULT 0.0,
            created_at REAL
        );
        """
    )
    conn.commit()
    conn.close()


# ── Workflows ────────────────────────────────────────────────────────────────

def create_workflow(name, description="", owner_id=None):
    wid = f"wf_{uuid.uuid4().hex[:8]}"
    now = time.time()
    conn = _conn()
    conn.execute(
        "INSERT INTO workflows (workflow_id, name, description, owner_id, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
        (wid, name, description, owner_id, "draft", now, now),
    )
    conn.commit()
    conn.close()
    return wid


def list_workflows(owner_id=None, status=None):
    conn = _conn()
    sql = "SELECT * FROM workflows WHERE 1=1"
    params = []
    if owner_id:
        sql += " AND owner_id=?"
        params.append(owner_id)
    if status:
        sql += " AND status=?"
        params.append(status)
    sql += " ORDER BY updated_at DESC"
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_workflow(workflow_id):
    conn = _conn()
    row = conn.execute("SELECT * FROM workflows WHERE workflow_id=?", (workflow_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def update_workflow(workflow_id, **fields):
    allowed = {"name", "description", "status"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return False
    updates["updated_at"] = time.time()
    cols = ", ".join(f"{k}=?" for k in updates)
    vals = list(updates.values()) + [workflow_id]
    conn = _conn()
    conn.execute(f"UPDATE workflows SET {cols} WHERE workflow_id=?", vals)
    conn.commit()
    conn.close()
    return True


def delete_workflow(workflow_id):
    conn = _conn()
    conn.execute("DELETE FROM workflows WHERE workflow_id=?", (workflow_id,))
    conn.commit()
    conn.close()


# ── Nodes ──────────────────────────────────────────────────────────────────

def add_node(workflow_id, kind, label, config=None, x=0, y=0):
    nid = f"n_{uuid.uuid4().hex[:8]}"
    now = time.time()
    conn = _conn()
    conn.execute(
        "INSERT INTO nodes (node_id, workflow_id, kind, label, config, x, y, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (nid, workflow_id, kind, label, json.dumps(config or {}), x, y, now),
    )
    conn.commit()
    conn.close()
    return nid


def list_nodes(workflow_id):
    conn = _conn()
    rows = conn.execute("SELECT * FROM nodes WHERE workflow_id=?", (workflow_id,)).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["config"] = json.loads(d["config"] or "{}")
        out.append(d)
    return out


def update_node(node_id, **fields):
    allowed = {"label", "config", "x", "y"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if "config" in updates:
        updates["config"] = json.dumps(updates["config"])
    if not updates:
        return False
    cols = ", ".join(f"{k}=?" for k in updates)
    vals = list(updates.values()) + [node_id]
    conn = _conn()
    conn.execute(f"UPDATE nodes SET {cols} WHERE node_id=?", vals)
    conn.commit()
    conn.close()
    return True


def delete_node(node_id):
    conn = _conn()
    conn.execute("DELETE FROM edges WHERE source_id=? OR target_id=?", (node_id, node_id))
    conn.execute("DELETE FROM nodes WHERE node_id=?", (node_id,))
    conn.commit()
    conn.close()


# ── Edges ──────────────────────────────────────────────────────────────────

def add_edge(workflow_id, source_id, target_id, label=None):
    eid = f"e_{uuid.uuid4().hex[:8]}"
    now = time.time()
    conn = _conn()
    conn.execute(
        "INSERT INTO edges (edge_id, workflow_id, source_id, target_id, label, created_at) VALUES (?,?,?,?,?,?)",
        (eid, workflow_id, source_id, target_id, label, now),
    )
    conn.commit()
    conn.close()
    return eid


def list_edges(workflow_id):
    conn = _conn()
    rows = conn.execute("SELECT * FROM edges WHERE workflow_id=?", (workflow_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_edge(edge_id):
    conn = _conn()
    conn.execute("DELETE FROM edges WHERE edge_id=?", (edge_id,))
    conn.commit()
    conn.close()


# ── Runs (legacy) ───────────────────────────────────────────────────────────

def start_run(workflow_id, triggered_by="manual", payload=None):
    rid = f"run_{uuid.uuid4().hex[:8]}"
    now = time.time()
    conn = _conn()
    conn.execute(
        "INSERT INTO runs (run_id, workflow_id, status, triggered_by, payload, started_at) VALUES (?,?,?,?,?,?)",
        (rid, workflow_id, "running", triggered_by, json.dumps(payload or {}), now),
    )
    conn.commit()
    conn.close()
    return rid


def finish_run(run_id, status="completed", result=None):
    now = time.time()
    conn = _conn()
    conn.execute(
        "UPDATE runs SET status=?, result=?, ended_at=? WHERE run_id=?",
        (status, json.dumps(result or {}), now, run_id),
    )
    conn.commit()
    conn.close()


def list_runs(workflow_id=None, limit=50):
    conn = _conn()
    sql = "SELECT * FROM runs"
    params = []
    if workflow_id:
        sql += " WHERE workflow_id=?"
        params.append(workflow_id)
    sql += " ORDER BY started_at DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["payload"] = json.loads(d["payload"] or "{}")
        d["result"] = json.loads(d["result"] or "{}")
        out.append(d)
    return out


# ── Templates ──────────────────────────────────────────────────────────────

def create_template(name, description="", category="general", graph_json=None, owner_id=None):
    tid = f"tpl_{uuid.uuid4().hex[:8]}"
    now = time.time()
    conn = _conn()
    conn.execute(
        "INSERT INTO pipeline_templates (template_id, name, description, category, graph_json, owner_id, created_at) VALUES (?,?,?,?,?,?,?)",
        (tid, name, description, category, json.dumps(graph_json or {"nodes": [], "edges": []}), owner_id, now),
    )
    conn.commit()
    conn.close()
    return tid


def list_templates(category=None, limit=100):
    conn = _conn()
    sql = "SELECT * FROM pipeline_templates WHERE 1=1"
    params = []
    if category:
        sql += " AND category=?"
        params.append(category)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["graph_json"] = json.loads(d["graph_json"] or "{}")
        out.append(d)
    return out


def get_template(template_id):
    conn = _conn()
    row = conn.execute("SELECT * FROM pipeline_templates WHERE template_id=?", (template_id,)).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    d["graph_json"] = json.loads(d["graph_json"] or "{}")
    return d


def delete_template(template_id):
    conn = _conn()
    conn.execute("DELETE FROM pipeline_templates WHERE template_id=?", (template_id,))
    conn.commit()
    conn.close()


# ── Documents ─────────────────────────────────────────────────────────────

def add_document(original_name, mime_type=None, file_size=0, file_path=None,
                 extracted_text=None, workflow_id=None, source="upload"):
    did = f"doc_{uuid.uuid4().hex[:8]}"
    now = time.time()
    conn = _conn()
    conn.execute(
        "INSERT INTO documents (doc_id, workflow_id, source, original_name, mime_type, file_size, file_path, extracted_text, status, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (did, workflow_id, source, original_name, mime_type, file_size, file_path, extracted_text, "pending", now),
    )
    conn.commit()
    conn.close()
    return did


def list_documents(workflow_id=None, status=None, limit=100):
    conn = _conn()
    sql = "SELECT * FROM documents WHERE 1=1"
    params = []
    if workflow_id:
        sql += " AND workflow_id=?"
        params.append(workflow_id)
    if status:
        sql += " AND status=?"
        params.append(status)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["feature_json"] = json.loads(d.get("feature_json") or "{}")
        out.append(d)
    return out


def get_document(doc_id):
    conn = _conn()
    row = conn.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    d["feature_json"] = json.loads(d.get("feature_json") or "{}")
    return d


def update_document(doc_id, **fields):
    allowed = {"workflow_id", "extracted_text", "doc_class", "confidence", "status", "feature_json", "assigned_to", "processed_at"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if "feature_json" in updates:
        updates["feature_json"] = json.dumps(updates["feature_json"])
    if not updates:
        return False
    cols = ", ".join(f"{k}=?" for k in updates)
    vals = list(updates.values()) + [doc_id]
    conn = _conn()
    conn.execute(f"UPDATE documents SET {cols} WHERE doc_id=?", vals)
    conn.commit()
    conn.close()
    return True


# ── Tasks ─────────────────────────────────────────────────────────────────

def create_task(workflow_id=None, run_id=None, node_id=None, task_kind="hitl",
                title="", description="", context=None, assigned_to=None, due_at=None):
    tid = f"task_{uuid.uuid4().hex[:8]}"
    now = time.time()
    conn = _conn()
    conn.execute(
        "INSERT INTO tasks (task_id, workflow_id, run_id, node_id, task_kind, title, description, context_json, status, assigned_to, due_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (tid, workflow_id, run_id, node_id, task_kind, title, description, json.dumps(context or {}), "open", assigned_to, due_at, now),
    )
    conn.commit()
    conn.close()

    # ── P1: northstar score at birth ────────────────────────────────────────
    if _northstar:
        try:
            _northstar.score_task(
                task_id=tid,
                title=title or task_kind,
                description=description,
                scope="automation_graph",
                king_hint=None,  # auto-classify
            )
        except Exception:
            pass  # best-effort; never block task creation

    return tid


def list_tasks(workflow_id=None, run_id=None, status=None, assigned_to=None, limit=200):
    conn = _conn()
    sql = "SELECT * FROM tasks WHERE 1=1"
    params = []
    if workflow_id:
        sql += " AND workflow_id=?"
        params.append(workflow_id)
    if run_id:
        sql += " AND run_id=?"
        params.append(run_id)
    if status:
        sql += " AND status=?"
        params.append(status)
    if assigned_to:
        sql += " AND assigned_to=?"
        params.append(assigned_to)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["context_json"] = json.loads(d.get("context_json") or "{}")
        d["resolution_json"] = json.loads(d.get("resolution_json") or "{}")
        out.append(d)
    return out


def get_task(task_id):
    conn = _conn()
    row = conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    d["context_json"] = json.loads(d.get("context_json") or "{}")
    d["resolution_json"] = json.loads(d.get("resolution_json") or "{}")
    return d


def resolve_task(task_id, status="resolved", resolution=None, assigned_to=None):
    now = time.time()
    conn = _conn()
    res_json = json.dumps(resolution or {})
    conn.execute(
        "UPDATE tasks SET status=?, resolution_json=?, resolved_at=?, assigned_to=COALESCE(?,assigned_to) WHERE task_id=?",
        (status, res_json, now, assigned_to, task_id),
    )
    conn.commit()
    conn.close()


# ── Executions ─────────────────────────────────────────────────────────────

def start_execution(workflow_id, payload=None):
    eid = f"ex_{uuid.uuid4().hex[:8]}"
    now = time.time()
    conn = _conn()
    conn.execute(
        "INSERT INTO executions (execution_id, workflow_id, status, payload, started_at) VALUES (?,?,?,?,?)",
        (eid, workflow_id, "running", json.dumps(payload or {}), now),
    )
    conn.commit()
    conn.close()
    return eid


def get_execution(execution_id):
    conn = _conn()
    row = conn.execute("SELECT * FROM executions WHERE execution_id=?", (execution_id,)).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    d["payload"] = json.loads(d.get("payload") or "{}")
    d["result_summary"] = json.loads(d.get("result_summary") or "{}")
    return d


def list_executions(workflow_id=None, status=None, limit=100):
    conn = _conn()
    sql = "SELECT * FROM executions WHERE 1=1"
    params = []
    if workflow_id:
        sql += " AND workflow_id=?"
        params.append(workflow_id)
    if status:
        sql += " AND status=?"
        params.append(status)
    sql += " ORDER BY started_at DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["payload"] = json.loads(d.get("payload") or "{}")
        d["result_summary"] = json.loads(d.get("result_summary") or "{}")
        out.append(d)
    return out


def update_execution(execution_id, **fields):
    allowed = {"status", "result_summary"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if "result_summary" in updates:
        updates["result_summary"] = json.dumps(updates["result_summary"])
    if not updates:
        return False
    if "status" in updates and updates["status"] in ("completed", "failed", "cancelled"):
        updates["ended_at"] = time.time()
    cols = ", ".join(f"{k}=?" for k in updates)
    vals = list(updates.values()) + [execution_id]
    conn = _conn()
    conn.execute(f"UPDATE executions SET {cols} WHERE execution_id=?", vals)
    conn.commit()
    conn.close()
    return True


# ── Execution Steps ───────────────────────────────────────────────────────

def add_step(execution_id, node_id, step_kind, input_json=None):
    sid = f"st_{uuid.uuid4().hex[:8]}"
    now = time.time()
    conn = _conn()
    conn.execute(
        "INSERT INTO execution_steps (step_id, execution_id, node_id, step_kind, status, input_json, started_at) VALUES (?,?,?,?,?,?,?)",
        (sid, execution_id, node_id, step_kind, "running", json.dumps(input_json or {}), now),
    )
    conn.commit()
    conn.close()
    return sid


def list_steps(execution_id):
    conn = _conn()
    rows = conn.execute("SELECT * FROM execution_steps WHERE execution_id=? ORDER BY started_at", (execution_id,)).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["input_json"] = json.loads(d.get("input_json") or "{}")
        d["output_json"] = json.loads(d.get("output_json") or "{}")
        out.append(d)
    return out


def update_step(step_id, **fields):
    allowed = {"status", "output_json", "log"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if "output_json" in updates:
        updates["output_json"] = json.dumps(updates["output_json"])
    if not updates:
        return False
    if "status" in updates and updates["status"] in ("completed", "failed", "skipped"):
        updates["ended_at"] = time.time()
    cols = ", ".join(f"{k}=?" for k in updates)
    vals = list(updates.values()) + [step_id]
    conn = _conn()
    conn.execute(f"UPDATE execution_steps SET {cols} WHERE step_id=?", vals)
    conn.commit()
    conn.close()
    return True


# ── Lookups ────────────────────────────────────────────────────────────────

def add_lookup(execution_id, node_id, query, sources=None, results_json=None):
    lid = f"lu_{uuid.uuid4().hex[:8]}"
    now = time.time()
    conn = _conn()
    conn.execute(
        "INSERT INTO lookups (lookup_id, execution_id, node_id, query, sources, results_json, created_at) VALUES (?,?,?,?,?,?,?)",
        (lid, execution_id, node_id, query, json.dumps(sources or []), json.dumps(results_json or []), now),
    )
    conn.commit()
    conn.close()
    return lid


def update_lookup(lookup_id, best_result_idx=None, scored_by=None):
    conn = _conn()
    if best_result_idx is not None:
        conn.execute("UPDATE lookups SET best_result_idx=? WHERE lookup_id=?", (best_result_idx, lookup_id))
    if scored_by is not None:
        conn.execute("UPDATE lookups SET scored_by=? WHERE lookup_id=?", (scored_by, lookup_id))
    conn.commit()
    conn.close()


def list_lookups(execution_id=None, node_id=None):
    conn = _conn()
    sql = "SELECT * FROM lookups WHERE 1=1"
    params = []
    if execution_id:
        sql += " AND execution_id=?"
        params.append(execution_id)
    if node_id:
        sql += " AND node_id=?"
        params.append(node_id)
    sql += " ORDER BY created_at DESC"
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["sources"] = json.loads(d.get("sources") or "[]")
        d["results_json"] = json.loads(d.get("results_json") or "[]")
        out.append(d)
    return out


# ── Decisions ─────────────────────────────────────────────────────────────

def add_decision(execution_id, node_id, options_json=None):
    did = f"dec_{uuid.uuid4().hex[:8]}"
    now = time.time()
    conn = _conn()
    conn.execute(
        "INSERT INTO decisions (decision_id, execution_id, node_id, options_json, created_at) VALUES (?,?,?,?,?)",
        (did, execution_id, node_id, json.dumps(options_json or []), now),
    )
    conn.commit()
    conn.close()
    return did


def update_decision(decision_id, chosen_idx=None, chosen_reason=None, confidence=None):
    conn = _conn()
    if chosen_idx is not None:
        conn.execute("UPDATE decisions SET chosen_idx=? WHERE decision_id=?", (chosen_idx, decision_id))
    if chosen_reason is not None:
        conn.execute("UPDATE decisions SET chosen_reason=? WHERE decision_id=?", (chosen_reason, decision_id))
    if confidence is not None:
        conn.execute("UPDATE decisions SET confidence=? WHERE decision_id=?", (confidence, decision_id))
    conn.commit()
    conn.close()


def list_decisions(execution_id=None, node_id=None):
    conn = _conn()
    sql = "SELECT * FROM decisions WHERE 1=1"
    params = []
    if execution_id:
        sql += " AND execution_id=?"
        params.append(execution_id)
    if node_id:
        sql += " AND node_id=?"
        params.append(node_id)
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["options_json"] = json.loads(d.get("options_json") or "[]")
        out.append(d)
    return out


# ── Full graph ─────────────────────────────────────────────────────────────

def get_graph(workflow_id):
    return {
        "workflow": get_workflow(workflow_id),
        "nodes": list_nodes(workflow_id),
        "edges": list_edges(workflow_id),
    }


# ── Init on import ─────────────────────────────────────────────────────────
init()
