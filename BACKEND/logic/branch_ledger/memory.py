"""memory — the node tree the orchestrator reassembles sessions from.

THE CORRECTION (2026-08-01)

The first cut of spawn/verify was coupled to two things that are not ATLAS:
git (as the only evidence) and Claude Code's session store (as the unit of
work). Both are wrong for this system:

  - git evidence only covers code. Half the work here is idea progression —
    research passes, design iterations, prompts, masks. None produce a diff, so
    under a git-only model they can never close a branch.
  - a vendor's session directory is an executor detail. ATLAS is the OS-operator;
    Claude Code is a thing it invokes.

So the unit is an OUTPUT ARTIFACT written into a memory tree, and the tree is
architecture. Sessions execute; the tree persists and is reassembled by
`orchestrator_loop`.

THE SHAPE

r0/memory/ mirrors the source filetree, so routing is the hierarchy itself —
work about BACKEND/logic/foo remembers at r0/memory/BACKEND/logic/foo/.

    <node>/CLAUDE.md    the MASK. Behaviour to reinitialise with. Durable.
    <node>/SESSION.md   the current directive + brief + last capsule. Replaced.
    <node>/HISTORY.md   append-only record of every close. Never rewritten.

WHAT SURVIVES IS THE PROMPT, NOT THE CONTEXT

The context window lives and dies inside a session. What crosses is the
directive plus the distilled idea flow — so `reconstruct()` returns a PROMPT to
re-initialise with, not a transcript to replay. That is the whole point: a new
session is not resumed, it is re-briefed.
"""

import hashlib
import json
import os
import time

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
MEM = os.path.join(ATLAS, "r0", "memory")

# what a generated artifact IS, and therefore where it belongs
ROUTES = {
    "code": "BACKEND/logic",
    "gui": "FRONTEND/web",
    "doc": "DOCS/atlas",
    "canon": "passes",
    "workflow": "WORKFLOWS",
    "idea": None,          # stays in the memory node — no source home yet
}


def cid(text):
    return hashlib.blake2b(text.encode("utf-8", "replace"), digest_size=8).hexdigest()


def node(scope, create=True):
    """Memory node for a scope. Mirrors the filetree so routing IS the hierarchy."""
    scope = (scope or ".").strip("/")
    p = MEM if scope in (".", "") else os.path.join(MEM, scope)
    if create:
        os.makedirs(p, exist_ok=True)
    return p


def write_mask(scope, body, label=None):
    """CLAUDE.md — the reinitialisation mask. Durable; survives every session."""
    p = os.path.join(node(scope), "CLAUDE.md")
    head = f"<!-- mask · scope={scope} · label={label or 'default'} · cid={cid(body)} -->\n"
    open(p, "w").write(head + body.rstrip() + "\n")
    return p


def read_mask(scope):
    p = os.path.join(node(scope, create=False), "CLAUDE.md")
    return open(p, encoding="utf-8", errors="replace").read() if os.path.isfile(p) else ""


def write_session(scope, step_id, directive, brief="", capsule=None):
    """SESSION.md — the live directive. Replaced each session, never appended."""
    lines = [f"# SESSION · {scope}", "",
             f"- step: {step_id}",
             f"- directive: {directive}",
             f"- opened: {time.strftime('%Y-%m-%d %H:%M:%S')}", ""]
    if brief:
        lines += ["## Brief", "", brief.rstrip(), ""]
    if capsule:
        lines += ["## Last capsule", "", "```json",
                  json.dumps(capsule, indent=2), "```", ""]
    p = os.path.join(node(scope), "SESSION.md")
    open(p, "w").write("\n".join(lines))
    return p


def append_history(scope, kind, summary, evidence=None, step_id=None):
    """HISTORY.md — append-only. This is the chronology; it is never rewritten."""
    p = os.path.join(node(scope), "HISTORY.md")
    new = not os.path.isfile(p)
    ev = ""
    if evidence:
        ev = f" · {evidence.get('kind')}:{evidence.get('ref') or evidence.get('cid')}"
    line = (f"- `{time.strftime('%Y-%m-%d %H:%M')}` **{kind}**"
            f"{f' [step {step_id}]' if step_id else ''}{ev} — {summary}\n")
    with open(p, "a") as fh:
        if new:
            fh.write(f"# HISTORY · {scope}\n\nAppend-only. Never rewrite a line.\n\n")
        fh.write(line)
    return p


def read_history(scope, tail=12):
    p = os.path.join(node(scope, create=False), "HISTORY.md")
    if not os.path.isfile(p):
        return []
    rows = [l.rstrip() for l in open(p, encoding="utf-8", errors="replace")
            if l.startswith("- `")]
    return rows[-tail:]


# ── evidence is typed; git is one kind ─────────────────────────────────────
def artifact_evidence(scope, name, content, kind="idea"):
    """Persist a non-code output and return evidence for it.

    Verification for artifacts is the CID matching the bytes — the same
    deterministic property hunk hashes give code, with no model and no judgement.
    """
    d = os.path.join(node(scope), "artifacts")
    os.makedirs(d, exist_ok=True)
    c = cid(content)
    path = os.path.join(d, f"{c}-{name}")
    open(path, "w").write(content)
    return {"kind": "artifact", "cid": c, "path": os.path.relpath(path, ATLAS),
            "artifact_kind": kind}


def verify_artifact(evidence):
    """Re-hash the stored bytes. Either it matches or the evidence is bad."""
    if evidence.get("kind") != "artifact":
        return {"ok": False, "error": "not an artifact evidence"}
    p = os.path.join(ATLAS, evidence.get("path", ""))
    if not os.path.isfile(p):
        return {"ok": False, "error": f"artifact missing: {evidence.get('path')}"}
    actual = cid(open(p, encoding="utf-8", errors="replace").read())
    return {"ok": actual == evidence.get("cid"), "expected": evidence.get("cid"),
            "actual": actual, "path": evidence.get("path")}


def route_for(artifact_kind):
    """Where generated work belongs once identified. None = stays in memory."""
    return ROUTES.get(artifact_kind)


# ── the payoff ─────────────────────────────────────────────────────────────
def _case_brief(case_id, budget):
    """The case-keyed chain of thought, if there is one.

    Imported lazily and defensively. This module is keyed by filetree scope and
    has no database; case_context has SQLite. A brief that cannot be built must
    degrade to no CASE section, never to a failed reconstruct — losing context
    costs quality, losing the prompt costs the session.
    """
    if not case_id:
        return ""
    try:
        import case_context
        return case_context.brief(case_id, budget=budget)
    except Exception:
        return ""


def reconstruct(scope, directive, budget=2600, case_id=None):
    """Rebuild the PROMPT for the next session. Not a transcript — a re-brief.

    Order matters: mask first (who you are here), directive second (what is
    being asked), case chain-of-thought third, history last. The next session is
    re-initialised, never resumed.

    `case_id` is the bridge (2026-08-01). Memory here is keyed by FILETREE
    SCOPE; chats, anchors and promoted tabs are keyed by CASE. Without it the
    re-brief knows what the code did and nothing about what the user was
    thinking. The CASE section sits after the mask because it is evidence, not
    identity — it must never outrank the behaviour contract for this scope.
    """
    parts = [f"SCOPE: {scope}", f"DIRECTIVE: {directive}", ""]

    mask = read_mask(scope)
    if mask:
        body = "\n".join(l for l in mask.splitlines() if not l.startswith("<!--"))
        parts += ["MASK (behaviour for this scope):", body.strip(), ""]

    # Capped at ~45% of budget. The case side is unbounded in principle (a long
    # research session anchors a lot), and letting it crowd out the mask and
    # directive would invert the ordering this function exists to enforce.
    cb = _case_brief(case_id, int(budget * 0.45))
    if cb:
        parts += [cb, ""]

    hist = read_history(scope)
    if hist:
        parts += [f"HISTORY ({len(hist)} most recent — this scope only):"]
        parts += [f"  {h}" for h in hist]
        parts.append("")

    parts += ["RULES:",
              "  - Write only inside this scope.",
              "  - Finish by emitting a capsule; it becomes the next prompt, not this transcript.",
              "  - Context dies with this session. The directive is what carries."]
    return "\n".join(parts)[:budget]


def tree(limit=40):
    """Every memory node and what it holds — the orchestrator's index."""
    out = []
    if not os.path.isdir(MEM):
        return out
    for root, _dirs, files in os.walk(MEM):
        keep = [f for f in ("CLAUDE.md", "SESSION.md", "HISTORY.md") if f in files]
        if keep:
            rel = os.path.relpath(root, MEM)
            n = len(read_history(rel)) if "HISTORY.md" in keep else 0
            out.append({"scope": rel, "has": keep, "history_lines": n})
        if len(out) >= limit:
            break
    return sorted(out, key=lambda x: x["scope"])


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tree"
    if cmd == "tree":
        for r in tree():
            print(f"  {r['scope']:<44} {'+'.join(x[0] for x in r['has'])}  history={r['history_lines']}")
    elif cmd == "reconstruct":
        # reconstruct <scope> [directive] [case_id]
        print(reconstruct(sys.argv[2],
                          sys.argv[3] if len(sys.argv) > 3 else "(directive)",
                          case_id=sys.argv[4] if len(sys.argv) > 4 else None))
    elif cmd == "history":
        print("\n".join(read_history(sys.argv[2], tail=int(sys.argv[3]) if len(sys.argv) > 3 else 12)))
    elif cmd == "mask":
        print(read_mask(sys.argv[2]) or "(no mask)")
