"""graph_store.py — Non-linear decision graph engine for 3xonnel.com.

Tables:
  x3xonnel_graphs         decision graphs (DAGs with conditional edges)
  x3xonnel_nodes          nodes within a graph (question, action, branch, terminal)
  x3xonnel_edges          edges with condition predicates
  x3xonnel_sessions       user traversal sessions through a graph
  x3xonnel_session_path   step-by-step path taken
  x3xonnel_agents         registered AI agents bound to graph lanes
"""
from __future__ import annotations

import datetime
import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores"
DB_PATH = DB_DIR / "3xonnel.sqlite"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conn(row_factory: bool = True) -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=15)
    if row_factory:
        c.row_factory = sqlite3.Row
    return c


def init_schema():
    """Idempotent schema creation."""
    c = _conn(row_factory=False)
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS x3xonnel_graphs (
            graph_id TEXT PRIMARY KEY,
            slug TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            description TEXT,
            version INTEGER DEFAULT 1,
            status TEXT DEFAULT 'draft',
            owner_email TEXT,
            tags TEXT,
            root_node_id TEXT,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_3x_graphs_slug ON x3xonnel_graphs(slug);
        CREATE INDEX IF NOT EXISTS idx_3x_graphs_status ON x3xonnel_graphs(status);

        CREATE TABLE IF NOT EXISTS x3xonnel_nodes (
            node_id TEXT PRIMARY KEY,
            graph_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            label TEXT NOT NULL,
            content TEXT,
            config_json TEXT,
            sort_order INTEGER DEFAULT 0,
            x REAL,
            y REAL,
            created_at TEXT,
            FOREIGN KEY (graph_id) REFERENCES x3xonnel_graphs(graph_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_3x_nodes_graph ON x3xonnel_nodes(graph_id);

        CREATE TABLE IF NOT EXISTS x3xonnel_edges (
            edge_id TEXT PRIMARY KEY,
            graph_id TEXT NOT NULL,
            from_node_id TEXT NOT NULL,
            to_node_id TEXT NOT NULL,
            label TEXT,
            condition_json TEXT,
            probability REAL,
            sort_order INTEGER DEFAULT 0,
            created_at TEXT,
            FOREIGN KEY (graph_id) REFERENCES x3xonnel_graphs(graph_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_3x_edges_from ON x3xonnel_edges(from_node_id);
        CREATE INDEX IF NOT EXISTS idx_3x_edges_to ON x3xonnel_edges(to_node_id);

        CREATE TABLE IF NOT EXISTS x3xonnel_sessions (
            session_id TEXT PRIMARY KEY,
            graph_id TEXT NOT NULL,
            user_email TEXT,
            status TEXT DEFAULT 'active',
            current_node_id TEXT,
            context_json TEXT,
            result_json TEXT,
            created_at TEXT,
            updated_at TEXT,
            FOREIGN KEY (graph_id) REFERENCES x3xonnel_graphs(graph_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_3x_sessions_graph ON x3xonnel_sessions(graph_id);
        CREATE INDEX IF NOT EXISTS idx_3x_sessions_user ON x3xonnel_sessions(user_email);

        CREATE TABLE IF NOT EXISTS x3xonnel_session_path (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            node_id TEXT NOT NULL,
            edge_id TEXT,
            choice_label TEXT,
            context_snapshot TEXT,
            agent_id TEXT,
            ts TEXT,
            FOREIGN KEY (session_id) REFERENCES x3xonnel_sessions(session_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_3x_path_session ON x3xonnel_session_path(session_id);

        CREATE TABLE IF NOT EXISTS x3xonnel_agents (
            agent_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT DEFAULT 'llm',
            model TEXT,
            system_prompt TEXT,
            tools_json TEXT,
            status TEXT DEFAULT 'active',
            created_at TEXT
        );
        """
    )
    c.commit()
    c.close()


def row_to_dict(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in row.keys()}


# ── graphs ───────────────────────────────────────────────────────────

def create_graph(data: dict) -> dict:
    init_schema()
    gid = data.get("graph_id") or ("GR-" + uuid.uuid4().hex[:12].upper())
    now = _now()
    c = _conn(row_factory=False)
    c.execute(
        "INSERT INTO x3xonnel_graphs (graph_id, slug, name, description, version, status, owner_email, tags, root_node_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (gid, data["slug"], data["name"], data.get("description"), data.get("version", 1), data.get("status", "draft"),
         data.get("owner_email"), data.get("tags"), data.get("root_node_id"), now, now),
    )
    c.commit()
    c.close()
    return {"ok": True, "graph_id": gid}


def get_graph(graph_id: str) -> dict | None:
    init_schema()
    c = _conn()
    row = c.execute("SELECT * FROM x3xonnel_graphs WHERE graph_id=?", (graph_id,)).fetchone()
    if not row:
        c.close()
        return None
    g = row_to_dict(row)
    g["nodes"] = [row_to_dict(r) for r in c.execute("SELECT * FROM x3xonnel_nodes WHERE graph_id=? ORDER BY sort_order", (graph_id,)).fetchall()]
    g["edges"] = [row_to_dict(r) for r in c.execute("SELECT * FROM x3xonnel_edges WHERE graph_id=? ORDER BY sort_order", (graph_id,)).fetchall()]
    c.close()
    return g


def get_graph_by_slug(slug: str) -> dict | None:
    init_schema()
    c = _conn()
    row = c.execute("SELECT graph_id FROM x3xonnel_graphs WHERE slug=?", (slug,)).fetchone()
    c.close()
    if not row:
        return None
    return get_graph(row["graph_id"])


def list_graphs(status: str | None = None, tag: str | None = None) -> list[dict]:
    init_schema()
    c = _conn()
    q = "SELECT * FROM x3xonnel_graphs WHERE 1=1"
    vals = []
    if status:
        q += " AND status=?"
        vals.append(status)
    if tag:
        q += " AND tags LIKE ?"
        vals.append(f"%{tag}%")
    q += " ORDER BY updated_at DESC"
    rows = c.execute(q, vals).fetchall()
    out = [row_to_dict(r) for r in rows]
    c.close()
    return out


def update_graph(graph_id: str, data: dict) -> dict:
    init_schema()
    allowed = {"name", "description", "version", "status", "owner_email", "tags", "root_node_id"}
    updates = {k: v for k, v in data.items() if k in allowed}
    if not updates:
        return {"ok": False, "error": "no updatable fields"}
    updates["updated_at"] = _now()
    cols = ", ".join(f"{k}=?" for k in updates.keys())
    vals = list(updates.values()) + [graph_id]
    c = _conn(row_factory=False)
    c.execute(f"UPDATE x3xonnel_graphs SET {cols} WHERE graph_id=?", vals)
    c.commit()
    changed = c.total_changes
    c.close()
    return {"ok": True, "updated": changed}


def delete_graph(graph_id: str) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    c.execute("DELETE FROM x3xonnel_graphs WHERE graph_id=?", (graph_id,))
    c.commit()
    changed = c.total_changes
    c.close()
    return {"ok": True, "deleted": changed}


# ── nodes ────────────────────────────────────────────────────────────

def create_node(graph_id: str, data: dict) -> dict:
    init_schema()
    nid = data.get("node_id") or ("N-" + uuid.uuid4().hex[:10].upper())
    now = _now()
    c = _conn(row_factory=False)
    c.execute(
        "INSERT INTO x3xonnel_nodes (node_id, graph_id, kind, label, content, config_json, sort_order, x, y, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (nid, graph_id, data["kind"], data["label"], data.get("content"), json.dumps(data.get("config", {})),
         data.get("sort_order", 0), data.get("x"), data.get("y"), now),
    )
    c.commit()
    c.close()
    return {"ok": True, "node_id": nid}


def update_node(node_id: str, data: dict) -> dict:
    init_schema()
    allowed = {"kind", "label", "content", "sort_order", "x", "y"}
    updates = {k: v for k, v in data.items() if k in allowed}
    if "config" in data:
        updates["config_json"] = json.dumps(data["config"])
    if not updates:
        return {"ok": False, "error": "no updatable fields"}
    cols = ", ".join(f"{k}=?" for k in updates.keys())
    vals = list(updates.values()) + [node_id]
    c = _conn(row_factory=False)
    c.execute(f"UPDATE x3xonnel_nodes SET {cols} WHERE node_id=?", vals)
    c.commit()
    c.close()
    return {"ok": True}


def delete_node(node_id: str) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    c.execute("DELETE FROM x3xonnel_nodes WHERE node_id=?", (node_id,))
    c.commit()
    c.close()
    return {"ok": True}


# ── edges ────────────────────────────────────────────────────────────

def create_edge(graph_id: str, data: dict) -> dict:
    init_schema()
    eid = data.get("edge_id") or ("E-" + uuid.uuid4().hex[:10].upper())
    now = _now()
    c = _conn(row_factory=False)
    c.execute(
        "INSERT INTO x3xonnel_edges (edge_id, graph_id, from_node_id, to_node_id, label, condition_json, probability, sort_order, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (eid, graph_id, data["from_node_id"], data["to_node_id"], data.get("label"), json.dumps(data.get("condition", {})),
         data.get("probability", 1.0), data.get("sort_order", 0), now),
    )
    c.commit()
    c.close()
    return {"ok": True, "edge_id": eid}


def delete_edge(edge_id: str) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    c.execute("DELETE FROM x3xonnel_edges WHERE edge_id=?", (edge_id,))
    c.commit()
    c.close()
    return {"ok": True}


# ── sessions ─────────────────────────────────────────────────────────

def create_session(graph_id: str, user_email: str | None = None, context: dict | None = None) -> dict:
    init_schema()
    sid = "SX-" + uuid.uuid4().hex[:16].upper()
    now = _now()
    # Resolve root node
    g = get_graph(graph_id)
    root = g.get("root_node_id") if g else None
    if not root and g and g.get("nodes"):
        root = g["nodes"][0]["node_id"]
    c = _conn(row_factory=False)
    c.execute(
        "INSERT INTO x3xonnel_sessions (session_id, graph_id, user_email, status, current_node_id, context_json, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        (sid, graph_id, user_email, "active", root, json.dumps(context or {}), now, now),
    )
    c.commit()
    c.close()
    return {"ok": True, "session_id": sid, "current_node_id": root}


def get_session(session_id: str) -> dict | None:
    init_schema()
    c = _conn()
    row = c.execute("SELECT * FROM x3xonnel_sessions WHERE session_id=?", (session_id,)).fetchone()
    if not row:
        c.close()
        return None
    s = row_to_dict(row)
    try:
        s["context"] = json.loads(s.pop("context_json", "{}") or "{}")
    except Exception:
        s["context"] = {}
    try:
        s["result"] = json.loads(s.pop("result_json", "{}") or "{}")
    except Exception:
        s["result"] = {}
    s["path"] = [row_to_dict(r) for r in c.execute("SELECT * FROM x3xonnel_session_path WHERE session_id=? ORDER BY id", (session_id,)).fetchall()]
    c.close()
    return s


def advance_session(session_id: str, edge_id: str, choice_label: str | None = None, agent_id: str | None = None) -> dict:
    """Move session along an edge to the next node."""
    init_schema()
    sess = get_session(session_id)
    if not sess:
        return {"ok": False, "error": "session not found"}
    c = _conn(row_factory=False)
    # Get edge
    edge = c.execute("SELECT * FROM x3xonnel_edges WHERE edge_id=?", (edge_id,)).fetchone()
    if not edge:
        c.close()
        return {"ok": False, "error": "edge not found"}
    to_node = edge[3]
    now = _now()
    # Record path
    c.execute(
        "INSERT INTO x3xonnel_session_path (session_id, node_id, edge_id, choice_label, context_snapshot, agent_id, ts) VALUES (?,?,?,?,?,?,?)",
        (session_id, sess["current_node_id"], edge_id, choice_label or edge[4], json.dumps(sess.get("context", {})), agent_id, now),
    )
    # Update session
    c.execute(
        "UPDATE x3xonnel_sessions SET current_node_id=?, updated_at=? WHERE session_id=?",
        (to_node, now, session_id),
    )
    c.commit()
    c.close()
    return {"ok": True, "current_node_id": to_node}


def update_session_context(session_id: str, context: dict) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    now = _now()
    c.execute(
        "UPDATE x3xonnel_sessions SET context_json=?, updated_at=? WHERE session_id=?",
        (json.dumps(context), now, session_id),
    )
    c.commit()
    c.close()
    return {"ok": True}


def terminate_session(session_id: str, result: dict) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    now = _now()
    c.execute(
        "UPDATE x3xonnel_sessions SET status='completed', result_json=?, updated_at=? WHERE session_id=?",
        (json.dumps(result), now, session_id),
    )
    c.commit()
    c.close()
    return {"ok": True}


# ── agents ───────────────────────────────────────────────────────────

def create_agent(data: dict) -> dict:
    init_schema()
    aid = data.get("agent_id") or ("AG-" + uuid.uuid4().hex[:10].upper())
    now = _now()
    c = _conn(row_factory=False)
    c.execute(
        "INSERT INTO x3xonnel_agents (agent_id, name, kind, model, system_prompt, tools_json, status, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (aid, data["name"], data.get("kind", "llm"), data.get("model"), data.get("system_prompt"), json.dumps(data.get("tools", [])),
         data.get("status", "active"), now),
    )
    c.commit()
    c.close()
    return {"ok": True, "agent_id": aid}


def list_agents(status: str | None = None) -> list[dict]:
    init_schema()
    c = _conn()
    q = "SELECT * FROM x3xonnel_agents WHERE 1=1"
    vals = []
    if status:
        q += " AND status=?"
        vals.append(status)
    q += " ORDER BY created_at DESC"
    rows = c.execute(q, vals).fetchall()
    out = [row_to_dict(r) for r in rows]
    c.close()
    return out


# ── workspaces (teams) ─────────────────────────────────────────────────

def init_workspace_schema():
    """Add workspace + comment tables if not present."""
    c = _conn(row_factory=False)
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS x3xonnel_workspaces (
            workspace_id TEXT PRIMARY KEY,
            slug TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            description TEXT,
            owner_email TEXT,
            member_emails TEXT,
            status TEXT DEFAULT 'active',
            created_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS x3xonnel_graph_shares (
            graph_id TEXT NOT NULL,
            workspace_id TEXT NOT NULL,
            permission TEXT DEFAULT 'read',
            shared_by TEXT,
            shared_at TEXT,
            PRIMARY KEY (graph_id, workspace_id)
        );
        CREATE TABLE IF NOT EXISTS x3xonnel_node_comments (
            comment_id TEXT PRIMARY KEY,
            node_id TEXT NOT NULL,
            graph_id TEXT NOT NULL,
            author_email TEXT,
            body TEXT,
            category TEXT DEFAULT 'note',
            status TEXT DEFAULT 'open',
            created_at TEXT,
            updated_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_3x_comments_node ON x3xonnel_node_comments(node_id);
        CREATE TABLE IF NOT EXISTS x3xonnel_graph_versions (
            version_id TEXT PRIMARY KEY,
            graph_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            snapshot_json TEXT NOT NULL,
            changelog TEXT,
            created_by TEXT,
            created_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_3x_versions_graph ON x3xonnel_graph_versions(graph_id);
        """
    )
    c.commit()
    c.close()


def create_workspace(data: dict) -> dict:
    init_workspace_schema()
    wid = data.get("workspace_id") or ("WS-" + uuid.uuid4().hex[:10].upper())
    now = _now()
    c = _conn(row_factory=False)
    c.execute(
        "INSERT INTO x3xonnel_workspaces (workspace_id, slug, name, description, owner_email, member_emails, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (wid, data["slug"], data["name"], data.get("description"), data.get("owner_email"),
         json.dumps(data.get("members", [])), data.get("status", "active"), now, now),
    )
    c.commit()
    c.close()
    return {"ok": True, "workspace_id": wid}


def list_workspaces(owner_email=None, member_email=None) -> list[dict]:
    init_workspace_schema()
    c = _conn()
    q = "SELECT * FROM x3xonnel_workspaces WHERE status='active'"
    vals = []
    if owner_email:
        q += " AND owner_email=?"
        vals.append(owner_email)
    if member_email:
        q += " AND member_emails LIKE ?"
        vals.append(f"%{member_email}%")
    q += " ORDER BY updated_at DESC"
    rows = c.execute(q, vals).fetchall()
    out = []
    for r in rows:
        d = row_to_dict(r)
        try: d["members"] = json.loads(d.get("member_emails", "[]") or "[]")
        except Exception: d["members"] = []
        out.append(d)
    c.close()
    return out


def share_graph(graph_id: str, workspace_id: str, permission="read", shared_by="") -> dict:
    init_workspace_schema()
    c = _conn(row_factory=False)
    c.execute(
        "INSERT OR REPLACE INTO x3xonnel_graph_shares (graph_id, workspace_id, permission, shared_by, shared_at) VALUES (?,?,?,?,?)",
        (graph_id, workspace_id, permission, shared_by, _now()),
    )
    c.commit()
    c.close()
    return {"ok": True}


def list_graphs_for_workspace(workspace_id: str) -> list[dict]:
    init_workspace_schema()
    c = _conn()
    rows = c.execute(
        "SELECT g.* FROM x3xonnel_graphs g JOIN x3xonnel_graph_shares s ON g.graph_id=s.graph_id WHERE s.workspace_id=? ORDER BY g.updated_at DESC",
        (workspace_id,),
    ).fetchall()
    out = [row_to_dict(r) for r in rows]
    c.close()
    return out


# ── node comments / annotations ──────────────────────────────────────

def add_comment(node_id: str, graph_id: str, author_email: str, body: str, category="note") -> dict:
    init_workspace_schema()
    cid = "CM-" + uuid.uuid4().hex[:10].upper()
    now = _now()
    c = _conn(row_factory=False)
    c.execute(
        "INSERT INTO x3xonnel_node_comments (comment_id, node_id, graph_id, author_email, body, category, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (cid, node_id, graph_id, author_email, body, category, "open", now, now),
    )
    c.commit()
    c.close()
    return {"ok": True, "comment_id": cid}


def list_comments(node_id=None, graph_id=None, status=None) -> list[dict]:
    init_workspace_schema()
    c = _conn()
    clauses, vals = [], []
    if node_id: clauses.append("node_id=?"); vals.append(node_id)
    if graph_id: clauses.append("graph_id=?"); vals.append(graph_id)
    if status:   clauses.append("status=?"); vals.append(status)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    rows = c.execute(f"SELECT * FROM x3xonnel_node_comments {where} ORDER BY created_at DESC", vals).fetchall()
    out = [row_to_dict(r) for r in rows]
    c.close()
    return out


def update_comment(comment_id: str, status: str) -> dict:
    init_workspace_schema()
    c = _conn(row_factory=False)
    c.execute("UPDATE x3xonnel_node_comments SET status=?, updated_at=? WHERE comment_id=?", (status, _now(), comment_id))
    c.commit()
    c.close()
    return {"ok": True}


# ── graph versions / forks ───────────────────────────────────────────

def save_version(graph_id: str, created_by: str = "", changelog: str = "") -> dict:
    init_workspace_schema()
    g = get_graph(graph_id)
    if not g:
        return {"ok": False, "error": "graph not found"}
    vid = "V-" + uuid.uuid4().hex[:10].upper()
    c = _conn(row_factory=False)
    row = c.execute("SELECT MAX(version) FROM x3xonnel_graph_versions WHERE graph_id=?", (graph_id,)).fetchone()
    ver = (row[0] or 0) + 1
    c.execute(
        "INSERT INTO x3xonnel_graph_versions (version_id, graph_id, version, snapshot_json, changelog, created_by, created_at) VALUES (?,?,?,?,?,?,?)",
        (vid, graph_id, ver, json.dumps(g), changelog, created_by, _now()),
    )
    c.commit()
    c.close()
    return {"ok": True, "version_id": vid, "version": ver}


def list_versions(graph_id: str) -> list[dict]:
    init_workspace_schema()
    c = _conn()
    rows = c.execute("SELECT * FROM x3xonnel_graph_versions WHERE graph_id=? ORDER BY version DESC", (graph_id,)).fetchall()
    out = [row_to_dict(r) for r in rows]
    c.close()
    return out
