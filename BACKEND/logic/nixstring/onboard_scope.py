"""
onboard_scope.py
PLATFORM ARCHITECTURE — Recursive self-gating via onboarding.

This is the ROOT GOVERNANCE LAYER that houses all microscopic use cases.
The insight: the onboarding flow IS the gate.
When a user interacts with a public parent (listing, workflow, app, tool),
the system auto-provisions a private child micro-LLC scoped to
the dyad (user + owner). The parent stays public; children self-gate.

Key concepts:
- parent_key: the public face (scope=2, typically)
- child_key: auto-spawned per interaction (scope=0, dyad)
- role: inferred from launch context (owner | buyer | viewer | admin | agent | member)
- dyad: exactly 2 parties. child is visible only to those 2.
- aggregate: owner sees all children; participant sees only theirs.

Hub-agnostic: applies to lyv (real estate bids), lennox (insurance quotes),
nixstring feed (DM threads), guild tools (private admin logs), and any
future hub. The launch_context + role pair determines scope automatically.
"""

import json, sqlite3, time, hashlib
from pathlib import Path
from scope_gates import set_scope, get_scope, increment_virality, DB_PATH

# ── dyad child registry ──
DYAD_DB = Path(__file__).with_name("onboard_children.db")

def _init_dyad():
    if DYAD_DB.exists(): return
    conn = sqlite3.connect(str(DYAD_DB))
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS children (
            child_key TEXT PRIMARY KEY,
            parent_key TEXT NOT NULL,
            owner TEXT NOT NULL,       -- parent owner
            participant TEXT NOT NULL, -- the user who onboarded
            role TEXT DEFAULT 'buyer', -- owner | buyer | viewer | admin
            scope INTEGER DEFAULT 0,   -- child scope (usually 0 = dyad private)
            payload TEXT,              -- JSON: bid amount, message, docs
            created REAL,
            updated REAL
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS dyad_views (
            user TEXT NOT NULL,
            child_key TEXT NOT NULL,
            last_seen REAL,
            PRIMARY KEY (user, child_key)
        )
    """)
    conn.commit(); conn.close()

_init_dyad()

def _now(): return time.time()
def _hash(*parts): return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]

def _dcc_claim(kind, scope, key, owner, note=""):
    """Emit a DCC high-level order claim (best-effort)."""
    try:
        import subprocess, os
        env = {**os.environ, "DCC_AGENT": owner}
        body = json.dumps({"scope": scope, "key": key, "note": note, "ts": _now()}, default=str)
        subprocess.run(
            ["/data/Projects/ATLAS/bin/dcc", "claim", kind, key, body],
            env=env, capture_output=True, timeout=5, check=False
        )
    except Exception:
        pass

# ── public API ──

def infer_scope(launch_context: str, user_role: str, parent_scope: int = None) -> int:
    """
    Auto-infer the correct scope based on launch context and role.
    launch_context: 'lyv_listing', 'lennox_quote', 'nixstring_feed', 'guild_tool', etc.
    user_role: 'owner', 'buyer', 'viewer', 'admin', 'agent'
    """
    INFERENCE = {
        # context        role      -> scope
        ('lyv_listing',  'owner'):   2,   # public listing
        ('lyv_listing',  'buyer'):   0,   # private dyad bid room
        ('lyv_listing',  'viewer'):  -1,  # hidden (just browsing)
        ('lennox_quote', 'agent'):   1,   # shared within guild
        ('lennox_quote', 'client'):  0,   # private dyad
        ('nixstring_feed','creator'): 2,  # public post
        ('nixstring_feed','engager'): 0,  # private DM thread
        ('guild_tool',   'member'):  1,   # shared
        ('guild_tool',   'admin'):   -1,  # hidden admin log
    }
    key = (launch_context, user_role)
    if key in INFERENCE:
        return INFERENCE[key]
    # fallback: owner/public, participant/private, viewer/hidden
    if user_role == 'owner': return 2
    if user_role in ('buyer','client','engager'): return 0
    return -1


def onboard(parent_key: str, user: str, launch_context: str = "nixstring_feed",
            role: str = None, payload: dict = None) -> dict:
    """
    The core onboarding gate.
    When a user interacts with a public parent, spawn a private child.
    Returns the child_key + inferred scope.
    """
    parent = get_scope(parent_key)
    if not parent:
        return {"error": "parent not found", "parent_key": parent_key}

    inferred_role = role or _infer_role(parent, user)
    inferred_scope = infer_scope(launch_context, inferred_role, parent.get("scope"))

    # generate deterministic child key: hash(parent + user + role)
    child_key = f"{parent_key}#{_hash(parent_key, user, inferred_role)}"

    conn = sqlite3.connect(str(DYAD_DB))
    c = conn.cursor()
    now = _now()
    c.execute("""
        INSERT INTO children (child_key, parent_key, owner, participant, role, scope, payload, created, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(child_key) DO UPDATE SET
            updated=excluded.updated,
            payload=COALESCE(excluded.payload, payload)
    """, (child_key, parent_key, parent.get("owner"), user, inferred_role, inferred_scope,
          json.dumps(payload) if payload else None, now, now))
    conn.commit(); conn.close()

    # register child in scope registry too
    set_scope(child_key, inferred_scope, owner=user, network=parent.get("network"),
              public_face={"parent": parent_key, "role": inferred_role},
              private_payload=payload)

    # emit DCC high-level order claim for onboarding event
    _dcc_claim("onboard", inferred_scope, child_key, user,
               note=f"spawned from {parent_key} via {launch_context} as {inferred_role}")

    # bump parent virality (onboarding = engagement)
    increment_virality(parent_key, delta=1)

    return {
        "child_key": child_key,
        "parent_key": parent_key,
        "role": inferred_role,
        "scope": inferred_scope,
        "owner": parent.get("owner"),
        "participant": user,
        "created": now,
    }


def _infer_role(parent_record: dict, user: str) -> str:
    """Infer role from parent ownership."""
    if parent_record.get("owner") == user:
        return "owner"
    return "buyer"  # default for anyone interacting


def get_children(parent_key: str, viewer: str) -> list:
    """
    Get all child micro-LLCs under a parent.
    If viewer == owner, returns ALL children (aggregate view).
    If viewer == participant, returns only their own children.
    Otherwise returns [].
    """
    conn = sqlite3.connect(str(DYAD_DB))
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT * FROM children WHERE parent_key=?", (parent_key,))
    rows = c.fetchall()
    conn.close()

    parent = get_scope(parent_key)
    is_owner = parent.get("owner") == viewer

    out = []
    for r in rows:
        rec = dict(r)
        # gate: owner sees all; participant sees own; others see nothing
        if is_owner or rec["participant"] == viewer:
            if rec.get("payload"): rec["payload"] = json.loads(rec["payload"])
            out.append(rec)
    return out


def get_aggregate(parent_key: str, owner: str) -> dict:
    """
    Owner's dashboard view: the public parent + all private children.
    This is the 'listing owner sees all bids' view.
    """
    parent = get_scope(parent_key)
    if not parent or parent.get("owner") != owner:
        return {"error": "not owner or parent missing", "parent_key": parent_key}

    children = get_children(parent_key, owner)
    return {
        "parent": parent,
        "child_count": len(children),
        "children": children,
        "total_engagement": parent.get("virality", 0),
    }


def update_child(child_key: str, participant: str, payload: dict) -> dict:
    """
    A participant updates their private child (e.g., submits a bid, uploads doc).
    Only the participant or owner can write.
    """
    conn = sqlite3.connect(str(DYAD_DB))
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT * FROM children WHERE child_key=?", (child_key,))
    row = c.fetchone()
    if not row:
        conn.close()
        return {"error": "child not found", "child_key": child_key}
    rec = dict(row)
    parent = get_scope(rec["parent_key"])
    if participant not in (rec["participant"], parent.get("owner")):
        conn.close()
        return {"error": "not authorized", "child_key": child_key}

    now = _now()
    merged = json.loads(rec["payload"]) if rec.get("payload") else {}
    merged.update(payload)
    c.execute("UPDATE children SET payload=?, updated=? WHERE child_key=?",
              (json.dumps(merged), now, child_key))
    conn.commit(); conn.close()

    # sync to scope registry
    set_scope(child_key, rec["scope"], owner=rec["participant"],
              private_payload=merged)

    return {"child_key": child_key, "updated": now, "payload": merged}


def promote_child_to_shared(child_key: str, owner: str) -> dict:
    """
    Owner can promote a private child bid/conversation to shared (scope=1)
    e.g., 'this bid is now visible to my team'.
    """
    conn = sqlite3.connect(str(DYAD_DB))
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT * FROM children WHERE child_key=?", (child_key,))
    row = c.fetchone()
    if not row:
        conn.close()
        return {"error": "child not found"}
    rec = dict(row)
    parent = get_scope(rec["parent_key"])
    if parent.get("owner") != owner:
        conn.close()
        return {"error": "not owner"}

    c.execute("UPDATE children SET scope=1, updated=? WHERE child_key=?", (_now(), child_key))
    conn.commit(); conn.close()
    set_scope(child_key, 1, owner=rec["participant"])
    return {"child_key": child_key, "scope": 1, "promoted_by": owner}


# ── CLI ──
if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    if cmd == "onboard" and len(sys.argv) >= 4:
        print(json.dumps(onboard(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv)>4 else "nixstring_feed"), indent=2))
    elif cmd == "children" and len(sys.argv) >= 4:
        print(json.dumps(get_children(sys.argv[2], sys.argv[3]), indent=2))
    elif cmd == "aggregate" and len(sys.argv) >= 4:
        print(json.dumps(get_aggregate(sys.argv[2], sys.argv[3]), indent=2))
    elif cmd == "update" and len(sys.argv) >= 5:
        print(json.dumps(update_child(sys.argv[2], sys.argv[3], json.loads(sys.argv[4])), indent=2))
    else:
        print("Usage: python onboard_scope.py [onboard PARENT USER [CONTEXT]|children PARENT VIEWER|aggregate PARENT OWNER|update CHILD PARTICIPANT JSON]")
