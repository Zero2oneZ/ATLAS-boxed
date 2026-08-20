"""branch_ledger — keep unresolved work alive outside the context window.

THE PROBLEM (diagnosed 2026-07-31)

A session opens with one goal, then branches. Debugging the GUI uncovers a
wiring bug, which uncovers a memory leak, which uncovers a git problem. Each
branch steers inference away from the last. The model surfaces four major
tasks, you pick one, it becomes deep and robust — and the other three are
never mentioned again.

They are not dropped because anyone decided to drop them. They are dropped by
COMPACTION, and compaction is BIASED AGAINST UNRESOLVED WORK: finished work
compresses cleanly ("fixed X, committed"), while an open question has no
conclusion to summarize, so it compresses to nothing and is discarded first.
Compaction preferentially destroys exactly what most needs to be remembered.

That is the mechanism behind a codebase where everything is 90% done. Every
abandoned branch was, at the moment it was forgotten, the least summarizable
thing in the window. Later it gets rediscovered out of context and rebuilt
beside the original — duplicate architecture wired to different outputs.

THE FIX

An open branch recorded in SQL survives infinite compaction cycles at zero
token cost, because it does not live in the window at all. Re-injecting one
line per open branch is cheap; losing the branch is not.

Deliberately NOT scored by the model. A model can declare a relevance number
but cannot measure its own attention, and load-bearing structure should not
rest on a generated float. Depth here is counted, not judged:

    turns/artifacts spent · children opened · children still open

Storage is existing tables — `plans` + `plan_steps` (which already carry
parent_step_id, state, evidence_cid) and `nonlinear_links` for scored edges
between branches. No new schema.
"""

import json
import os
import sqlite3
import time

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
DB = os.path.join(ATLAS, "stores", "bot_memory.sqlite")

# `blocked` counts as OPEN. A branch waiting on something else is unresolved —
# treating it as closed is precisely how the four-tasks-one-rabbithole failure
# happens, because the three you parked look finished in every later summary.
OPEN_STATES = ("pending", "in_progress", "blocked")


def _db():
    c = sqlite3.connect(DB, isolation_level=None, timeout=8.0)
    c.row_factory = sqlite3.Row
    return c


def ensure_plan(plan_cid, title, chat_id=None, kind="umbrella"):
    """The umbrella goal a set of branches must resolve back to."""
    c = _db()
    now = time.time()
    row = c.execute("SELECT plan_cid FROM plans WHERE plan_cid=?", (plan_cid,)).fetchone()
    if not row:
        c.execute("""INSERT INTO plans(plan_cid, session_cid, chat_id, kind, title,
                                       status, created_at, updated_at)
                     VALUES(?,?,?,?,?,?,?,?)""",
                  (plan_cid, plan_cid, chat_id, kind, title, "open", now, now))
    c.close()
    return plan_cid


def _slug(s):
    keep = "".join(ch if (ch.isalnum() or ch in " -_") else " " for ch in (s or "").lower())
    return "-".join(keep.split())[:48] or "branch"


def open_branch(plan_cid, title, parent_step_id=None, kind="branch",
                node_path=None, state="pending"):
    """Record that attention forked. Call this AT the fork, not after.

    node_path is NOT NULL by schema, and rightly so — a branch without a scope
    cannot be found again. Derived from the plan and title when not supplied,
    in the same `<root>/<slug>` grammar the rest of the tree uses.
    """
    c = _db()
    now = time.time()
    if not node_path:
        node_path = f"plans/{plan_cid}/{_slug(title)}"
    n = c.execute("SELECT COALESCE(MAX(step_no),0)+1 n FROM plan_steps WHERE plan_cid=?",
                  (plan_cid,)).fetchone()["n"]
    cur = c.execute("""INSERT INTO plan_steps(plan_cid, plan_id, step_no, title, state,
                                              parent_step_id, kind, node_path, ts)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (plan_cid, plan_cid, n, title, state,
                     parent_step_id, kind, node_path, now))
    sid = cur.lastrowid
    c.close()
    return sid


def close_branch(step_id, evidence_cid=None, confirmed_by="tom"):
    """Resolve a branch. Only an explicit close clears it — never a timeout."""
    c = _db()
    c.execute("""UPDATE plan_steps SET state='done', evidence_cid=?, confirmed_by=?
                 WHERE step_id=?""", (evidence_cid, confirmed_by, step_id))
    c.close()
    return {"ok": True, "step_id": step_id}


def link(from_step, to_step, link_type="relates", score=0.5):
    """A scored edge between branches — the non-tree dimension.

    Scores here are asserted by whoever draws the edge (usually a human), not
    introspected by a model. Treated as a hint for ordering, never as truth.
    """
    c = _db()
    c.execute("""INSERT INTO nonlinear_links(from_hash, to_hash, link_type, score, ts)
                 VALUES(?,?,?,?,?)""",
              (f"step:{from_step}", f"step:{to_step}", link_type, score, time.time()))
    c.close()


def _depth_of(rows, sid, seen=None):
    seen = seen or set()
    if sid in seen:
        return 0
    seen.add(sid)
    kids = [r for r in rows if r["parent_step_id"] == sid]
    return 1 + max([_depth_of(rows, k["step_id"], seen) for k in kids], default=0)


def open_branches(plan_cid=None):
    """Everything still unresolved, with COUNTED depth — no model opinion."""
    c = _db()
    q = "SELECT * FROM plan_steps"
    args = ()
    if plan_cid:
        q += " WHERE plan_cid=?"
        args = (plan_cid,)
    rows = [dict(r) for r in c.execute(q, args)]
    c.close()

    out = []
    for r in rows:
        if r["state"] not in OPEN_STATES:
            continue
        kids = [k for k in rows if k["parent_step_id"] == r["step_id"]]
        out.append({
            "step_id": r["step_id"],
            "title": r["title"],
            "kind": r["kind"],
            "parent": r["parent_step_id"],
            "state": r["state"],
            "children": len(kids),
            "children_open": sum(1 for k in kids if k["state"] in OPEN_STATES),
            "depth": _depth_of(rows, r["step_id"]),
            "age_h": round((time.time() - (r["ts"] or time.time())) / 3600, 1),
        })
    # deepest-and-oldest first: the ones compaction would have eaten
    out.sort(key=lambda x: (-x["depth"], -x["age_h"]))
    return out


def north_star(plan_cid, limit=6):
    """One line per open branch — the block re-injected every turn.

    Cheap enough to carry forever, which is the entire point: it costs a few
    dozen tokens and it cannot be compacted away, because it is regenerated
    from SQL rather than remembered from the transcript.
    """
    c = _db()
    p = c.execute("SELECT title FROM plans WHERE plan_cid=?", (plan_cid,)).fetchone()
    c.close()
    branches = open_branches(plan_cid)
    lines = [f"UMBRELLA: {p['title'] if p else plan_cid}"]
    if not branches:
        lines.append("  (no open branches)")
        return "\n".join(lines)

    by_id = {b["step_id"]: b for b in branches}
    # An open branch whose parent is already closed is still a root for display
    # purposes — otherwise resolving a parent silently hides its open children,
    # which is the exact failure this module exists to prevent.
    kids = {}
    roots = []
    for b in branches:
        if b["parent"] in by_id:
            kids.setdefault(b["parent"], []).append(b)
        else:
            roots.append(b)

    shown = [0]

    def emit(b, depth):
        if shown[0] >= limit:
            return
        shown[0] += 1
        pad = "  " * depth
        openk = f" · {b['children_open']} open children" if b["children_open"] else ""
        lines.append(f"{pad}└─ [{b['step_id']}] {b['title']}  "
                     f"({b['state']} {b['age_h']}h{openk})")
        for k in sorted(kids.get(b["step_id"], []), key=lambda x: x["step_id"]):
            emit(k, depth + 1)

    for r in roots:
        emit(r, 0)

    extra = len(branches) - shown[0]
    if extra > 0:
        lines.append(f"  … and {extra} more open — absence here is not resolution")
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "show"
    plan = sys.argv[2] if len(sys.argv) > 2 else None
    if cmd == "show":
        print(north_star(plan) if plan else json.dumps(open_branches(), indent=2))
    elif cmd == "open":
        print(open_branch(plan, sys.argv[3],
                          int(sys.argv[4]) if len(sys.argv) > 4 else None))
    elif cmd == "close":
        print(json.dumps(close_branch(int(sys.argv[2]))))
