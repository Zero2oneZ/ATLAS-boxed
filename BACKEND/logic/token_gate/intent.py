"""intent — recognise when a human is asking for something to be BUILT.

The chat already persists and the verbs already execute. What is missing is the
step between: noticing that "I want a tool that renames images from EXIF dates"
is a build request and not conversation, then proposing the verb rather than
answering in prose. Without it a user states a goal, the model writes a nice
explanation, and nothing is minted.

Deterministic first, by design. A regex pass costs nothing, runs on every turn,
and is auditable; a model call costs time and money and cannot be diffed. The
local model is an ESCALATION for genuinely ambiguous turns, not the default.

Nothing here executes. classify() returns a proposal; the confirm gate in
token_gate is still the only path to a real verb — a misread intent must cost a
dismissed suggestion, never an unwanted artifact.

Measured against this repo's own 129 real user turns rather than invented
examples; see `intent.py eval`.
"""

import re

# ── noise: the system talking to itself ────────────────────────────────────
# These land in chats/*.jsonl with role="user" but no human typed them. 9 whole
# chat files here are nothing but auto-label prompts. Classifying them as intent
# would have the system proposing work to itself in a loop.
_NOISE = [
    r"^label this in \d",
    r"^suggest \d+ short names",
    r"^explain why in two sentences",
    r"^summarize in two sentences",
    r"^reply in \d",
    r"^continue\.\s*be specific",       # the app's own continuation prompt
    r"don't repeat what was already",
    r"^\W*(📧|📤|📥|📎)",              # ingest / capture markers
    r"upload:chat=",
    r"^cross-propagation test",
    r"^[a-f0-9]{8,}$",                  # bare hashes
]

# ── build: wants an artifact to exist that does not ────────────────────────
_BUILD = [
    (r"\b(i want|i need|we need|can you (make|build|create)|please (make|build|create))\b", 3),
    (r"\b(build|create|make|generate|animate|render|compose|draft)\s+(me\s+)?(a|an|the|some)\b", 3),
    (r"\b(a|an)\s+\w+\s+(that|which)\s+\w+", 2),      # "a tool that renames…"
    (r"\b(set ?up|wire|scaffold|spin up|stand up)\b", 2),
    (r"\b(automate|pipeline|workflow)\b", 1),
]

# ── operate: act on something that already exists ──────────────────────────
_OPERATE = [
    (r"^\s*(show|list|display|open|find|search|summari[sz]e|label|clean|scan|walk)\b", 3),
    (r"\b(status|report|recent changes)\b", 2),
    (r"^\s*!", 3),                                     # bash toggle
]

# ── ask: wants an answer, not an artifact ──────────────────────────────────
_ASK = [
    (r"^\s*(how|what|why|when|where|who|which|is|are|does|do|can)\b.*\?*\s*$", 2),
    (r"\?\s*$", 1),
    (r"\b(explain|describe|tell me about)\b", 2),
]

# what KIND of thing the build request wants — drives node.add's `kind`
_KIND = [
    ("media",    r"\b(image|picture|photo|video|clip|song|audio|animate|render|splat|mesh|3d)\b"),
    ("workflow", r"\b(workflow|pipeline|automat\w+|cron|trigger|dag)\b"),
    ("app",      r"\b(app|site|page|dashboard|gui|ui|portal|surface)\b"),
    ("agent",    r"\b(agent|bot|swarm|assistant)\b"),
    ("doc",      r"\b(doc|document|report|spec|readme|summary|guide)\b"),
    ("tool",     r"\b(tool|script|command|cli|util\w*|function)\b"),
]


def is_noise(text):
    t = (text or "").strip().lower()
    return any(re.search(p, t) for p in _NOISE)


def _score(text, rules):
    t = (text or "").lower()
    hits, total = [], 0
    for pat, w in rules:
        if re.search(pat, t):
            hits.append(pat)
            total += w
    return total, hits


def kind_of(text):
    t = (text or "").lower()
    for name, pat in _KIND:
        if re.search(pat, t):
            return name
    return "other"


def label_of(text, limit=52):
    """A label a human would accept on a node, not the raw sentence."""
    t = re.sub(r"\s+", " ", (text or "")).strip()
    t = re.sub(r"^(i want|i need|we need|can you|please|could you)\s+", "", t, flags=re.I)
    t = re.sub(r"^(to\s+|a\s+|an\s+|the\s+)", "", t, flags=re.I)
    return (t[:limit] + ("…" if len(t) > limit else "")) or "untitled"


def classify(text):
    """-> {intent, kind, confidence, suggestion}. Executes nothing."""
    raw = (text or "").strip()
    if not raw:
        return {"intent": "empty", "confidence": 1.0}
    if is_noise(raw):
        return {"intent": "noise", "confidence": 0.9,
                "why": "system-generated turn, not a human request"}

    b, bh = _score(raw, _BUILD)
    o, oh = _score(raw, _OPERATE)
    a, ah = _score(raw, _ASK)

    best = max(("build", b), ("operate", o), ("ask", a), key=lambda x: x[1])
    intent, score = best
    if score == 0:
        return {"intent": "chat", "confidence": 0.5, "why": "no signal"}

    # confidence is the winner's share of all signal, so a turn that looks like
    # two things at once reports low confidence rather than a confident guess
    total = max(b + o + a, 1)
    conf = round(score / total, 2)

    out = {"intent": intent, "confidence": conf,
           "signals": {"build": b, "operate": o, "ask": a}}
    if intent == "build":
        k = kind_of(raw)
        out["kind"] = k
        out["suggestion"] = {
            "verb": "node.add",
            "args": {"kind": k, "label": label_of(raw)},
            "note": "proposal only — confirm gate still applies",
        }
    return out


def ambiguous(result, floor=0.55):
    """Should this turn be escalated to a local model? Cheap gate, not a default.

    Two ways to be ambiguous:

    1. no clear winner among build/operate/ask — confidence below the floor.

    2. a CONFIDENT build whose kind is 'other'. "make a monkey smoking a cigar"
       and "generate a cyberpunk city at night" are plainly image requests, but
       they name no medium, so no keyword can catch them. Guessing a kind here
       would mint the wrong node; adding regexes for every possible subject noun
       is a losing game. This is precisely the case worth ~1s of a local model,
       and the honest place to spend it.
    """
    if result.get("intent") == "build" and result.get("kind") == "other":
        return True
    return result.get("intent") in ("build", "operate", "ask", "chat") and \
        result.get("confidence", 0) < floor


if __name__ == "__main__":
    import json
    import os
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "eval"
    if cmd == "classify":
        print(json.dumps(classify(" ".join(sys.argv[2:])), indent=2))
    elif cmd == "eval":
        # measure against this repo's real turns, not invented examples
        msgs = []
        for fn in sorted(os.listdir("chats")):
            if not fn.endswith(".jsonl"):
                continue
            try:
                for line in open(f"chats/{fn}", encoding="utf-8", errors="replace"):
                    d = json.loads(line)
                    if d.get("role") == "user":
                        t = (d.get("text") or "").strip()
                        if 8 < len(t) < 180:
                            msgs.append(t)
            except Exception:
                pass
        tally, amb = {}, 0
        rows = []
        for m in msgs:
            r = classify(m)
            tally[r["intent"]] = tally.get(r["intent"], 0) + 1
            if ambiguous(r):
                amb += 1
            rows.append((r, m))
        print(f"  corpus: {len(msgs)} real user turns")
        print(f"  intents: {tally}")
        print(f"  would escalate to local model: {amb} ({100*amb//max(len(msgs),1)}%)")
        print("\n  build proposals:")
        for r, m in rows:
            if r["intent"] == "build":
                s = r["suggestion"]["args"]
                print(f"    [{r['confidence']:.2f}] {s['kind']:<9} {s['label'][:46]:<46} ← {m[:38]}")
