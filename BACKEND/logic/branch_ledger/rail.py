"""rail — each rail item collapses into its own hierarchy.

THE SHAPE (2026-08-01)

    Projects  = collections of chats, tools and outputs
    Chats     = a tree of the sessions that assembled them and the actions taken
    Build     = branches, grouped by the kind of work
    System    = the reflection: memory nodes, anchors, registry

The shelf previously rendered 8 hardcoded branches over 18 aggregate feeds, 10
of which return zero rows. This composes hierarchies from state that exists, so
a collapsed row is collapsed because it has children, not because it is a
placeholder for a feature with no data.

TYPE IS ENCODED ONCE. Every row carries a `type`, and TYPES maps type → icon +
colour + rank. One table, so a session kind cannot be blue in one branch and
green in another, and re-ordering is a sort on `rank` rather than a rewrite.

Colours are SEMANTIC NAMES, not hex. The GUI owns the palette; this owns the
meaning. A backend that ships hex has decided the theme for every surface that
ever reads it.
"""

import json
import re
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
DB = os.path.join(ATLAS, "stores", "bot_memory.sqlite")

# type → (icon, semantic colour, rank). Rank is the default ordering within a
# group; the GUI may re-order, but this is what "sensible" looks like unasked.
TYPES = {
    # sessions / work
    "session":      ("▶", "green",  10),
    "bug":          ("⚑", "red",    20),
    "feature":      ("✦", "green",  30),
    "architecture": ("◈", "violet", 40),
    "migration":    ("⇄", "amber",  50),
    "chore":        ("·", "dim",    60),
    "render":       ("◐", "cyan",   70),
    "phase":        ("▣", "violet", 15),
    "task":         ("·", "dim",    65),
    "blocker":      ("⚠", "red",    5),
    "note":         ("·", "dim",    80),
    "root":         ("▸", "bold",   1),
    # artifacts / outputs
    "tool":         ("⚒", "amber",  30),
    "doc":          ("▤", "dim",    60),
    "workflow":     ("⇉", "cyan",   40),
    "agent":        ("◉", "violet", 35),
    "media":        ("◔", "rose",   45),
    "database_schema": ("🗄", "cyan",  42),
    "rag":          ("📚", "violet", 42),
    "ai_inference": ("🧠", "violet", 42),
    "comfyui_workflow": ("🎨", "rose", 42),
    "chat":         ("💬", "green", 25),
    "memory":       ("◇", "violet", 50),
    "case":         ("🌐", "cyan",  20),
    # browsing context — tabs, history and page anchors a case has gathered.
    # Ranked above doc/tool: what you were just looking at is the most likely
    # thing you want back.
    "context":      ("◈", "cyan",   22),
    "page":         ("◈", "cyan",   24),
    "other":        ("·", "dim",    90),
}


def deco(t):
    icon, colour, rank = TYPES.get(t, TYPES["other"])
    return {"type": t, "icon": icon, "color": colour, "rank": rank}


def _db():
    c = sqlite3.connect(DB, isolation_level=None, timeout=8.0)
    c.row_factory = sqlite3.Row
    return c


def _row(label, t, **kw):
    r = {"label": label}
    r.update(deco(t))
    r.update(kw)
    return r


def rail_build():
    """Branches grouped by kind — the work, organised by what kind of work it is."""
    c = _db()
    rows = [dict(r) for r in c.execute(
        "SELECT step_id, title, state, kind FROM plan_steps "
        "WHERE state IN ('pending','in_progress','blocked') ORDER BY ts DESC")]
    c.close()
    groups = {}
    for r in rows:
        groups.setdefault(r["kind"] or "note", []).append(r)
    out = []
    for kind, items in groups.items():
        out.append(_row(f"{kind}", kind, count=len(items), children=[
            _row(f"[{i['step_id']}] {i['title'][:64]}", kind,
                 step_id=i["step_id"], state=i["state"])
            for i in items[:12]
        ]))
    return sorted(out, key=lambda x: x["rank"])


_LEGACY_RE = re.compile(r"\b(smoke|fixture|scratch)\b|\btest(ing)?\b", re.I)


def _is_legacy(name):
    """Is this case test residue rather than real work?

    A name heuristic, deliberately. There is no marker on disk saying "this was
    a fixture", and inventing one would not retro-label the 13 that already
    exist. Callers must use this to ORDER and LABEL, never to hide: a real
    project called "Load Test Harness" would match, and silently disappearing is
    a far worse failure than sorting low.
    """
    return bool(_LEGACY_RE.search(name or ""))


# ── the modifier stack ─────────────────────────────────────────────────────
# Cascade layer kinds → icon/colour/rank. The cascade primitive
# (bin/nix_supervisor CASCADE_KINDS) is the DECLARATION side of the stack and
# predates this module; these are its display semantics, nothing more.
LAYER_KINDS = {
    "root":   ("▸", "bold",   1),
    "goal":   ("✦", "green",  10),
    "scope":  ("◈", "cyan",   20),
    "plan":   ("▣", "violet", 30),
    "kind":   ("·", "dim",    40),
    "custom": ("⚒", "amber",  50),
}


# out_kind → the memory.ROUTES key that decides WHERE the artifact lands.
# Derived from ATLAS/CLAUDE.md's own layout rule ("if it computes it lives in
# BACKEND; if it's visible it lives in FRONTEND"), not invented here. Anything
# unmapped routes to None, which is memory.py's existing "stays in the memory
# node — no source home yet" semantic rather than a guess at a path.
OUT_ROUTE = {
    "gui": "gui", "site": "gui",
    "api": "code", "tool": "code", "agent": "code",
    "schema": "canon",
    "doc": "doc",
    "workflow": "workflow",
}


def _contract(layer):
    """A segment's INPUT→OUTPUT contract, read from its free-form layer_data.

    `cascade_add` validates only layer_kind and state, so layer_data is an open
    dict — the contract lives there rather than in a new column or a fork of
    nix_supervisor. Three fields make a chain executable instead of narrative:

        out_kind  what this segment produces      → route decides WHERE
        requires  what it consumes (segment ids,  → its UPSTREAM, and the
                  and gui_behavior template ids)     finish-line shape
        produces  the artifact whose existence IS the checkpoint

    `requires` is a DEPENDENCY, not an order: segments whose requirements are
    met are runnable in any sequence, which is what makes the build non-linear.
    """
    d = (layer or {}).get("layer_data") or {}
    ok = (d.get("out_kind") or "").strip() or None
    route = None
    if ok:
        try:
            import memory as _mem
            route = _mem.route_for(OUT_ROUTE.get(ok, ""))
        except Exception:
            route = None
    req = d.get("requires") or []
    if isinstance(req, str):
        req = [req]
    return {"out_kind": ok, "route": route,
            "requires": [str(r) for r in req if r],
            "produces": (d.get("produces") or "").strip() or None}


def _stage_anchor_index(case_id):
    """Anchors for a case, with the stages each was gathered for."""
    out = []
    try:
        c = _db()
        for r in c.execute("SELECT meta_json FROM cold_labels WHERE slot='page'"):
            try:
                m = json.loads(r[0] or "{}")
            except Exception:
                continue
            if m.get("case_id") != case_id or not (m.get("stages") or []):
                continue
            out.append({"url": m.get("url"), "title": m.get("title"),
                        "stages": m.get("stages") or []})
        c.close()
    except Exception:
        pass
    return out


def rail_stack(case_id=None, tenant=None):
    """The modifier stack for a case — its CASCADE layers, in order.

    Reads manifest.cascade, NOT plan_steps. The cascade primitive already models
    the stack (ordered layers, a kind picker, per-layer chat_stream_id, a
    confirm gate, and a cascade_prompt_fragment feeding the prompt). A second
    stack was started on plan_steps in this module and is not the source of
    truth — plan_steps owns JURISDICTION and writeset, cascade owns DECLARATION.

    `state` is the toggle and the maturity in one field:
        draft      → proposed, awaiting a human confirm (does NOT steer sessions)
        confirmed  → live
        locked     → sealed
    """
    root = os.path.join(ATLAS, ".nix")
    cases = []
    if case_id:
        cases = [case_id]
    elif os.path.isdir(root):
        cases = sorted(d for d in os.listdir(root)
                       if os.path.isfile(os.path.join(root, d, "manifest.json")))
        # The unscoped view is YOUR cases, not every case on the box. Tenant is
        # the first '-' segment of a case id, matching _case_tenant() in
        # bin/server.py. Without this the "no case selected" state enumerated
        # every tenant's work.
        if tenant:
            cases = [c for c in cases if c.split("-", 1)[0] == tenant]
    out = []
    for cid in cases:
        try:
            mf = json.load(open(os.path.join(root, cid, "manifest.json"), encoding="utf-8"))
        except Exception:
            continue
        # WORK NODES per segment — what a segment CONTAINS, not just what it
        # declares. Shared with rail_projects via _stage_nodes (one reader of
        # tabs.json + anchors, or the two shelves drift).
        nodes = _stage_nodes(cid)
        layers = sorted((mf.get("cascade") or []), key=lambda x: (x or {}).get("order", 0))
        for l in layers:
            k = (l or {}).get("layer_kind") or "custom"
            icon, colour, rank = LAYER_KINDS.get(k, ("·", "dim", 90))
            st = l.get("state") or "draft"
            frag = (l.get("cascade_prompt_fragment") or "").strip()
            # A segment is named by a HUMAN, so show the name — not the
            # serialized fragment. The prompt fragment is stored as "text=Hello
            # World" (key=value, which is what the cascade emits into a prompt),
            # and rendering it raw made every segment read as a debug dump
            # instead of a name you chose.
            _ld = (l.get("layer_data") or {})
            _name = ""
            if isinstance(_ld, dict):
                for _key in ("name", "title", "text", "label"):
                    _v = _ld.get(_key)
                    if isinstance(_v, str) and _v.strip():
                        _name = _v.strip(); break
            if not _name and frag:
                # Fall back to stripping a single leading `key=` prefix.
                _name = frag.split("=", 1)[1].strip() if (
                    "=" in frag and " " not in frag.split("=", 1)[0]) else frag
            out.append({
                "label": (_name or k)[:60],
                "type": k, "icon": icon, "color": colour, "rank": rank,
                "case_id": cid,
                "layer_id": l.get("id"),
                "order": l.get("order", 0),
                "layer_kind": k,
                "state": st,
                "draft": st == "draft",          # awaiting the HITL confirm gate
                "sealed": st == "locked",
                "chat_stream_id": l.get("chat_stream_id"),   # the segment's chat
                "confirmed_by": l.get("confirmed_by"),
                # The segment's CONTENTS — what its listbox lists, and what
                # spreads left-to-right as tabs when the segment is targeted.
                "nodes": nodes.get(l.get("id")) or [],
                "node_count": len(nodes.get(l.get("id")) or []),
                # SAME contents as `children`, so the left shelf can render the
                # chain as an expandable tree. One composer, three surfaces: the
                # bottom chain targets, the listbox peeks, the shelf expands.
                # Duplicating the list rather than making the GUI reshape it
                # keeps the tree renderer's contract (`children`) intact.
                "children": [
                    _row(f"{n.get('title') or n.get('url') or n.get('kind')}",
                         {"page": "page", "chat": "chat", "workflow": "workflow"}
                         .get(n.get("kind"), "other"),
                         url=n.get("url"), tab_id=n.get("tab_id"),
                         layer_id=l.get("id"))
                    for n in (nodes.get(l.get("id")) or [])
                ],
                # the INPUT→OUTPUT contract — what makes the chain executable
                "contract": _contract(l),
            })
    return out


def _anchor_counts():
    """case_id -> number of distinct pages anchored, from cold_labels.

    scope_state.page_anchor() stores anchors with slot='page' and the case in
    meta_json, one row per (case, url) with a `seen` counter — so a row count IS
    a distinct-page count, and a revisit does not inflate it.
    """
    out = {}
    try:
        c = _db()
        for r in c.execute("SELECT meta_json FROM cold_labels WHERE slot='page'"):
            try:
                cid = (json.loads(r[0] or "{}") or {}).get("case_id")
            except Exception:
                cid = None
            if cid:
                out[cid] = out.get(cid, 0) + 1
        c.close()
    except Exception:
        pass          # a missing table must not blank the whole rail
    return out


def _context_row(cdir, anchor_n=0):
    """The browsing context a case has gathered: open tabs, visits, anchors.

    Counts ENTRIES, not files. `context/` holds three fixed filenames, so a file
    count would report "3" for every case that has ever browsed and "3" for one
    with two hundred tabs — a number that cannot distinguish them is not worth
    showing.
    """
    cx = os.path.join(cdir, "context")
    if not os.path.isdir(cx):
        return None

    def _load(name):
        try:
            with open(os.path.join(cx, name), encoding="utf-8") as fh:
                return json.load(fh) or {}
        except Exception:
            return {}

    tabs = 0
    for cache in (_load("tabs.json").get("caches") or {}).values():
        tabs += len((cache or {}).get("tabs") or [])
    visits = sum(len(v or []) for v in (_load("history.json").get("history") or {}).values())
    sessions = len((_load("sessions.json").get("domains") or {}))

    total = tabs + anchor_n
    if not (total or visits or sessions):
        return None       # skeleton-only context/ dir — say nothing
    kids = []
    if tabs:
        kids.append(_row(f"tabs ({tabs})", "page", count=tabs))
    if anchor_n:
        kids.append(_row(f"pages ({anchor_n})", "page", count=anchor_n))
    if visits:
        kids.append(_row(f"visits ({visits})", "note", count=visits))
    if sessions:
        kids.append(_row(f"logins ({sessions})", "memory", count=sessions))
    return _row("context", "context", count=total, children=kids)


def _stage_nodes(cid):
    """Work nodes per segment for one case: the tabs opened while working it
    plus the pages anchored for it (tabs win on url collision — a tab and its
    anchor are the same page, and the tab is the thing you can toggle open).
    Returns {stage_layer_id: [{kind,title,url,tab_id?}]}. Read once per case.
    """
    nodes = {}
    try:
        tj = json.load(open(os.path.join(ATLAS, ".nix", cid, "context", "tabs.json"),
                            encoding="utf-8")) or {}
        for cache in (tj.get("caches") or {}).values():
            for t in (cache or {}).get("tabs") or []:
                st = t.get("stage")
                if st:
                    nodes.setdefault(st, []).append(
                        {"kind": t.get("kind"), "title": t.get("title"),
                         "url": t.get("url"), "tab_id": t.get("id")})
    except Exception:
        pass
    try:
        for a in _stage_anchor_index(cid):
            for st in a["stages"]:
                if any(n.get("url") == a["url"] for n in nodes.get(st, [])):
                    continue
                nodes.setdefault(st, []).append(
                    {"kind": "page", "title": a["title"] or a["url"], "url": a["url"]})
    except Exception:
        pass
    return nodes


def rail_projects():
    """Projects = .nix cases, each holding its chats, tools and outputs.

    The concern folders are the composition: streams/ and chats/ are the chats,
    agents/ and tools/ are the tools, docs/ and blobs/ are the outputs. That
    mapping is the case layout, not an invention here. Segments join the
    composition 2026-08-02: the case's cascade layers WITH their bound tabs —
    the tree must reflect what the segment/tabs engine holds.
    """
    root = os.path.join(ATLAS, ".nix")
    if not os.path.isdir(root):
        return []
    GROUPS = [("frontend", "doc", ("frontend", "deploy/site", "docs", "content")),
              ("backend", "tool", ("backend", "agents", "tools", "mcp", "flows")),
              ("data_processing", "media", ("data_processing", "streams", "blobs", "chats"))]
    out = []
    anchors = _anchor_counts()
    for case in sorted(os.listdir(root)):
        cdir = os.path.join(root, case)
        mf = os.path.join(cdir, "manifest.json")
        if not os.path.isfile(mf):
            continue
        name = case
        manifest = {}
        try:
            manifest = json.load(open(mf))
            name = manifest.get("name") or case
        except Exception:
            pass
        kids, total = [], 0
        # Segments first: they are what the case is BUILDING — the chats and
        # outputs below are what it HAS.
        layers = sorted((manifest.get("cascade") or []),
                        key=lambda x: (x or {}).get("order", 0))
        if layers:
            snodes = _stage_nodes(case)
            seg_kids = []
            for l in layers:
                k = (l or {}).get("layer_kind") or "custom"
                _ld = (l.get("layer_data") or {})
                _nm = ""
                if isinstance(_ld, dict):
                    for _key in ("name", "title", "text", "label"):
                        _v = _ld.get(_key)
                        if isinstance(_v, str) and _v.strip():
                            _nm = _v.strip(); break
                _icon, _colour, _rank = LAYER_KINDS.get(k, ("·", "dim", 90))
                seg_kids.append({
                    "label": (_nm or k)[:60], "type": k,
                    "icon": _icon, "color": _colour, "rank": _rank,
                    "layer_id": l.get("id"), "case_id": case,
                    "state": l.get("state") or "draft",
                    "chat": l.get("chat_stream_id"),
                    "count": len(snodes.get(l.get("id")) or []) or None,
                    "children": [
                        _row(f"{n.get('title') or n.get('url') or n.get('kind')}",
                             {"page": "page", "chat": "chat", "workflow": "workflow"}
                             .get(n.get("kind"), "other"),
                             url=n.get("url"), tab_id=n.get("tab_id"),
                             layer_id=l.get("id"))
                        for n in (snodes.get(l.get("id")) or [])
                    ],
                })
            total += sum(len(s.get("children") or []) for s in seg_kids)
            kids.append(_row(f"segments", "phase", count=len(layers),
                             children=seg_kids))
        for label, typ, dirs in GROUPS:
            n = 0
            for d in dirs:
                p = os.path.join(cdir, d)
                if os.path.isdir(p):
                    n += sum(len(fs) for _, _, fs in os.walk(p))
            total += n
            if n:
                kids.append(_row(f"{label}", typ, count=n))
        ctx = _context_row(cdir, anchors.get(case, 0))
        if ctx:
            total += ctx["count"]
            kids.append(ctx)
        out.append(_row(name, "case", case_id=case, count=total,
                        legacy=_is_legacy(name), children=kids))
    # Real work first, then content volume. 13 of 16 cases are smoke fixtures
    # (Tom, 2026-08-01: the populated cases and chats are legacy testing) and a
    # rail whose top rows all read "Smoke Test Case" is the congestion problem
    # again, one layer down. Flagged and sorted last rather than hidden — this
    # is a name heuristic, so it must never be the reason something vanishes.
    return sorted(out, key=lambda x: (bool(x.get("legacy")), -x["count"], x["label"]))


def rail_chats(limit=20):
    """Chats = a tree of what assembled them: the sessions and the actions taken."""
    import chat_link as CL
    ranked = CL.rank()[:limit]
    tiers = {0: ("produced", "green"), 1: ("conversation", "dim"), 2: ("nothing novel", "dim")}
    out = []
    for tier in (0, 1, 2):
        items = [r for r in ranked if r["tier"] == tier]
        if not items:
            continue
        label, _ = tiers[tier]
        out.append(_row(label, "chat" if tier == 0 else "note", count=len(items), children=[
            _row(r["label"][:58], "chat" if r["produced"] else "note",
                 chat=r["chat"], produced=r["produced"],
                 categories=r["categories"], turns=r["turns"])
            for r in items[:12]
        ]))
    return out


def rail_system():
    c = _db()
    anchors = c.execute("SELECT COUNT(*) FROM cold_labels WHERE slot='hunk'").fetchone()[0]
    nodes = [dict(r) for r in c.execute(
        "SELECT node_path, kind, label FROM node_registry ORDER BY created_at DESC LIMIT 20")]
    c.close()
    mem = []
    mroot = os.path.join(ATLAS, "r0", "memory")
    if os.path.isdir(mroot):
        for r, _d, f in os.walk(mroot):
            if "SESSION.md" in f or "HISTORY.md" in f:
                mem.append(os.path.relpath(r, mroot))
    return [
        _row("memory", "memory", count=len(mem),
             children=[_row(m, "memory") for m in sorted(mem)]),
        _row("registry", "tool", count=len(nodes),
             children=[_row(n["label"] or n["node_path"], n["kind"] or "other",
                            node_path=n["node_path"]) for n in nodes]),
        _row("anchors", "note", count=anchors),
    ]


def rail_buckets():
    """Buckets = file-I/O workspaces, grouped by owning zNix (buckets.case_id).

    Loose buckets (no case) sort last — real work first, same rule as
    rail_projects. Buckets that the media router has classified files into
    (bucket_inflow.bucket_slug) show their latest arrivals as children — the
    shelf reflects what the pipeline actually routed.
    """
    c = _db()
    rows = [dict(r) for r in c.execute(
        "SELECT bucket_id, slug, name, case_id FROM buckets ORDER BY updated_at DESC LIMIT 60")]
    # router inflow, newest first — matched to buckets by slug below
    inflow = []
    try:
        inflow = [dict(r) for r in c.execute(
            "SELECT filename, kind, bucket_slug, summary FROM bucket_inflow"
            " WHERE status='routed' ORDER BY id DESC LIMIT 30")]
    except Exception:
        pass  # table predates the router — buckets render without arrivals
    c.close()
    arrivals = {}
    loose_inflow = []
    known_slugs = {b["slug"] for b in rows}
    for f in inflow:
        # a model-suggested bucket that doesn't exist yet can't hold the
        # file on the shelf — show it under router inflow instead of hiding it
        if f["bucket_slug"] and f["bucket_slug"] in known_slugs:
            arrivals.setdefault(f["bucket_slug"], []).append(f)
        else:
            loose_inflow.append(f)
    by_case = {}
    for b in rows:
        by_case.setdefault(b["case_id"] or "loose", []).append(b)
    out = []
    for case, items in sorted(by_case.items(),
                              key=lambda kv: (kv[0] == "loose", -len(kv[1]))):
        out.append(_row(case, "case" if case != "loose" else "note",
                        count=len(items), children=[
            _row(b["name"] or b["slug"] or f"bucket {b['bucket_id']}", "tool",
                 children=[_row(f'{f["filename"]} · {f["kind"]}', "media")
                           for f in arrivals.get(b["slug"], [])[:5]])
            for b in items[:12]]))
    if loose_inflow:
        out.append(_row("router inflow", "note", count=len(loose_inflow), children=[
            _row(f'{f["filename"]} · {f["kind"]}', "media") for f in loose_inflow[:8]]))
    return out


def rail_inbox(limit=25):
    """The HITL queue, server-side: events + open todos, GROUPED, newest first.

    Grouping lives here so every consumer — the shelf today, a unified
    /api/inbox in Slice 5 — sees one row for a noisy source, not 25.
    """
    out = []
    events_db = os.path.join(ATLAS, "stores", "events.sqlite")
    if os.path.isfile(events_db):
        c = sqlite3.connect(events_db)
        c.row_factory = sqlite3.Row
        groups = {}
        for r in c.execute(
                "SELECT ts_iso, kind, path FROM events ORDER BY rowid DESC LIMIT 200"):
            label = f'{r["kind"] or "event"} · {os.path.basename(r["path"] or "")}'.rstrip(" ·")
            g = groups.setdefault(label, {"n": 0, "ts": r["ts_iso"]})
            g["n"] += 1
        c.close()
        for label, g in sorted(groups.items(),
                               key=lambda kv: kv[1]["ts"] or "", reverse=True)[:limit]:
            out.append(_row(f'{label} ×{g["n"]}' if g["n"] > 1 else label, "note"))
    todo_path = os.path.join(ATLAS, ".todo", "party_tom.jsonl")
    if os.path.isfile(todo_path):
        todos = [json.loads(l) for l in open(todo_path).read().splitlines() if l.strip()]
        open_todos = [t for t in todos if not t.get("done")]
        if open_todos:
            out.append(_row("todo", "task", count=len(open_todos), children=[
                _row(t.get("title") or str(t.get("id")), "task")
                for t in open_todos[:12]]))
    return out


RAILS = {
    "build":    rail_build,
    "projects": rail_projects,
    "chats":    rail_chats,
    "system":   rail_system,
    "stack":    rail_stack,     # the modifier stack — DOCS/atlas/MODIFIER_STACK.md
    "buckets":  rail_buckets,
    "inbox":    rail_inbox,
}


def compose(rail, **kw):
    """Compose a rail. Extra kwargs are forwarded ONLY to composers that declare
    them, so `case_id` can scope `stack` without every other composer having to
    grow a parameter it will never use."""
    fn = RAILS.get(rail)
    if not fn:
        return {"ok": False, "error": f"unknown rail '{rail}'", "rails": sorted(RAILS)}
    try:
        import inspect
        accepted = set(inspect.signature(fn).parameters)
        args = {k: v for k, v in kw.items() if k in accepted and v not in (None, "")}
        items = fn(**args)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return {"ok": True, "rail": rail, "count": len(items), "items": items}


if __name__ == "__main__":
    rail = sys.argv[1] if len(sys.argv) > 1 else "build"
    if rail == "--json":
        print(json.dumps({r: compose(r) for r in RAILS}, indent=2)); sys.exit()
    d = compose(rail)
    if not d.get("ok"):
        print(" ", d); sys.exit(1)
    print(f"  rail:{rail}  {d['count']} groups")
    for g in d["items"]:
        print(f"   {g['icon']} {g['label']:<18} [{g['color']:<6}] n={g.get('count','-')}")
        for k in (g.get("children") or [])[:6]:
            print(f"      {k['icon']} {k['label'][:60]}")
