"""scope_state — the browser remembers, per scope.

WHY (2026-08-01)

The browser chrome already has the right shape: shelf-scoped tab caches
(tabs.js), a domain-keyed cookie jar (cookie_store.js, 45 lines), per-tab
history stacks (history_store.js, 40 lines). All three are in-memory Maps with
no localStorage, no fetch, no disk — close the window and every one is gone.

For casual browsing that is an annoyance. For "read the email, search five
sites, build the PDF from DMV/RMV data, package the options, send for approval"
it is fatal: cross-tab context cannot outlive the window, so nothing survives
long enough to become the inference point it was gathered to be.

TWO STORES, DELIBERATELY SPLIT

  tabs + history  ->  .nix/<case>/context/    plain JSON, inspectable, in-repo
  cookies+headers ->  the VAULT               AES via bin/secrets_store

That split is not tidiness. Session material for a government records system or
an email account is a CREDENTIAL, not a cache. `.nix/` is world-readable in the
repo and is walked by the facet linker, the nix supervisor and anything that
indexes the tree — a session cookie landing there ends up content-addressed in a
store designed never to delete. The case keeps a HANDLE; the vault keeps the
secret.

Nothing here stores real session material on its own. put_session() is the
interface; it is called only when a caller explicitly hands it something.
"""

import json
import os
import sys
import time
import uuid

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
sys.path.insert(0, os.path.join(ATLAS, "bin"))


def _ctx_dir(case_id, create=True):
    d = os.path.join(ATLAS, ".nix", case_id, "context")
    if create:
        os.makedirs(d, exist_ok=True)
    return d


def _read(path, default):
    try:
        return json.load(open(path, encoding="utf-8", errors="replace"))
    except Exception:
        return default


def _write(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=2)
    os.replace(tmp, path)          # atomic: a half-written tab set is worse than none
    return path


# ── the tab model ──────────────────────────────────────────────────────────
# A tab is a unit of work, and its CONTENT can be one of three things. That
# matters because the top strip currently holds the only entry point to the
# generative flows (app.jsx:2742 — image/video/3d/archviz as category subtabs).
# Replacing that strip with browser tabs would delete them; making them a tab
# KIND keeps every launcher and unifies the metaphor, since a page, a chat and a
# render job are all equally "a thing you are working on".
TAB_KINDS = ("page", "chat", "workflow")

# Every tab carries a CHAT, not only chat-kind tabs. A page tab's chat is where
# the description of that site, the actions taken on it, and the inference IO
# about it live — scoped to the tab so it cannot leak into the macro feed. It is
# created empty and stays empty until something is said, so an unused tab costs
# one id and nothing else.


def tab_chat_id(case_id, tab_id):
    """Deterministic, so the binding survives a restart without a lookup table."""
    return f"tab-{case_id[:18]}-{tab_id}"


def new_tab(case_id, kind="page", url=None, flow=None, title=None, tab_id=None):
    """Describe a tab. Does NOT open anything — the chrome owns opening."""
    if kind not in TAB_KINDS:
        return {"ok": False, "error": f"kind must be one of {TAB_KINDS}"}
    # Millisecond time alone COLLIDES — three tabs opened in one tick got the
    # same id and therefore the same scoped chat, which merges three tabs into
    # one identity. Time orders them; the random tail keeps them distinct.
    tid = tab_id or f"t{int(time.time()*1000)%10**10:010d}{uuid.uuid4().hex[:6]}"
    return {"ok": True, "tab": {
        "id": tid,
        "kind": kind,
        "url": url,
        "flow": flow,                       # image | video | 3d | archviz | agents | mcp
        "title": title or url or flow or "new tab",
        "chat": tab_chat_id(case_id, tid),  # every tab has one; empty until used
        "created_at": time.time(),
        "promoted": False,                  # earned later, never declared at open
    }}


def promote_tab(case_id, tab_id, why, url=None):
    """Mark a tab as having earned its keep, and record WHY.

    Promotion is the moment a tab becomes an inference point: it gets an anchor
    so "the five sites I searched for this record" is a query rather than a
    memory. The anchor row is written by the caller into cold_labels slot='page';
    this records the promotion on the tab itself so the chrome can render it
    differently without a join.
    """
    t = load_tabs(case_id)
    hit = None
    for shelf, cache in (t.get("caches") or {}).items():
        for tab in (cache.get("tabs") or []):
            if tab.get("id") == tab_id:
                tab["promoted"] = True
                tab["promoted_why"] = why
                tab["promoted_at"] = time.time()
                if url:
                    tab["url"] = url
                hit = {"shelf": shelf, "tab": tab}
    if not hit:
        return {"ok": False, "error": f"no tab {tab_id} in case {case_id}"}
    save_tabs(case_id, t.get("caches"), t.get("shelf"))
    return {"ok": True, **hit}


# ── tabs: shelf -> { tabs[], activeTabId } ─────────────────────────────────
def save_tabs(case_id, caches, active_shelf=None):
    """Persist the whole shelf->tabs map. Mirrors tabs.js state.caches exactly,
    so restoring is an assignment rather than a translation."""
    p = os.path.join(_ctx_dir(case_id), "tabs.json")
    return _write(p, {"caches": caches or {}, "shelf": active_shelf,
                      "saved_at": time.time()})


def load_tabs(case_id):
    p = os.path.join(_ctx_dir(case_id, create=False), "tabs.json")
    return _read(p, {"caches": {}, "shelf": None})


# ── rail view: how THIS zNix arranges the shelf ────────────────────────────
# A VIEW, not architecture. It stores only arrangement — which folder an item
# sits in, what order, what is hidden. It never defines what an item IS; that
# stays in passes/gui_rail_vN.json (highest N served), one canonical registry
# for every case.
#
# The consequence worth stating: delete rail.json and you get the default shelf
# back with nothing lost. A case that has never been arranged has no file and
# renders exactly as today. That is what makes this safe to drag around —
# rearranging a shelf cannot break a case, because no case reads it.
#
# v2 (2026-08-01): folder `items` now hold TYPED REFS ("chat:<name>",
# "nix:<case>", "node:<case>:<path>", …) resolved client-side by
# resolveShelfRef. The server stays opaque to them on purpose — resolution is
# presentation, and presentation does not belong in this file. Legacy bare
# strings still round-trip untouched. `shelves` is an optional passthrough
# for per-case shelf chrome state; unknown keys are not dropped on rewrite.
def save_rail(case_id, view):
    """Persist one zNix's shelf arrangement."""
    v = view or {}
    p = os.path.join(_ctx_dir(case_id), "rail.json")
    return _write(p, {
        "v": 2,
        # [{id, label, icon, scope, items:[railKey|typedRef], order, open}]
        "folders": v.get("folders") or [],
        # railKeys not in any folder, in display order
        "loose": v.get("loose") or [],
        # railKeys the user collapsed out of view — hidden, never deleted,
        # because the registry still owns them and they must come back
        "hidden": v.get("hidden") or [],
        # optional per-case shelf chrome state (v2 passthrough)
        "shelves": v.get("shelves") or {},
        "saved_at": time.time(),
    })


def load_rail(case_id):
    p = os.path.join(_ctx_dir(case_id, create=False), "rail.json")
    return _read(p, {"folders": [], "loose": [], "hidden": [], "shelves": {}})


# ── pen session: the annotate workarea, per case ──────────────────────────
# Same rule as rail: this is the state of a SURFACE, not architecture. The
# pen's nodes (shots + action cards), wires (with fromId/toId connections),
# and strokes persist so closing the overlay or reloading never loses a
# chain mid-design. Deleting pen.json is a fresh workarea, nothing lost.
def save_pen(case_id, state):
    """Persist one case's pen session (nodes, wires, strokes)."""
    v = state or {}
    p = os.path.join(_ctx_dir(case_id), "pen.json")
    return _write(p, {
        "v": 1,
        "nodes": v.get("nodes") or [],
        "wires": v.get("wires") or [],
        "strokes": v.get("strokes") or [],
        "saved_at": time.time(),
    })


def load_pen(case_id):
    p = os.path.join(_ctx_dir(case_id, create=False), "pen.json")
    return _read(p, {"nodes": [], "wires": [], "strokes": []})


# ── history: tabId -> [entries] ────────────────────────────────────────────
def save_history(case_id, history, limit=200):
    """Trim per tab. An unbounded browse log becomes the chat_turns problem —
    24,918 rows of which 99.3% were noise."""
    trimmed = {k: (v or [])[-limit:] for k, v in (history or {}).items()}
    p = os.path.join(_ctx_dir(case_id), "history.json")
    return _write(p, {"history": trimmed, "saved_at": time.time()})


def load_history(case_id):
    p = os.path.join(_ctx_dir(case_id, create=False), "history.json")
    return _read(p, {"history": {}})


def append_history(case_id, tab_id, url, title=None, limit=200):
    """Record one visit. Returns {"ok", "n", "dup"}.

    History is the SEQUENCE — what was looked at, in what order. That is a
    different question from page_anchor(), which answers "what pages does this
    case know about" and is deliberately set-like (one row per case+url, a
    counter for revisits). Both are needed: the anchor is the address, the
    history is the path taken to it.

    Consecutive duplicates are dropped. A reload, an in-page anchor change, or a
    redirect chain all re-fire nav for the same URL, and recording each one
    turns a 3-page session into 40 entries of nothing — the same shape as the
    24,786-row chat_turns leak, one file down.
    """
    if not (tab_id and url):
        return {"ok": False, "error": "tab_id + url required"}
    doc = load_history(case_id)
    hist = doc.get("history") or {}
    seq = list(hist.get(tab_id) or [])
    if seq and (seq[-1] or {}).get("url") == url:
        seq[-1]["ts"] = time.time()          # same page, later — move the clock only
        hist[tab_id] = seq
        save_history(case_id, hist, limit=limit)
        return {"ok": True, "n": len(seq), "dup": True}
    seq.append({"url": url, "title": title, "ts": time.time()})
    hist[tab_id] = seq[-limit:]
    save_history(case_id, hist, limit=limit)
    return {"ok": True, "n": len(hist[tab_id]), "dup": False}


# ── page anchors: a visited page becomes an addressable inference point ────
def _sqlite():
    import sqlite3
    c = sqlite3.connect(os.path.join(ATLAS, "stores", "bot_memory.sqlite"),
                        isolation_level=None, timeout=8.0)
    c.row_factory = sqlite3.Row
    return c


def page_anchor(case_id, tab_id, url, title=None, why=None, snippet=None, stage=None):
    """Record a visited page as an anchor. IDEMPOTENT per (case, url).

    The predecessor of this path wrote 24,786 rows — 99.3% of chat_turns — by
    logging every DOM poll as a new record. The fix is not a smaller poll
    interval, it is identity: the anchor is keyed by the URL within its case, so
    revisiting a page bumps a counter instead of appending a row. A page you
    reload fifty times is one anchor seen fifty times.

    Same table and shape as the code anchors (cold_labels), which is what makes
    "the five sites I searched for this record" a query rather than a memory.
    """
    import hashlib
    if not url:
        return {"ok": False, "error": "no url"}
    h = hashlib.blake2b(f"{case_id}|{url}".encode(), digest_size=8).hexdigest()
    key = f"{h}:page"
    c = _sqlite()
    row = c.execute("SELECT meta_json FROM cold_labels WHERE cold_hash=?", (key,)).fetchone()
    meta = {}
    if row:
        try:
            meta = json.loads(row["meta_json"] or "{}")
        except Exception:
            meta = {}
    seen = int(meta.get("seen", 0)) + 1
    meta.update({"case_id": case_id, "tab_id": tab_id, "url": url,
                 "title": title or meta.get("title"), "seen": seen,
                 "last_ts": time.time()})
    # STAGE = which cascade layer this page is IO for. Browsing while a stage is
    # selected makes the page that stage's input, so a session opened at that
    # stage sees the pages gathered FOR it rather than everything the case has
    # ever touched. Accumulated, not overwritten: the same reference can be
    # input to more than one stage, and a later visit under a different stage
    # must not silently steal it from the first.
    if stage:
        st = meta.get("stages") or []
        if stage not in st:
            st.append(stage)
        meta["stages"] = st[-8:]
    if why:                                   # keep every distinct reason it mattered
        whys = meta.get("why") or []
        if why not in whys:
            whys.append(why)
        meta["why"] = whys[-5:]
    c.execute("""INSERT OR REPLACE INTO cold_labels
                 (cold_hash, slot, type, ts, stream_id, snippet, meta_json, bb_token)
                 VALUES(?,?,?,?,?,?,?,?)""",
              (key, "page", "web", time.time(), f"tab:{tab_id}",
               (snippet or title or url)[:300], json.dumps(meta), f"#{h[:8]}"))
    c.close()
    return {"ok": True, "hash": h, "seen": seen, "url": url, "new": seen == 1}


def page_anchors(case_id=None, limit=50, stage=None):
    """What pages this case anchored — the cross-tab context, as a query.

    `stage` narrows to the pages gathered FOR one cascade layer, which is what
    makes tabs the IO of a stage rather than a pile belonging to the case.
    A page can carry several stages, so this is membership, not equality.
    """
    c = _sqlite()
    rows = [dict(r) for r in c.execute(
        "SELECT cold_hash, snippet, meta_json, ts FROM cold_labels "
        "WHERE slot='page' ORDER BY ts DESC LIMIT ?", (limit,))]
    c.close()
    out = []
    for r in rows:
        try:
            m = json.loads(r["meta_json"])
        except Exception:
            continue
        if case_id and m.get("case_id") != case_id:
            continue
        if stage and stage not in (m.get("stages") or []):
            continue
        out.append({"url": m.get("url"), "title": m.get("title"),
                    "seen": m.get("seen"), "tab_id": m.get("tab_id"),
                    "stages": m.get("stages") or [],
                    "why": m.get("why") or [], "hash": r["cold_hash"].split(":")[0]})
    return out


# ── session material: vault only, never the case dir ───────────────────────
def _vault():
    import secrets_store
    return secrets_store


def session_service(case_id, domain):
    """The vault key. Scoped per case AND per domain so revoking one client's
    session cannot take another's with it."""
    return f"browser/{case_id}/{domain}"


def put_session(case_id, domain, material, tenant="main"):
    """Store cookies/headers for one domain in the VAULT. Returns only a handle.

    `material` is a dict (cookies, headers). It is serialised and encrypted; the
    plaintext never touches .nix/, logs, or the returned value.
    """
    svc = session_service(case_id, domain)
    try:
        _vault().secret_set(svc, json.dumps(material), tenant)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "service": svc}
    # the case records that a session EXISTS, never what it is
    idx_path = os.path.join(_ctx_dir(case_id), "sessions.json")
    idx = _read(idx_path, {"domains": {}})
    idx["domains"][domain] = {"service": svc, "updated_at": time.time(),
                              "keys": sorted(material.keys()) if isinstance(material, dict) else []}
    _write(idx_path, idx)
    return {"ok": True, "service": svc, "domain": domain, "stored": "vault"}


def get_session(case_id, domain, tenant="main"):
    svc = session_service(case_id, domain)
    try:
        raw = _vault().secret_get(svc, tenant)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    if raw is None:
        return {"ok": False, "error": "no session stored", "service": svc}
    try:
        return {"ok": True, "service": svc, "material": json.loads(raw)}
    except Exception:
        return {"ok": True, "service": svc, "material": raw}


def session_index(case_id):
    """What sessions exist for this case — handles and key NAMES only."""
    return _read(os.path.join(_ctx_dir(case_id, create=False), "sessions.json"),
                 {"domains": {}})


def state(case_id):
    """Everything the browser needs to restore this scope. No secrets."""
    t, h, s = load_tabs(case_id), load_history(case_id), session_index(case_id)
    return {
        "ok": True, "case_id": case_id,
        "shelf": t.get("shelf"),
        "shelves": sorted((t.get("caches") or {}).keys()),
        "tab_count": sum(len(v.get("tabs") or []) for v in (t.get("caches") or {}).values()),
        "history_tabs": len(h.get("history") or {}),
        "sessions": sorted((s.get("domains") or {}).keys()),
        "caches": t.get("caches") or {},
        # Shipped with the rest of the restore so the shelf does not flash the
        # default arrangement and then rearrange — one round trip, one paint.
        "rail": load_rail(case_id),
        # The pen workarea (nodes, wires, strokes) restores the same way —
        # reopening the pen picks the chain up where it was left.
        "pen": load_pen(case_id),
    }


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "state"
    case = sys.argv[2] if len(sys.argv) > 2 else None
    if cmd == "state":
        print(json.dumps(state(case), indent=2))
    elif cmd == "save-tabs":
        print(json.dumps(save_tabs(case, json.loads(sys.argv[3]), sys.argv[4] if len(sys.argv) > 4 else None)))
    elif cmd == "sessions":
        print(json.dumps(session_index(case), indent=2))
