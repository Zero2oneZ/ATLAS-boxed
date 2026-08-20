"""tab_bus — the command channel between anything and a browser tab.

WHY THIS EXISTS (2026-08-01)

`_NIXSTRING_BROWSER/electron/tab_views.js` exposes 11 handlers, and every one is
`ipcMain.handle` — renderer → main. Nothing outside the Electron renderer can
open a tab, navigate one, or read one back. The only external route is CDP on
:9222, which is a debugger, not an application API.

That blocks the whole class of work above it: an agent opening tabs, a workflow
driving a browser, replaying a recorded session. This is the missing channel.

SHAPE — deliberately the one the codebase already uses

`_NIXSTRING_BROWSER/backend/server.py` drives its chrome with a queue the
renderer polls (`POST /gui/inject`, `GET /gui/inject?since=N`). Same shape here,
on :7000 where the main GUI actually lives:

    enqueue(case, cmd, args)   ->  a command with a monotonic seq
    poll(case, since)          ->  everything after `since`   (the GUI polls)
    complete(case, id, result) ->  the outcome                (the GUI reports)

REPLAY IS NOT A SEPARATE FEATURE

The queue is stored append-only in `.nix/<case>/streams/tab_commands.jsonl` —
`streams/` is defined in NIX_SUBDIRS as "append-only event logs", so the command
history IS the recording. Replaying a workload is re-issuing a slice of the log,
which is why `replay()` is four lines rather than a subsystem.

A command records both what was asked and what happened, so a replay can be
compared against the original run instead of merely re-running blind.
"""

import json
import os
import time
import uuid

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")

# What a tab can be told to do. Deliberately mirrors the preload surface
# (atlas.tabs.* / atlas.nav.*) one-for-one — a bus that can express things the
# renderer cannot perform is a bus that fails at runtime instead of at enqueue.
VERBS = {
    "tab.open":     ("kind", "url", "title", "flow", "stage"),
    "tab.close":    ("tab_id",),
    "tab.activate": ("tab_id",),
    "nav.goto":     ("tab_id", "url"),
    "nav.back":     ("tab_id",),
    "nav.forward":  ("tab_id",),
    "nav.reload":   ("tab_id",),
    "tab.list":     (),
}

PENDING, DONE, FAILED = "pending", "done", "failed"


def _log(case_id):
    d = os.path.join(ATLAS, ".nix", case_id, "streams")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "tab_commands.jsonl")


def _read(case_id):
    p = _log(case_id)
    if not os.path.isfile(p):
        return []
    out = []
    with open(p, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                continue        # one bad line must not hide the rest of the log
    return out


def _append(case_id, row):
    with open(_log(case_id), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return row


def _flows_dir(case_id):
    d = os.path.join(ATLAS, ".nix", case_id, "flows")
    os.makedirs(d, exist_ok=True)
    return d


def save_run_as_flow(case_id, run_id, name, description=""):
    """Freeze a recorded run into an EDITABLE flow manifest.

    Written to `.nix/<case>/flows/<slug>.json` — NIX_SUBDIRS declares `flows/`
    as "per-nix workflow manifests" and it has been empty since it was created.
    This is what makes a browser automation a first-class workflow node rather
    than a one-off effect:

      • it is plain JSON with an ordered `steps` list, so it can be edited,
        reordered, or partly deleted in the same surface the run was made in
      • it records what each step PRODUCED, so a later edit can see which step
        made which tab/node instead of guessing from position
      • re-running is `run_flow()`, which just enqueues the steps again

    The existing workflow representations could not carry this:
    `/api/workflows.json` is launcher tiles (icon/label/tagline) and
    `dag_workflows` is ComfyUI-specific (engine, gpu_slot, vram_peak_mb).
    """
    rows = [r for r in _read(case_id) if r.get("run_id") == run_id]
    if not rows:
        return {"ok": False, "error": f"no run {run_id}"}
    slug = "".join(ch if ch.isalnum() or ch in "-_" else "-"
                   for ch in (name or run_id).lower())[:48].strip("-") or run_id
    flow = {
        "flow_id": "f_" + uuid.uuid4().hex[:10],
        "name": name or slug,
        "slug": slug,
        "description": description,
        "kind": "browser_automation",
        "source_run": run_id,
        "source_case": case_id,
        "created_at": time.time(),
        # The trail, in order, as editable steps. `produced` is kept so an editor
        # can show what each step made — the analog of the surface it came from.
        "steps": [{
            "n": i + 1,
            "cmd": r.get("cmd"),
            "args": r.get("args") or {},
            "produced": (r.get("result") or {}),
            "was": r.get("state"),
        } for i, r in enumerate(sorted(rows, key=lambda x: x.get("seq", 0)))],
    }
    p = os.path.join(_flows_dir(case_id), f"{slug}.json")
    tmp = p + f".{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(flow, fh, indent=2)
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            try: os.unlink(tmp)
            except Exception: pass
    return {"ok": True, "flow": flow, "path": p}


def save_tabs_as_flow(case_id, tabs, name, description="", stage=None):
    """Freeze the CURRENT TAB CHAIN into a flow — the cascade as it stands.

    The other constructor (`save_run_as_flow`) freezes a recorded burst of
    automation. This one freezes what is on screen: the tabs left-to-right ARE
    the chain, regardless of whether an agent opened them or a human did. That
    is the common case — you build a chain by hand, then want it back.

    Same manifest shape, so both kinds re-run through `run_flow()` and are
    editable the same way. A tab becomes a `tab.open`, because re-running must
    RECREATE the chain rather than assume those tabs still exist.
    """
    ordered = list(tabs or [])
    if stage:
        # A segment's chain is the segment's tabs. Tabs with no stage are
        # legacy (they predate segments) and are kept, since dropping them
        # would silently save less than what the strip shows.
        ordered = [t for t in ordered
                   if not t.get("stage") or t.get("stage") == stage]
    if not ordered:
        return {"ok": False, "error": "no tabs to save"}
    slug = "".join(ch if ch.isalnum() or ch in "-_" else "-"
                   for ch in (name or "chain").lower())[:48].strip("-") or "chain"
    flow = {
        "flow_id": "f_" + uuid.uuid4().hex[:10],
        "name": name or slug,
        "slug": slug,
        "description": description,
        "kind": "tab_cascade",
        "source_case": case_id,
        "source_stage": stage,
        "created_at": time.time(),
        "steps": [{
            "n": i + 1,
            "cmd": "tab.open",
            "args": {k: v for k, v in {
                "kind":  t.get("kind"),
                "url":   t.get("url"),
                "title": t.get("title"),
                "flow":  t.get("flow"),
                "stage": t.get("stage") or stage,
            }.items() if v},
            "produced": {"tab_id": t.get("id")},
            "was": "captured",
        } for i, t in enumerate(ordered)],
    }
    p = os.path.join(_flows_dir(case_id), f"{slug}.json")
    tmp = p + f".{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(flow, fh, indent=2)
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            try: os.unlink(tmp)
            except Exception: pass
    return {"ok": True, "flow": flow, "path": p}


def list_flows(case_id):
    d = _flows_dir(case_id)
    out = []
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".json"):
            continue
        try:
            with open(os.path.join(d, fn), encoding="utf-8") as fh:
                f = json.load(fh)
            out.append({"flow_id": f.get("flow_id"), "name": f.get("name"),
                        "slug": f.get("slug"), "kind": f.get("kind"),
                        "steps": len(f.get("steps") or []),
                        "description": f.get("description", "")})
        except Exception:
            continue
    return out


def run_flow(case_id, slug, into_case=None, origin="flow"):
    """Enqueue a saved flow's steps. Runs the CURRENT file, so edits take effect.

    Deliberately reads the manifest at call time rather than the original run:
    a flow you corrected must run as corrected, otherwise 'editable' is a lie.
    """
    p = os.path.join(_flows_dir(case_id), f"{slug}.json")
    if not os.path.isfile(p):
        return {"ok": False, "error": f"no flow {slug}"}
    try:
        with open(p, encoding="utf-8") as fh:
            flow = json.load(fh)
    except Exception as e:
        return {"ok": False, "error": f"unreadable flow: {e}"}
    target = into_case or case_id
    run = "r_" + uuid.uuid4().hex[:8]
    out = []
    for s in sorted(flow.get("steps") or [], key=lambda x: x.get("n", 0)):
        r = enqueue(target, s.get("cmd"), s.get("args"), origin=origin, run_id=run)
        if r.get("ok"):
            out.append(r["cmd"])
    return {"ok": True, "flow": flow.get("name"), "run_id": run,
            "queued": len(out), "into": target}


def enqueue(case_id, cmd, args=None, origin="api", run_id=None):
    """Queue one command. Returns the stored row.

    `origin` records WHO asked — an agent, a replay, the GUI itself. Without it
    a replayed command is indistinguishable from a fresh one, and the log stops
    being evidence of what actually happened.
    """
    if cmd not in VERBS:
        return {"ok": False, "error": f"unknown verb: {cmd}", "verbs": sorted(VERBS)}
    if not case_id:
        return {"ok": False, "error": "case_id required"}
    args = {k: v for k, v in (args or {}).items() if k in VERBS[cmd]}
    seq = len(_read(case_id)) + 1
    # `run_id` groups the commands of one automation into a unit that can be
    # named, saved and re-run. Without it the log is a flat stream and there is
    # no way to say "that thing I just did" — which is what a workflow IS.
    return {"ok": True, "cmd": _append(case_id, {
        "id": "c_" + uuid.uuid4().hex[:10], "seq": seq, "cmd": cmd, "args": args,
        "origin": origin, "run_id": run_id or "r_adhoc",
        "state": PENDING, "ts": time.time(),
        "result": None, "done_ts": None,
    })}


def runs(case_id):
    """Group the log into runs — the unit a workflow is saved from."""
    seen = {}
    for r in _read(case_id):
        rid = r.get("run_id") or "r_adhoc"
        g = seen.setdefault(rid, {"run_id": rid, "n": 0, "origin": r.get("origin"),
                                  "started": r.get("ts"), "cmds": [], "done": 0})
        g["n"] += 1
        g["cmds"].append(r.get("cmd"))
        if r.get("state") == DONE:
            g["done"] += 1
    return sorted(seen.values(), key=lambda g: g.get("started") or 0, reverse=True)


def poll(case_id, since=0, limit=25):
    """Commands after `since`, oldest first — what the GUI executes.

    Only PENDING rows are returned: a completed command re-executing because a
    poller restarted is a browser doing the same thing twice, which for
    navigation and tab-open is destructive rather than idempotent.
    """
    rows = [r for r in _read(case_id)
            if r.get("seq", 0) > int(since or 0) and r.get("state") == PENDING]
    return rows[:limit]


def complete(case_id, cmd_id, ok=True, result=None, error=None):
    """Record the outcome. Rewrites the log with this row's state changed.

    An append-only log that never marks completion would replay every command
    forever, so this is the one place the file is rewritten — atomically, and
    only ever flipping state/result on a single row.
    """
    rows = _read(case_id)
    hit = None
    for r in rows:
        if r.get("id") == cmd_id:
            r["state"] = DONE if ok else FAILED
            r["result"] = result
            r["error"] = error
            r["done_ts"] = time.time()
            hit = r
            break
    if not hit:
        return {"ok": False, "error": f"no command {cmd_id}"}
    p = _log(case_id)
    tmp = p + f".{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            try: os.unlink(tmp)
            except Exception: pass
    return {"ok": True, "cmd": hit}


def history(case_id, limit=200):
    """The whole log — the recording. Newest last."""
    return _read(case_id)[-limit:]


def replay(case_id, from_seq=1, to_seq=None, into_case=None):
    """Re-issue a slice of the log as fresh PENDING commands.

    Replay is not a separate engine: the log already holds every command in
    order, so replaying is enqueueing them again with origin='replay'. Target a
    different case with `into_case` to run a recorded workload somewhere new.
    """
    src = [r for r in _read(case_id)
           if r.get("seq", 0) >= int(from_seq)
           and (to_seq is None or r.get("seq", 0) <= int(to_seq))]
    target = into_case or case_id
    out = []
    for r in src:
        res = enqueue(target, r.get("cmd"), r.get("args"), origin="replay")
        if res.get("ok"):
            out.append(res["cmd"])
    return {"ok": True, "replayed": len(out), "into": target, "cmds": out}


if __name__ == "__main__":
    import sys
    a = sys.argv[1:]
    if not a:
        print("tab_bus <case> [enqueue <verb> <json> | poll [since] | history | replay <from> [to]]")
        sys.exit(0)
    case = a[0]
    op = a[1] if len(a) > 1 else "history"
    if op == "enqueue":
        print(json.dumps(enqueue(case, a[2], json.loads(a[3]) if len(a) > 3 else {}), indent=2))
    elif op == "poll":
        print(json.dumps(poll(case, int(a[2]) if len(a) > 2 else 0), indent=2))
    elif op == "replay":
        print(json.dumps(replay(case, int(a[2]), int(a[3]) if len(a) > 3 else None), indent=2))
    else:
        print(json.dumps(history(case), indent=2))
