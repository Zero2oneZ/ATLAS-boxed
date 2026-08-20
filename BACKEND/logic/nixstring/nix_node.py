"""
nix_node.py — the ONE recursive primitive.

Everything on nixstring is a `nix`: platform, tenant, seller, product, buyer,
lateral business, artifact, deal. A nix is 1-to-many and self-similar — nixstring
contains lyv, lyv contains realtors, a realtor contains a deal, a deal contains a
buyer + laterals + docs + archviz. "Level" is just depth of the PATH, not a type.

    path:  nixstring/lyv/the-decotis-group/14-high-st/you   (== the L0.1.2… address)

Each nix handles its OWN depth-permissions and promotions independently, via the
existing scope dial (scope_gates: -1 hidden · 0 private · 1 shared · 2 public) and
onboarding-as-gate (onboard_scope: onboarding spawns a dyad child locked to the
onboarder). This module adds the two missing pieces:

  1. the recursive NODE tree (parent/path/children) + OWNER TRANSFER (archviz can
     move realtor → homeowner; any nix is transferable).
  2. the .bb HISTORY/CHAIN — every action appends a labelled, content-addressed .bb
     record. The whole site is navigable by path, but each .bb is scope-labelled so
     a viewer only sees what the creator's scope intends. The DEPTH/history still
     shapes the experience; the private problems stay realtor↔enduser.

Reuses (prime directive): scope_gates.set_scope/get_scope/gate/promote_by_virality,
onboard_scope.onboard/get_children.  No raw scope SQL here.
"""
from __future__ import annotations
import json, sqlite3, hashlib, time, sys
from pathlib import Path

_here = Path(__file__).resolve().parent
sys.path.insert(0, str(_here))
import scope_gates as SG          # noqa: E402
import onboard_scope as OB        # noqa: E402

NODES_DB = _here / "nix_nodes.db"
BB_LOG   = _here / "nix_history.bb.jsonl"   # append-only .bb chain

SCOPE_NAME = {-1: "hidden", 0: "private", 1: "shared", 2: "public"}


def _now() -> float: return time.time()
def _cid(o) -> str: return hashlib.sha256(json.dumps(o, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _init():
    c = sqlite3.connect(str(NODES_DB)); cur = c.cursor()
    cur.execute("""CREATE TABLE IF NOT EXISTS nix_nodes(
        path TEXT PRIMARY KEY,          -- nixstring/lyv/the-decotis-group/14-high-st
        parent TEXT,                    -- parent path ('' for root)
        handle TEXT,                    -- @slug
        kind TEXT,                      -- platform|tenant|seller|product|buyer|lateral|artifact|deal
        owner TEXT,                     -- transferable
        created REAL, updated REAL)""")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_nix_parent ON nix_nodes(parent)")
    c.commit(); c.close()
_init()


# ── .bb history / chain (append-only, scope-labelled) ─────────────────────
def bb_append(path: str, kind: str, actor: str, scope: int, label: str = "", body: dict = None) -> dict:
    """Append one .bb record to the chain. `scope` is the visibility of THIS event.
    label is human ('created', 'complaint', 'owner→@homeowner'); body is the payload."""
    rec = {"path": path, "parent": "/".join(path.split("/")[:-1]),
           "kind": kind, "actor": actor, "scope": scope, "scope_name": SCOPE_NAME.get(scope, "?"),
           "label": label, "body": body or {}, "ts": _now()}
    rec["bb"] = _cid(rec)                         # content-addressed id
    rec["tag"] = f"{path}@{SCOPE_NAME.get(scope,'?')}:{kind}"   # the correctly-labelled .bb tag
    with open(BB_LOG, "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")
    return rec


def _read_bb() -> list:
    if not BB_LOG.exists(): return []
    out = []
    for line in BB_LOG.read_text().splitlines():
        if line.strip():
            try: out.append(json.loads(line))
            except Exception: pass
    return out


# ── node CRUD ─────────────────────────────────────────────────────────────
def create_nix(path: str, kind: str, owner: str = "@you", scope: int = 2,
               handle: str = None, public_face: dict = None, private_payload: dict = None) -> dict:
    """Create a nix at `path`. Sets its own scope dial + logs a .bb 'created' event."""
    parent = "/".join(path.split("/")[:-1])
    handle = handle or ("@" + path.split("/")[-1])
    now = _now()
    c = sqlite3.connect(str(NODES_DB)); cur = c.cursor()
    cur.execute("""INSERT INTO nix_nodes(path,parent,handle,kind,owner,created,updated)
        VALUES(?,?,?,?,?,?,?)
        ON CONFLICT(path) DO UPDATE SET kind=excluded.kind, owner=excluded.owner, updated=excluded.updated""",
        (path, parent, handle, kind, owner, now, now))
    c.commit(); c.close()
    SG.set_scope(path, scope, owner=owner, public_face=public_face, private_payload=private_payload)
    bb_append(path, "created", owner, scope, f"{kind} minted", {"handle": handle})
    return get_nix(path)


def get_nix(path: str) -> dict | None:
    c = sqlite3.connect(str(NODES_DB)); c.row_factory = sqlite3.Row
    r = c.execute("SELECT * FROM nix_nodes WHERE path=?", (path,)).fetchone(); c.close()
    if not r: return None
    n = dict(r); n["scope_rec"] = SG.get_scope(path) or {}
    n["scope"] = n["scope_rec"].get("scope", 2)
    return n


def children(path: str) -> list:
    c = sqlite3.connect(str(NODES_DB)); c.row_factory = sqlite3.Row
    rows = [dict(r) for r in c.execute("SELECT * FROM nix_nodes WHERE parent=? ORDER BY created", (path,))]
    c.close()
    for r in rows: r["scope"] = (SG.get_scope(r["path"]) or {}).get("scope", 2)
    return rows


def transfer_owner(path: str, new_owner: str, actor: str) -> dict:
    """Hand a nix to a new owner (archviz realtor → homeowner). Any nix is transferable."""
    n = get_nix(path)
    if not n: return {"error": "unknown nix", "path": path}
    if n["owner"] != actor: return {"error": "only the current owner can transfer", "owner": n["owner"]}
    old = n["owner"]; now = _now()
    c = sqlite3.connect(str(NODES_DB)); c.execute("UPDATE nix_nodes SET owner=?, updated=? WHERE path=?", (new_owner, now, path)); c.commit(); c.close()
    SG.set_scope(path, n["scope"], owner=new_owner)   # scope record follows the owner
    bb_append(path, "transfer", actor, n["scope"], f"owner {old} → {new_owner}", {"from": old, "to": new_owner})
    return {"path": path, "owner": new_owner, "from": old}


# ── the scope resolver: what does THIS viewer see here? ───────────────────
def _access_floor(path: str, viewer: str, role: str = None) -> int:
    """Lowest scope this viewer may see at `path`.
       owner → -1 (everything) · onboarded participant → 0 (their dyad + public/shared)
       · fresh/ground user → 2 (public only)."""
    n = get_nix(path)
    if n and viewer and viewer == n.get("owner"):
        return -1
    # onboarded? did this viewer onboard a dyad child under this node?
    try:
        kids = OB.get_children(path, viewer)  # participant sees only theirs
        if any(k.get("participant") == viewer for k in kids):
            return 0
    except Exception:
        pass
    return 2  # fresh ground user: public face only


def _dyad_children_for(path: str, viewer: str) -> set:
    """child_keys of dyads under `path` that THIS viewer participates in."""
    try:
        return {k.get("child_key") for k in OB.get_children(path, viewer) if k.get("participant") == viewer}
    except Exception:
        return set()


def _visible_private(item_owner: str, viewer: str, path: str, is_owner: bool) -> bool:
    """A private (scope<=0) item is visible only to the node owner, the item's own
    owner, or the viewer's own dyad. Never to a different onboarded party."""
    if is_owner: return True
    if viewer and viewer == item_owner: return True
    if path in _dyad_children_for("/".join(path.split("/")[:-1]), viewer): return True
    return False


def resolve(path: str, viewer: str = "@ground", role: str = None) -> dict:
    """The scoped view. A FRESH user on a realtor listing sees the realtor + a clean
    listing (public face) — NOT the buyer feed, complaints, or private notes. An
    onboarded party sees public + THEIR OWN dyad — not other people's privates. The
    owner sees full depth. Same nix, scoped by who's looking."""
    n = get_nix(path)
    if not n: return {"error": "unknown nix", "path": path}
    is_owner = bool(viewer) and viewer == n["owner"]
    role_label = "owner" if is_owner else ("participant" if _dyad_children_for(path, viewer) else "ground")
    sr = n["scope_rec"]
    face = sr.get("public_face")
    payload = sr.get("private_payload") if is_owner else None   # private notes = owner only
    if isinstance(face, str):
        try: face = json.loads(face)
        except Exception: pass
    if isinstance(payload, str):
        try: payload = json.loads(payload)
        except Exception: pass
    vis_children = []
    for k in children(path):
        if k["scope"] >= 1 or _visible_private(k.get("owner"), viewer, k["path"], is_owner):
            vis_children.append(k)
    return {
        "path": path, "handle": n["handle"], "kind": n["kind"], "owner": n["owner"],
        "scope": n["scope"], "scope_name": SCOPE_NAME.get(n["scope"], "?"),
        "viewer": viewer, "as_role": role_label, "access_name": role_label,
        "face": face, "payload": payload,
        "children": [{"path": k["path"], "handle": k["handle"], "kind": k["kind"], "scope": k["scope"]} for k in vis_children],
        "history": history(path, viewer, role),
    }


def history(path: str, viewer: str = "@ground", role: str = None) -> list:
    """The .bb chain for this node (and descendants), FILTERED to the viewer's scope.
    Public/shared events show to all; private (0) only to owner + that dyad's
    participant; hidden (-1) only to the owner. Navigable, but locked to intent."""
    node = get_nix(path)
    is_owner = bool(node) and viewer == node.get("owner")
    recs = [r for r in _read_bb() if r["path"] == path or r["path"].startswith(path + "/")]
    out = []
    for r in recs:
        s = r.get("scope", 2)
        if s >= 1:                                   # public/shared → everyone
            out.append(r)
        elif is_owner or viewer == r.get("actor"):   # private/hidden → owner or the author
            out.append(r)
    return sorted(out, key=lambda r: r["ts"])


def tree(root: str = "") -> list:
    """Flat list of all nodes (for navigation), any scope — render gates per viewer."""
    c = sqlite3.connect(str(NODES_DB)); c.row_factory = sqlite3.Row
    q = "SELECT path,parent,handle,kind,owner FROM nix_nodes"
    rows = [dict(r) for r in c.execute(q + (" WHERE path LIKE ?" if root else "") + " ORDER BY path",
                                       ((root + "%",) if root else ()))]
    c.close()
    for r in rows: r["scope"] = (SG.get_scope(r["path"]) or {}).get("scope", 2)
    return rows
