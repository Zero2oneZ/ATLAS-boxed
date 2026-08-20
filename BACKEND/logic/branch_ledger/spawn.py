"""spawn — prepare a bounded child session for one jurisdiction.

Claude Code keys sessions by cwd (~/.claude/projects/<encoded-cwd>/), so
jurisdiction isolation is free and enforced by the storage layer: a session
started in BACKEND/logic/token_gate cannot resume one from FRONTEND/navigator,
because the lookup is cwd-scoped and finds nothing. Nothing here implements
isolation. It declares where the lines are and launches on the right side.

ATLAS launches from root by design — root CLAUDE.md is the navigation proxy and
`launch` is written against $ATLAS. That is the MACRO tier and it stays. This is
the missing worker tier: root routes, children do bounded work and return a
capsule. As of 2026-08-01 the split was 92 root sessions to 15 in subdirectories
— a macro tier with nothing to delegate to, so it did every job itself.

Jurisdictions are not invented here either. A directory holding a CLAUDE.md is
one; there are 96. That file supplies the brief seed. What it does NOT supply is
a writeset, so scope is derived from the directory and can be narrowed.

WHAT THIS DOES NOT DO: spawn automatically. Four options that each fork four
ways is 64 live sessions and a real bill. prepare() writes the brief, opens the
ledger branch, and returns the exact command. A human runs it.
"""

import json
import os
import subprocess
import sys
import time

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import feed  # noqa: E402
import ledger  # noqa: E402
import memory as mem  # noqa: E402
import verify as V  # noqa: E402

MAX_DEPTH = 3          # fork-bomb backstop
BRIEF_BUDGET = 2400    # chars, ~600 tokens


def encoded_cwd(path):
    """How Claude Code names the session directory for a cwd.

    Both separators AND underscores become dashes — verified against the real
    directories on disk: /data/Projects/ATLAS/_NIXSTRING_BROWSER is stored as
    -data-Projects-ATLAS--NIXSTRING-BROWSER (note the doubled dash where
    "/_" collapsed). Replacing only "/" gets the path wrong and the child's
    transcript becomes unfindable.
    """
    return os.path.abspath(path).replace("/", "-").replace("_", "-")


def resolve_juris(path):
    """Nearest ancestor holding a CLAUDE.md. That is the jurisdiction."""
    p = os.path.abspath(path)
    if os.path.isfile(p):
        p = os.path.dirname(p)
    root = os.path.abspath(ATLAS)
    while True:
        if os.path.isfile(os.path.join(p, "CLAUDE.md")):
            rel = os.path.relpath(p, root)
            return {"dir": p, "rel": "." if rel == "." else rel,
                    "claude_md": os.path.join(p, "CLAUDE.md"),
                    "is_root": os.path.abspath(p) == root,
                    "session_dir": os.path.expanduser(
                        f"~/.claude/projects/{encoded_cwd(p)}")}
        if os.path.abspath(p) == root or p == "/":
            return None
        p = os.path.dirname(p)


def brief_seed(juris, limit=900):
    """First substantive prose from the jurisdiction's CLAUDE.md."""
    try:
        lines = open(juris["claude_md"], encoding="utf-8", errors="replace").read().splitlines()
    except Exception:
        return ""
    out, n = [], 0
    for L in lines:
        s = L.strip()
        if not s or s.startswith(("#", ">", "|", "```", "---")):
            continue
        out.append(s); n += len(s)
        if n >= limit:
            break
    return " ".join(out)[:limit]


def synthesize_brief(juris, task, files=None, parent_capsule=None):
    """The ~600-token context a child gets. NOT a transcript."""
    parts = [f"JURISDICTION: {juris['rel']}", f"TASK: {task}", ""]

    seed = brief_seed(juris)
    if seed:
        parts += ["SCOPE (from this directory's CLAUDE.md):", seed, ""]

    open_here = [b for b in ledger.open_branches()
                 if juris["rel"] in (b.get("title") or "")] or []
    if open_here:
        parts.append("OPEN BRANCHES touching this jurisdiction:")
        parts += [f"  [{b['step_id']}] {b['title']} ({b['state']})" for b in open_here[:6]]
        parts.append("")

    for f in (files or [])[:4]:
        rel = os.path.relpath(os.path.abspath(f), ATLAS)
        a = V.anchors_for(rel)
        if a:
            parts.append(f"ANCHORS · {rel} ({len(a)} prior edits):")
            for x in a[:4]:
                parts.append(f"  [{x['lines']}] {x['ref']} step:{x['step_id']} {x['sample'][:48]}")
            parts.append("")

    if parent_capsule:
        # Capsules cross jurisdictions. Context does not.
        parts += ["INHERITED CAPSULE (from the parent branch, not its transcript):",
                  json.dumps(parent_capsule)[:600], ""]

    parts += ["RULES:",
              "  - You may only write inside this jurisdiction's writeset.",
              "  - Finish by emitting a capsule: files touched, what changed, what is next.",
              "  - Do not resume or reference other jurisdictions' sessions."]
    return "\n".join(parts)[:BRIEF_BUDGET]


def _depth_of(step_id):
    import sqlite3
    c = sqlite3.connect(V.DB); c.row_factory = sqlite3.Row
    d, cur = 0, step_id
    while cur is not None and d < 20:
        r = c.execute("SELECT parent_step_id FROM plan_steps WHERE step_id=?", (cur,)).fetchone()
        if not r or r["parent_step_id"] is None:
            break
        cur = r["parent_step_id"]; d += 1
    c.close()
    return d


def mint_juris(path):
    """Make a real directory into a jurisdiction by giving it a CLAUDE.md.

    Uses bin/claude_md, so the marker is hash-chained like every other one.
    Without this, routing dead-ends: a capsule can name `next: FRONTEND/navigator`,
    that directory has no CLAUDE.md, and the successor session cannot open —
    the chain snaps between close and open with nothing reporting it.
    """
    p = os.path.abspath(os.path.join(ATLAS, path)) if not os.path.isabs(path) else path
    if os.path.isfile(p):
        p = os.path.dirname(p)
    if not os.path.isdir(p):
        return {"ok": False, "error": f"not a directory: {path}"}
    if os.path.isfile(os.path.join(p, "CLAUDE.md")):
        return {"ok": True, "already": True, "dir": p}
    r = subprocess.run(["python3", os.path.join(ATLAS, "bin", "claude_md"), "folder", p],
                       capture_output=True, text=True, timeout=180)
    ok = os.path.isfile(os.path.join(p, "CLAUDE.md"))
    return {"ok": ok, "dir": p, "minted": ok,
            "error": None if ok else (r.stderr or "claude_md folder produced no CLAUDE.md")}


def _tree_status():
    """Count uncommitted changes in the repo. 0 means safe to switch branches."""
    try:
        r = subprocess.run(["git", "status", "--porcelain"], cwd=ATLAS,
                           capture_output=True, text=True, timeout=10)
        return len([l for l in r.stdout.splitlines() if l.strip()])
    except Exception:
        # Cannot tell -> assume dirty. Guessing "clean" here is the one
        # wrong answer, because it authorises the stash.
        return -1


def _run_bounded(step_id, brief, cwd, timeout=None, force=False):
    """Hand a prepared brief to cascade_drive.claude_spawner and actually run it.

    THE JOIN. This file refuses to spawn because "four options that each fork
    four ways is 64 live sessions and a real bill" — and claude_spawner already
    answers exactly that objection:

        MAX_CONCURRENT = 3 (CLAUDE_MAX_CONCURRENT), FIFO gate
        a dedicated git branch per session: cascade/<task_id>
        stash-before-switch, never touches main, merge is human-gated
        SIGTERM -> SIGKILL after 30s, logs in stores/claude_sessions/<task_id>/

    The two halves were built independently and never met: prepare() makes a
    bounded brief with no way to execute it, and the spawner executes safely
    with no idea what a jurisdiction is.

    task_id is the LEDGER step_id. That is deliberate — it makes the git branch,
    the session directory and the ledger row share one identity, so a capsule
    can be traced back to the process that produced it. Three ids for one
    session is how evidence gets lost.

    The BRIEF is the prompt. That is the whole point of prepare(): the mask, the
    jurisdiction, the writeset and the parent capsule are already folded into it.
    """
    # ── DIRTY-TREE GUARD ─────────────────────────────────────────────────
    # claude_spawner._git_ensure_branch() runs, unconditionally:
    #     git stash push -m cascade-auto-stash-<task_id>
    #     git checkout -b cascade/<task_id>
    # That is correct for a clean automation host and catastrophic on a
    # working machine: it sweeps EVERY uncommitted change off the tree and
    # moves you to another branch. Measured on this repo at wiring time: 84
    # modified tracked files across 265 changes on a feature branch.
    #
    # The stash is recoverable, but "your editor is now empty and you are on
    # a different branch" is not an acceptable side effect of asking for a
    # bounded session. Refuse instead, and say exactly how to proceed.
    dirty = _tree_status()
    if dirty and not force:
        return {"ok": False, "refused": True,
                "error": f"working tree has {dirty} uncommitted change(s) — "
                         f"spawning would `git stash` all of them and switch branches",
                "fix": "commit or stash deliberately first, then retry; "
                       "or pass force=True if you accept the auto-stash",
                "hint": "the brief and the ledger branch are already written — "
                        "the printed command runs it without touching git"}

    try:
        import sys as _sys
        _bl = os.path.join(ATLAS, "BACKEND", "logic")
        if _bl not in _sys.path:
            _sys.path.insert(0, _bl)
        from cascade_drive import claude_spawner as _cs
    except Exception as e:
        return {"ok": False, "error": f"claude_spawner unavailable: {type(e).__name__}: {e}",
                "hint": "the brief is still written; run the printed command by hand"}

    task_id = f"step-{step_id}"
    kw = {"cwd": cwd}
    if timeout:
        kw["timeout"] = int(timeout)
    try:
        rep = _cs.spawn(task_id, brief, **kw)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}",
                "hint": "the brief is still written; run the printed command by hand"}
    rep["task_id"] = task_id
    rep["step_id"] = step_id
    # The return leg does not change: evidence still closes the branch.
    rep["on_finish"] = (f"python3 BACKEND/logic/branch_ledger/spawn.py "
                        f"capsule {step_id} <git-ref|artifact>")
    return rep


def prepare(plan_cid, task, path, parent_step_id=None, writeset=None,
            parent_capsule=None, mint=False, run=False, timeout=None, force=False):
    """Open a bounded branch and return the command to run.

    `run=False` by default, and that default is doctrine, not caution: a chain
    that auto-spawns at every step is a fork bomb with a bill. Pass run=True to
    hand the brief to claude_spawner, which enforces the concurrency cap and
    branch isolation that make spawning safe.
    """
    juris = resolve_juris(path)
    if (not juris or juris["is_root"]) and mint:
        m = mint_juris(path)
        if m.get("ok"):
            juris = resolve_juris(path)
    if not juris:
        return {"ok": False, "error": f"no CLAUDE.md at or above {path} — no jurisdiction",
                "fix": f"mint one: prepare(..., mint=True) or bin/claude_md folder {path}"}
    if juris["is_root"]:
        return {"ok": False,
                "error": f"'{path}' has no CLAUDE.md, so it resolved to ATLAS root — "
                         "that is the macro tier, not a worker.",
                "fix": f"mint one: prepare(..., mint=True) or bin/claude_md folder {path}"}
    if parent_step_id and _depth_of(parent_step_id) >= MAX_DEPTH:
        return {"ok": False, "error": f"depth cap {MAX_DEPTH} reached — resolve a parent first"}

    step_id = ledger.open_branch(plan_cid, task, parent_step_id,
                                 kind="session", node_path=f"juris/{juris['rel']}")
    ws = writeset or [f"{juris['rel']}/*", f"{juris['rel']}/**"]
    V.set_writeset(step_id, ws)

    brief = synthesize_brief(juris, task, [path], parent_capsule)

    # The memory node is the durable half. A brief in a scratch dir is an
    # executor detail; SESSION.md in r0/memory/<scope>/ is architecture the
    # orchestrator can find, reassemble and re-brief from.
    scope = juris["rel"]
    if not mem.read_mask(scope):
        seed = brief_seed(juris, limit=600)
        mem.write_mask(scope, seed or f"Work scoped to {scope}.", label="seed")
    spath = mem.write_session(scope, step_id, task, brief=brief, capsule=parent_capsule)
    mem.append_history(scope, "opened", task, step_id=step_id)

    # the human is watching the macro chat, not this function's return value
    feed.session_opened(step_id, scope, task, cwd=juris["dir"])

    rep = {"ok": True, "step_id": step_id, "jurisdiction": scope,
           "cwd": juris["dir"], "session_dir": juris["session_dir"],
           "writeset": ws, "brief_chars": len(brief),
           "memory_node": os.path.relpath(mem.node(scope), ATLAS),
           "session_md": os.path.relpath(spath, ATLAS),
           "command": f"cd {juris['dir']} && claude",
           "note": "isolation is structural: sessions here cannot resume other jurisdictions",
           "on_finish": f"python3 BACKEND/logic/branch_ledger/spawn.py capsule {step_id} <git-ref|artifact>"}

    if run:
        # Spawning is reported as its own result, never merged into the top
        # level: "the brief was written" and "the process started" are
        # different facts, and a failed spawn must not read as a failed
        # prepare. The brief and the ledger branch survive either way.
        rep["spawned"] = _run_bounded(step_id, brief, juris["dir"], timeout, force=force)
        rep["ran"] = bool(rep["spawned"].get("ok"))
    else:
        rep["ran"] = False
    return rep


def _scope_of(step_id):
    import sqlite3
    c = sqlite3.connect(V.DB); c.row_factory = sqlite3.Row
    r = c.execute("SELECT node_path, title FROM plan_steps WHERE step_id=?", (step_id,)).fetchone()
    c.close()
    if not r:
        return None, None
    np = r["node_path"] or ""
    return (np.split("juris/", 1)[1] if np.startswith("juris/") else np), r["title"]


def capsule(step_id, evidence, next_juris=None, force=False, summary=None):
    """The return path. Typed evidence, verified close, history, then routing.

    `evidence` is either a git ref (code) or {"kind":"artifact", ...} from
    memory.artifact_evidence (ideas, docs, masks, generated workflows). Git-only
    evidence cannot close idea work, and idea work is half of what runs here.
    """
    scope, title = _scope_of(step_id)

    if isinstance(evidence, dict) and evidence.get("kind") == "artifact":
        chk = mem.verify_artifact(evidence)
        if not chk["ok"] and not force:
            return {"ok": False, "refused": True, "step_id": step_id,
                    "hint": chk.get("error") or "artifact CID does not match its bytes",
                    "check": chk}
        import sqlite3
        c = sqlite3.connect(V.DB)
        c.execute("UPDATE plan_steps SET state='done', evidence_cid=?, confirmed_by=? "
                  "WHERE step_id=?", (f"artifact:{evidence['cid']}", "tom", step_id))
        c.commit(); c.close()
        rep = {"ok": True, "closed": True, "step_id": step_id,
               "evidence": evidence, "check": chk, "files": [evidence.get("path")]}
    else:
        rep = V.close_verified(step_id, evidence, force=force)
        if rep.get("closed"):
            rep["evidence"] = {"kind": "git", "ref": evidence}

    if not rep.get("closed"):
        rep["routed"] = False
        feed.session_blocked(step_id, rep.get("hint") or rep.get("error") or "refused")
        return rep

    if scope:
        mem.append_history(scope, "closed", summary or title or "(no summary)",
                           evidence=rep.get("evidence"), step_id=step_id)
        cap = {"step_id": step_id, "scope": scope, "evidence": rep.get("evidence"),
               "files": rep.get("files", []), "next": next_juris}
        mem.write_session(scope, step_id, title or "", capsule=cap)
        rep["capsule"] = cap
        rep["memory_node"] = os.path.relpath(mem.node(scope), ATLAS)

    if next_juris:
        # Validate the destination NOW, while there is still something to tell.
        # A capsule that routes to a non-jurisdiction closes cleanly and strands
        # the work: the successor cannot open, and by then the session that knew
        # why is gone. Observed with next="FRONTEND/navigator" (no CLAUDE.md).
        nj = resolve_juris(next_juris)
        if not nj or nj["is_root"]:
            rep["route_ok"] = False
            rep["route_error"] = (f"next '{next_juris}' is not a jurisdiction "
                                  f"(no CLAUDE.md) — the successor cannot open")
            rep["route_fix"] = f"bin/claude_md folder {next_juris}   # then re-route"
        else:
            rep["route_ok"] = True
            rep["route_hint"] = (f"python3 BACKEND/logic/branch_ledger/spawn.py prepare "
                                 f"<plan> '<task>' {next_juris} --parent {step_id}")

    if scope:
        feed.session_closed(step_id, scope, summary or title or "(no summary)",
                            evidence=rep.get("evidence"), next_juris=next_juris,
                            route_ok=rep.get("route_ok"))
    return rep


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    if cmd == "juris":
        print(json.dumps(resolve_juris(sys.argv[2]), indent=2))
    elif cmd == "prepare":
        parent = None
        if "--parent" in sys.argv:
            parent = int(sys.argv[sys.argv.index("--parent") + 1])
        print(json.dumps(prepare(sys.argv[2], sys.argv[3], sys.argv[4],
                                 parent_step_id=parent,
                                 run="--run" in sys.argv), indent=2))
    elif cmd == "brief":
        j = resolve_juris(sys.argv[2])
        print(synthesize_brief(j, sys.argv[3] if len(sys.argv) > 3 else "(task)", [sys.argv[2]]))
    elif cmd == "capsule":
        print(json.dumps(capsule(int(sys.argv[2]), sys.argv[3],
                                 next_juris=sys.argv[4] if len(sys.argv) > 4 else None,
                                 force="--force" in sys.argv), indent=2))
    else:
        print("juris <path> | prepare <plan> <task> <path> [--parent N] [--run] | "
              "brief <path> [task] | capsule <step> <ref> [next]\n"
              "  --run  hand the brief to cascade_drive.claude_spawner "
              "(max 3 concurrent, own git branch)")
