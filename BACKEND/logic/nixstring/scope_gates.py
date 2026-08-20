"""
scope_gates.py
PLATFORM ARCHITECTURE — Parent scope registry for the nixstring recursive micro-LLC system.

This is NOT a real-estate feature. It is the ROOT GOVERNANCE LAYER that every hub,
tool, and entity in nixstring inherits. Every parent entity is a micro-LLC with a
4-state visibility dial:
  -1 = hidden   (owner only, no index)
   0 = private  (dyad / chained to owner, not indexed)
   1 = shared   (visible to guild/network members, guild-searchable)
   2 = public   (full public index, onboarding face active)

The chain-break between packages is a scope boundary.
Crossing it requires gate negotiation if scopes don't match.

Applies to: lyv listings, lennox quotes, nixstring feed posts, guild tools,
            media workflows, app cards, group chats — any entity that computes.

Persistence: SQLite (scope_registry.db) + JSONL append-only claims.
No raw SQL outside this module — use the gate() and set_scope() APIs.
"""

import json, sqlite3, hashlib, os, time
from pathlib import Path

DB_PATH = Path(__file__).with_name("scope_registry.db")
CLAIMS_PATH = Path(__file__).with_name("scope_claims.jsonl")

DEFAULT_NETWORK = "guild-default"

# ── init ──
def _init():
    if DB_PATH.exists(): return
    conn = sqlite3.connect(str(DB_PATH))
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS scopes (
            key TEXT PRIMARY KEY,
            scope INTEGER DEFAULT 0,  -- -1|0|1|2
            owner TEXT NOT NULL,
            network TEXT DEFAULT 'guild-default',
            public_face TEXT,          -- JSON teaser
            private_payload TEXT,      -- JSON full data
            created REAL,              -- unix timestamp
            updated REAL,
            virality INTEGER DEFAULT 0   -- share count / engagement score
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS boundaries (
            from_key TEXT,
            to_key TEXT,
            status TEXT DEFAULT 'open',  -- open|pending|closed
            negotiated_scope INTEGER,
            PRIMARY KEY (from_key, to_key)
        )
    """)
    conn.commit(); conn.close()

_init()

# ── helpers ──
def _now(): return time.time()
def _cid(obj): return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:16]

def _claim(kind, scope, key, owner, note=""):
    # local append-only log
    line = json.dumps({"t": _now(), "kind": kind, "scope": scope, "key": key, "owner": owner, "note": note}, default=str)
    with open(CLAIMS_PATH, "a") as f: f.write(line + "\n")
    # DCC high-level order emission (best-effort)
    try:
        import subprocess, os
        env = {**os.environ, "DCC_AGENT": owner}
        body = json.dumps({"scope": scope, "key": key, "note": note, "ts": _now()}, default=str)
        subprocess.run(
            ["/data/Projects/ATLAS/bin/dcc", "claim", kind, key, body],
            env=env, capture_output=True, timeout=5, check=False
        )
    except Exception:
        pass  # DCC is best-effort; local log is source of truth

# ── public API ──

def get_scope(key: str) -> dict:
    """Return full scope record for a key."""
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT * FROM scopes WHERE key=?", (key,))
    row = c.fetchone()
    conn.close()
    return dict(row) if row else {}


def set_scope(key: str, scope: int, owner: str = "@you", network: str = None, public_face: dict = None, private_payload: dict = None) -> dict:
    """
    Set the scope gate for a micro-LLC.
    scope must be -1, 0, 1, or 2.
    Emits an append-only claim to scope_claims.jsonl.
    """
    assert scope in (-1, 0, 1, 2), "scope must be -1, 0, 1, or 2"
    net = network or DEFAULT_NETWORK
    now = _now()
    conn = sqlite3.connect(str(DB_PATH))
    c = conn.cursor()
    c.execute("""
        INSERT INTO scopes (key, scope, owner, network, public_face, private_payload, created, updated, virality)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
        ON CONFLICT(key) DO UPDATE SET
            scope=excluded.scope,
            network=excluded.network,
            public_face=excluded.public_face,
            private_payload=excluded.private_payload,
            updated=excluded.updated
    """, (key, scope, owner, net,
          json.dumps(public_face) if public_face else None,
          json.dumps(private_payload) if private_payload else None,
          now, now))
    conn.commit(); conn.close()
    _claim("scope_set", scope, key, owner)
    return {"key": key, "scope": scope, "owner": owner, "network": net, "cid": _cid({"key": key, "scope": scope, "t": now})}


def promote_by_virality(key: str, threshold: int = 3) -> dict:
    """
    If a micro-LLC has been shared >= threshold times, auto-suggest promotion.
    Returns the suggested next scope (or current if no promotion).
    """
    rec = get_scope(key)
    if not rec:
        return {"error": "unknown key", "key": key}
    vir = rec.get("virality", 0)
    cur = rec.get("scope", 0)
    if cur >= 2:
        return {"key": key, "scope": cur, "promoted": False, "reason": "already public"}
    if vir < threshold:
        return {"key": key, "scope": cur, "promoted": False, "reason": f"virality {vir} < {threshold}"}
    nxt = cur + 1
    set_scope(key, nxt, rec.get("owner", "@you"), rec.get("network"))
    return {"key": key, "scope": nxt, "promoted": True, "previous": cur, "virality": vir}


def gate(from_key: str, to_key: str, from_scope: int = None, to_scope: int = None) -> dict:
    """
    Negotiate crossing a scope boundary (chain-break).
    If from_scope >= to_scope, gate opens automatically.
    If from_scope < to_scope, returns a pending boundary that needs owner approval.
    """
    fs = from_scope if from_scope is not None else (get_scope(from_key).get("scope") or 0)
    ts = to_scope if to_scope is not None else (get_scope(to_key).get("scope") or 0)
    status = "open" if fs >= ts else "pending"
    negotiated = fs if status == "open" else None
    conn = sqlite3.connect(str(DB_PATH))
    c = conn.cursor()
    c.execute("""
        INSERT INTO boundaries (from_key, to_key, status, negotiated_scope)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(from_key, to_key) DO UPDATE SET
            status=excluded.status,
            negotiated_scope=excluded.negotiated_scope
    """, (from_key, to_key, status, negotiated))
    conn.commit(); conn.close()
    _claim("gate", f"{fs}->{ts}", f"{from_key}|{to_key}", "@system", status)
    return {"from": from_key, "to": to_key, "from_scope": fs, "to_scope": ts, "status": status, "negotiated_scope": negotiated}


def list_public(network: str = None) -> list:
    """Return all public (scope=2) micro-LLCs, optionally filtered by network."""
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    if network:
        c.execute("SELECT * FROM scopes WHERE scope=2 AND network=? ORDER BY virality DESC", (network,))
    else:
        c.execute("SELECT * FROM scopes WHERE scope=2 ORDER BY virality DESC")
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    for r in rows:
        if r.get("public_face"): r["public_face"] = json.loads(r["public_face"])
        if r.get("private_payload"): r["private_payload"] = json.loads(r["private_payload"])
    return rows


def list_by_owner(owner: str) -> list:
    """Return all micro-LLCs owned by a user, any scope."""
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT * FROM scopes WHERE owner=? ORDER BY updated DESC", (owner,))
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    return rows


def increment_virality(key: str, delta: int = 1) -> dict:
    """Bump the virality score of a micro-LLC (called on share/repost)."""
    conn = sqlite3.connect(str(DB_PATH))
    c = conn.cursor()
    c.execute("UPDATE scopes SET virality = virality + ? WHERE key=?", (delta, key))
    conn.commit(); conn.close()
    _claim("virality", delta, key, "@system")
    return {"key": key, "delta": delta}


def delete_hidden(key: str, owner: str) -> dict:
    """
    Permanently remove a hidden (-1) micro-LLC.
    Non-hidden keys are protected — must demote to -1 first.
    """
    rec = get_scope(key)
    if not rec:
        return {"error": "unknown key", "key": key}
    if rec.get("scope", 0) != -1:
        return {"error": "scope != -1. demote to hidden before delete.", "key": key, "scope": rec["scope"]}
    if rec.get("owner") != owner:
        return {"error": "not owner", "key": key}
    conn = sqlite3.connect(str(DB_PATH))
    c = conn.cursor()
    c.execute("DELETE FROM scopes WHERE key=?", (key,))
    conn.commit(); conn.close()
    _claim("delete", -1, key, owner)
    return {"key": key, "deleted": True}


# ── CLI / test ──
if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "status":
        conn = sqlite3.connect(str(DB_PATH))
        c = conn.cursor()
        c.execute("SELECT scope, COUNT(*) FROM scopes GROUP BY scope")
        for row in c.fetchall(): print(f"scope {row[0]:2d}: {row[1]} LLCs")
        conn.close()
    elif cmd == "set" and len(sys.argv) >= 4:
        print(set_scope(sys.argv[2], int(sys.argv[3])))
    elif cmd == "get" and len(sys.argv) >= 3:
        print(json.dumps(get_scope(sys.argv[2]), indent=2))
    elif cmd == "public":
        for item in list_public(): print(item["key"], item["owner"], item["network"])
    elif cmd == "gate" and len(sys.argv) >= 5:
        print(gate(sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5])))
    else:
        print("Usage: python scope_gates.py [status|set KEY SCOPE|get KEY|public|gate FROM TO FS TS]")
