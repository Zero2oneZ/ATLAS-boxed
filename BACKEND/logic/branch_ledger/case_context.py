"""case_context — the chain of thought for a case, as a re-brief.

THE BRIDGE (2026-08-01)

Two memory models existed and never met:

    memory.py      keyed by FILETREE SCOPE   r0/memory/BACKEND/logic/
    chat + tabs    keyed by CASE ID          .nix/<case>/ + chat_turns.case_id

`reconstruct()` already rebuilds the prompt for the next session from the scope
side. Everything the user actually did — the conversation, the pages they
anchored, the tabs they promoted — lived on the case side and was never read.
This module is the case side, shaped so `reconstruct()` can splice it in.

WHAT A CASE CHAT IS (Tom, 2026-08-01)

Not a transcript. A **chain-of-thought context engine** plus an **idea focus
history that governs basic chats for text generation**. So this returns what the
case has ESTABLISHED, not what was said:

    focus    promoted tabs, with the reason they were promoted
    anchors  pages anchored with a `why` — addressable inference points
    thread   the conversation, deduped and distilled

DEDUP IS THE WHOLE DESIGN. chat_turns held 24,990 rows made of 185 distinct
strings; one greeting appeared 18,245 times. A context engine that replays that
spends its entire budget re-reading nothing. So: identical content collapses,
`intent.is_noise` filters filler, and every section is capped. Budget is
enforced here rather than trusted to the caller — this text is prepended to a
model prompt, and an unbounded brief is a silent cost on every single turn.
"""

import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
DB = os.path.join(ATLAS, "stores", "bot_memory.sqlite")

# Section caps. Deliberately small: this is a re-brief that rides on EVERY turn
# of a scoped chat, not an archive read once.
MAX_FOCUS = 5
MAX_ANCHORS = 6
MAX_THREAD = 10
MAX_LINE = 180


def _noise(text):
    """Reuse the classifier rather than keep a second noise list.

    chat_link.py once carried its own copy of this list and the two drifted.
    A local fallback here would recreate exactly that bug, so on import failure
    this admits everything and lets the caps do the limiting — under-filtering
    is recoverable, silently disagreeing with the real classifier is not.
    """
    try:
        from token_gate.intent import is_noise          # noqa: WPS433
        return is_noise(text)
    except Exception:
        try:
            sys.path.insert(0, os.path.join(ATLAS, "BACKEND", "logic"))
            from token_gate.intent import is_noise      # noqa: WPS433
            return is_noise(text)
        except Exception:
            return False


# Acknowledgements carry no chain of thought. This is NOT a second copy of
# intent._NOISE — that answers "is this the app's own generated prompt?"
# (^label this in \d, ^summarize in two sentences, ingest markers). This answers
# "is this utterance too thin to be an idea?". Both run; they catch different
# things, and collapsing them would break whichever question got dropped.
_THIN = {
    "ok", "okay", "k", "yes", "no", "yep", "nope", "sure", "thanks", "thank you",
    "ty", "got it", "cool", "nice", "great", "done", "hi", "hey", "hello",
    "test", "ping", "continue", "go on", "next", "y", "n",
}


# Boilerplate the system emits about itself. Long enough to pass _thin and not a
# generated prompt, so neither other filter sees it — but it is the assistant
# announcing its own scope, not something the case established. server.py records
# the greeting on every chat open ("feeds future context bundles"), so without
# this every new chat would deposit one more of these into the chain of thought,
# and a case's brief would slowly become a list of its own greetings.
_BOILERPLATE = (
    "i'm scoped to",
    "i can help with anything under this branch",
    "what are we doing here?",
    "how can i assist you today",
)


def _boilerplate(text):
    t = " ".join((text or "").split()).strip().lower()
    return any(p in t for p in _BOILERPLATE)


def _thin(text):
    t = " ".join((text or "").split()).strip().lower().rstrip(".!?")
    return (not t) or t in _THIN or len(t) < 4


def _clip(s, n=MAX_LINE):
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _ctx_dir(case_id):
    return os.path.join(ATLAS, ".nix", case_id, "context")


def _load(case_id, name):
    try:
        with open(os.path.join(_ctx_dir(case_id), name), encoding="utf-8") as fh:
            return json.load(fh) or {}
    except Exception:
        return {}


def cascade(case_id):
    """The case's CONFIRMED cascade layers, in order — the declaration.

    The cascade primitive (bin/nix_supervisor, manifest.cascade) already models
    what MODIFIER_STACK.md specified: ordered layers, each with a kind, a
    chat_stream_id, a state, and a `cascade_prompt_fragment` written for exactly
    this purpose. The fragments existed and nothing read them; this is the wire.

    ONLY confirmed/locked layers are returned. `draft` is a proposal awaiting a
    human confirm — that gate is the whole point of /api/cascade/confirm, and
    letting an unreviewed layer steer every future session would route around it.
    Drafts are counted, not quoted, so a session knows a decision is pending
    without being steered by it.
    """
    mf = os.path.join(ATLAS, ".nix", case_id, "manifest.json")
    try:
        layers = (json.load(open(mf, encoding="utf-8")) or {}).get("cascade") or []
    except Exception:
        return {"layers": [], "pending": 0}
    live, pending = [], 0
    for l in sorted(layers, key=lambda x: (x or {}).get("order", 0)):
        st = (l or {}).get("state")
        if st not in ("confirmed", "locked"):
            pending += 1
            continue
        frag = _clip((l.get("cascade_prompt_fragment") or "").strip(), 220)
        if not frag:
            continue
        # The contract rides with the layer so THIS STAGE can state where its
        # output belongs and what it must satisfy. Read from the same free-form
        # layer_data; absent contract = absent section, never a guessed path.
        d = (l or {}).get("layer_data") or {}
        req = d.get("requires") or []
        if isinstance(req, str):
            req = [req]
        live.append({"kind": l.get("layer_kind"), "state": st, "frag": frag,
                     "layer_id": l.get("id"),      # what a GUI selection targets
                     "out_kind": (d.get("out_kind") or "").strip() or None,
                     "requires": [str(r) for r in req if r],
                     "produces": (d.get("produces") or "").strip() or None,
                     "chat": l.get("chat_stream_id"), "order": l.get("order", 0)})
    return {"layers": live, "pending": pending}


def stage_split(case_id, stage=None):
    """THE walk. One definition of what a stage position means.

    Returns {upstream, current, downstream, layers}:
        upstream    layers STRICTLY BEFORE the stage — already established, INPUT
        current     the selected layer — the job
        downstream  layers after — named, never quoted
    With stage=None everything is `layers` and the other three are empty.

    Exists because two live paths composed cascade prompts with DIFFERENT
    semantics: nix_supervisor.cascade_compose_prompt walks up to AND INCLUDING
    `at`, while this module split AT it. A chat that hit both saw the selected
    layer twice, framed two ways — "here is everything through this layer" and
    "this layer is your job". `cascade/greet` also re-appended `this_layer` on
    top of an ancestor prompt that already contained it, so it double-counted
    even on its own. Strictly-before is the correct boundary: a stage's input is
    what came BEFORE it, never itself.
    """
    layers = cascade(case_id)["layers"]
    if not stage:
        return {"upstream": [], "current": None, "downstream": [], "layers": layers}
    i = next((n for n, l in enumerate(layers) if l.get("layer_id") == stage), None)
    if i is None:
        return {"upstream": [], "current": None, "downstream": [], "layers": layers}
    return {"upstream": layers[:i], "current": layers[i],
            "downstream": layers[i + 1:], "layers": layers}


def focus(case_id, limit=MAX_FOCUS):
    """Promoted tabs — the idea focus history.

    Promotion is the signal: a tab earns its place by someone saying why it
    matters (scope_state.promote_tab), so `promoted_why` is a human-authored
    statement of relevance. That is worth far more per token than the page title.
    """
    out = []
    for cache in (_load(case_id, "tabs.json").get("caches") or {}).values():
        for t in (cache or {}).get("tabs") or []:
            if t.get("promoted") and t.get("promoted_why"):
                out.append({"why": _clip(t["promoted_why"]),
                            "url": t.get("url"), "at": t.get("promoted_at") or 0})
    out.sort(key=lambda x: -(x["at"] or 0))
    return out[:limit]


def anchors(case_id, limit=MAX_ANCHORS, stage=None):
    """Pages anchored WITH a reason. An anchor with no `why` is a bookmark.

    With a `stage`, only pages gathered for THAT layer — tabs as the stage's IO.
    Falls back to the case-wide set when the stage has none of its own, because
    an empty INPUTS block would read as "nothing was researched" when the truth
    is "nothing was filed under this stage yet".
    """
    mine, any_ = [], []
    try:
        c = sqlite3.connect(DB, timeout=8.0)
        c.row_factory = sqlite3.Row
        for r in c.execute("SELECT meta_json, ts FROM cold_labels "
                           "WHERE slot='page' ORDER BY ts DESC LIMIT 200"):
            try:
                m = json.loads(r["meta_json"] or "{}")
            except Exception:
                continue
            if m.get("case_id") != case_id:
                continue
            why = m.get("why") or []
            if not why:
                continue
            row = {"url": m.get("url"), "title": m.get("title"),
                   "why": _clip("; ".join(why[-2:])), "seen": m.get("seen", 1),
                   "stages": m.get("stages") or []}
            any_.append(row)
            if stage and stage in row["stages"]:
                mine.append(row)
        c.close()
    except Exception:
        pass          # a missing table must never break the brief
    # Stage-scoped when the stage has its own; case-wide otherwise.
    return (mine or any_)[:limit] if stage else any_[:limit]


def thread(case_id, limit=MAX_THREAD):
    """The conversation, deduped and de-noised, oldest first.

    Oldest-first on purpose: this is a chain of thought, and reading a chain
    backwards inverts the reasoning it exists to carry.
    """
    rows = []
    try:
        c = sqlite3.connect(DB, timeout=8.0)
        c.row_factory = sqlite3.Row
        # Over-fetch, then collapse. Duplicates are the norm in this table, so
        # LIMIT-ing first would return one string repeated `limit` times.
        rows = [dict(r) for r in c.execute(
            "SELECT role, content, bot_name, ts FROM chat_turns "
            "WHERE case_id=? ORDER BY ts DESC LIMIT 400", (case_id,))]
        c.close()
    except Exception:
        return []

    rows.reverse()                      # chronological — the order of reasoning
    out, seen = [], set()
    for r in rows:
        txt = _clip(r["content"])
        if _thin(txt) or _boilerplate(txt) or _noise(txt):
            continue
        key = txt.lower()
        if key in seen:
            continue                    # keep the FIRST statement of an idea:
        seen.add(key)                   # that is where it entered the chain.
        out.append({"role": r["role"], "who": r["bot_name"], "text": txt})
    # Most recent `limit` ideas, still in the order they were first established.
    # Deduping before the cut matters: cutting first would spend the whole window
    # on repetitions of one line, which is exactly how this table looked.
    return out[-limit:]


def bundle(case_id, stage=None):
    """Everything the case has established, unformatted."""
    if not case_id:
        return {"case_id": None, "cascade": {"layers": [], "pending": 0},
                "focus": [], "anchors": [], "thread": []}
    return {"case_id": case_id,
            "cascade": cascade(case_id),
            "focus": focus(case_id),
            "anchors": anchors(case_id, stage=stage),
            "thread": thread(case_id)}


def brief(case_id, budget=1200, stage=None):
    """The case's chain of thought as prompt text. "" when it has established
    nothing — an empty section header is budget spent to say nothing.

    `stage` is a cascade layer_id. Passing one reads the stack FROM THAT
    POSITION: earlier layers become UPSTREAM (input, already done), the selected
    layer becomes THIS STAGE (the job), and later ones are named but withheld.
    Without it the whole declaration is presented flat, which is right for a
    session that has not chosen a stage to work at.
    """
    b = bundle(case_id, stage=stage)
    cas = b["cascade"]
    if not (cas["layers"] or cas["pending"] or b["focus"] or b["anchors"] or b["thread"]):
        return ""
    parts = [f"CASE: {case_id}"]
    # DECLARATION FIRST. The cascade is what this case IS — its root, goal,
    # scope and plan, each confirmed by a human. Focus/anchors/thread below are
    # EVIDENCE of what happened. Evidence must never outrank the declaration it
    # was gathered under, so ordering here is load-bearing, not cosmetic.
    #
    # With a `stage` selected the SAME layers are split by position, which is
    # what makes this a modifier stack rather than a list: everything below the
    # selected layer is INPUT, and the selected layer is the job. That is how
    # "stage 2 (schema) takes stage 1's finalised GUI as its input" is expressed
    # — no new data, just the stack read from a position.
    if cas["layers"]:
        # ONE walk — stage_split() owns what a position means. This is a
        # renderer over it, not a second interpretation.
        sp = stage_split(case_id, stage)
        if sp["current"] is None:
            parts += ["", "DECLARED (confirmed cascade layers, in order):"]
            parts += [f"  [{l['kind']}] {l['frag']}" for l in sp["layers"]]
        else:
            if sp["upstream"]:
                parts += ["", "UPSTREAM (already established — treat as INPUT, do not redo):"]
                parts += [f"  [{l['kind']}] {l['frag']}" for l in sp["upstream"]]
            _cur = sp["current"]
            parts += ["", f"THIS STAGE [{_cur['kind']}] — what you are building now:",
                      f"  {_cur['frag']}"]
            # The contract. This is what turns "build something reasonable" into
            # a determinate target: what kind of artifact, where it must land,
            # and what it has to satisfy. Emitted only when declared — an
            # invented path is worse than no path.
            if _cur.get("out_kind") or _cur.get("produces") or _cur.get("requires"):
                parts.append("  CONTRACT:")
                if _cur.get("out_kind"):
                    _r = None
                    try:
                        import rail as _rl, memory as _mem
                        _r = _mem.route_for(_rl.OUT_ROUTE.get(_cur["out_kind"], ""))
                    except Exception:
                        _r = None
                    parts.append(f"    produces a `{_cur['out_kind']}`"
                                 + (f" — write it under {_r}/" if _r else
                                    " — no routed home; keep it in the case"))
                if _cur.get("produces"):
                    parts.append(f"    the checkpoint IS: {_cur['produces']}")
                if _cur.get("requires"):
                    parts.append(f"    must satisfy: {', '.join(_cur['requires'])}")
            if sp["downstream"]:
                # Named but not quoted: downstream stages are not this stage's
                # job, and pasting them invites the session to build ahead.
                parts += ["", f"DOWNSTREAM: {len(sp['downstream'])} later stage(s) — not yours to build."]
    if cas["pending"]:
        # Named, never quoted: the session should know a decision is waiting
        # without an unreviewed proposal steering it.
        parts += ["", f"PENDING: {cas['pending']} cascade layer(s) awaiting confirmation "
                      f"— do not treat as decided."]
    if b["focus"]:
        parts += ["", "FOCUS (why these were promoted):"]
        parts += [f"  - {f['why']}" for f in b["focus"]]
    if b["anchors"]:
        # Say which it is. "the pages for THIS stage" and "everything the case
        # ever anchored" warrant different trust, and an unlabelled list invites
        # the session to treat case-wide research as if it were gathered for the
        # job in hand.
        _own = bool(stage) and any(stage in (a.get("stages") or []) for a in b["anchors"])
        parts += ["", ("INPUTS for this stage (anchored pages):" if _own
                       else "ANCHORED PAGES (case-wide inference points):")]
        parts += [f"  - {a['why']} — {a['url']}" for a in b["anchors"]]
    if b["thread"]:
        parts += ["", "ESTABLISHED (deduped, oldest first):"]
        parts += [f"  {t['role']}{'/' + t['who'] if t['who'] else ''}: {t['text']}"
                  for t in b["thread"]]
    return "\n".join(parts)[:budget]


if __name__ == "__main__":
    cid = sys.argv[1] if len(sys.argv) > 1 else None
    if len(sys.argv) > 2 and sys.argv[2] == "--json":
        print(json.dumps(bundle(cid), indent=2))
    else:
        print(brief(cid) or "(case has established nothing yet)")
