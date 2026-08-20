"""chat_link — what did this chat actually produce, and does it earn its place?

THE RULE (2026-08-01): a chat that generated nothing novel drops below Loose
chats. Chats that minted a node, wrote an artifact or closed a branch stay up.

That rule was unimplementable because nothing linked a chat to its output:
227 chat files on disk, 84 with content, and neither node_registry nor
plan_steps carried a chat column. plans.chat_id existed and was populated once
in nine rows.

No schema change. bot_memory is already a generic (bot_name, node_path, key,
value) store — the same one holding branch writesets — so a link is a row:

    bot_name='chat_link'  node_path='chats/<id>'  key='<kind>:<ref>'

Novelty is COUNTED, never judged. A chat is novel if it produced something that
outlived it: a node in the registry, an artifact with a CID, or a verified
branch close. Message volume is explicitly not novelty — this codebase already
proved that, with 24,918 chat turns of which 99.3% were one daemon re-scraping
the same DOM.
"""

import json
import os
import re
import sqlite3
import sys
import time

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
DB = os.path.join(ATLAS, "stores", "bot_memory.sqlite")
CHATS = os.path.join(ATLAS, "chats")

# Noise is defined once, in token_gate/intent.py. Importing it rather than
# re-listing it is the whole point: a second copy drifts within a day.
try:
    sys.path.insert(0, os.path.join(ATLAS, "BACKEND", "logic", "token_gate"))
    from intent import is_noise as _is_noise           # noqa: E402
except Exception:                                       # keep chat_link usable alone
    def _is_noise(_t):
        return False

# category → the layer a chat belongs to when it references that kind of work.
# Order matters: first match wins, most specific first.
CATEGORIES = [
    ("image",    r"\b(image|picture|photo|flux|sdxl|comfy|lora|img2img|render)\b"),
    ("video",    r"\b(video|clip|frame|ltx|hunyuan|walkthrough|splat)\b"),
    ("3d",       r"\b(3d|mesh|glb|blender|trellis|geometry)\b"),
    ("code",     r"\b(function|refactor|commit|bug|python|def |class |import )\b"),
    ("workflow", r"\b(workflow|pipeline|dag|automation|trigger|cron)\b"),
    ("data",     r"\b(sqlite|database|query|schema|table|csv|json)\b"),
    ("web",      r"\b(scrape|http|url|cookie|browser|fetch)\b"),
]


def _db():
    c = sqlite3.connect(DB, isolation_level=None, timeout=8.0)
    c.row_factory = sqlite3.Row
    return c


def link(chat_id, kind, ref):
    """Record that a chat produced something. Called at mint/close time."""
    c = _db()
    c.execute("""INSERT OR REPLACE INTO bot_memory(bot_name, node_path, key, value, ts)
                 VALUES(?,?,?,?,?)""",
              ("chat_link", f"chats/{chat_id}", f"{kind}:{ref}",
               json.dumps({"kind": kind, "ref": ref, "ts": time.time()}), time.time()))
    c.close()
    return {"ok": True, "chat": chat_id, "kind": kind, "ref": ref}


def produced(chat_id):
    c = _db()
    rows = [dict(r) for r in c.execute(
        "SELECT key, value, ts FROM bot_memory WHERE bot_name='chat_link' AND node_path=?",
        (f"chats/{chat_id}",))]
    c.close()
    out = []
    for r in rows:
        try:
            out.append(json.loads(r["value"]))
        except Exception:
            k = r["key"]
            out.append({"kind": k.split(":", 1)[0], "ref": k.split(":", 1)[-1]})
    return out


def _read_chat(path):
    turns = []
    try:
        for line in open(path, encoding="utf-8", errors="replace"):
            line = line.strip()
            if line:
                try:
                    turns.append(json.loads(line))
                except Exception:
                    pass
    except Exception:
        pass
    return turns


def _clean(t):
    return re.sub(r"\s+", " ", (t.get("text") or t.get("content") or "")).strip()


def label_of(turns, fallback):
    """A generalized label: what this chat is CURRENTLY about.

    First-turn labelling is wrong for anything long-lived — the macro chat's
    first human turn is `!echo ATLAS-bash-live`, which describes months of work
    not at all. Short chats are still summarised by their opening ask, because
    for them the opening ask IS the subject.

    Commands and the app's own auto-label prompts are skipped: they are the
    system talking to itself, not the human stating a subject.
    """
    # ONE noise definition, owned by intent.is_noise. This module used to carry
    # its own list, and the two drifted immediately: intent knew "Continue. Be
    # specific. Don't repeat what was already said" was a machine prompt while
    # chat_link did not, so it surfaced twice as a chat label in the rail.
    def usable(txt):
        if len(txt) <= 12:
            return False
        if _is_noise(txt):
            return False
        return txt[0] not in "!/"          # bash toggle / slash command

    human = [_clean(t) for t in turns if t.get("role") == "user"]
    human = [h for h in human if h]
    if not human:
        return fallback
    # long-lived chat → most recent subject; short chat → the opening ask
    ordered = list(reversed(human)) if len(human) > 4 else human
    for txt in ordered:
        if usable(txt):
            return txt[:58] + ("…" if len(txt) > 58 else "")
    # Every turn was noise or a command. The fallback used to return one anyway,
    # which is how "Continue. Be specific. Don't repeat what was already said"
    # survived the filter and appeared as a chat label. A chat whose only content
    # is the system talking to itself has no subject — say so.
    return f"(no subject · {fallback})"


def categories_of(turns, limit=3):
    """Which layers this chat touches — drives the colour coding in the tree."""
    blob = " ".join((t.get("text") or t.get("content") or "") for t in turns[:60]).lower()
    hits = [name for name, pat in CATEGORIES if re.search(pat, blob)]
    return hits[:limit]


def rank(include_empty=False):
    """Every chat, ordered by whether it earned its place.

    tier 0  produced something that outlived it   (node / artifact / closed branch)
    tier 1  substantive conversation, nothing produced yet
    tier 2  nothing novel — these belong BELOW Loose chats
    """
    out = []
    if not os.path.isdir(CHATS):
        return out
    for fn in sorted(os.listdir(CHATS)):
        if not fn.endswith(".jsonl"):
            continue
        cid = fn[:-6]
        path = os.path.join(CHATS, fn)
        turns = _read_chat(path)
        if not turns and not include_empty:
            continue
        prod = produced(cid)
        human = [t for t in turns if t.get("role") == "user"]
        tier = 0 if prod else (1 if len(human) >= 2 else 2)
        out.append({
            "chat": cid,
            "label": label_of(turns, cid),
            "tier": tier,
            "produced": len(prod),
            "produced_kinds": sorted({p.get("kind") for p in prod}) if prod else [],
            "turns": len(turns),
            "human_turns": len(human),
            "categories": categories_of(turns),
            "mtime": os.path.getmtime(path),
            "below_loose": tier == 2,
        })
    out.sort(key=lambda x: (x["tier"], -x["mtime"]))
    return out


def backfill():
    """Attach existing evidence to chats where the link can be inferred.

    Only from records that already name a chat — plans.chat_id and
    cold_labels.stream_id. Nothing is guessed: an unlinkable output stays
    unlinked rather than being attributed to the wrong conversation.
    """
    c = _db()
    n = 0
    for r in c.execute("SELECT plan_cid, chat_id FROM plans WHERE chat_id IS NOT NULL"):
        for s in c.execute("SELECT step_id, evidence_cid FROM plan_steps "
                           "WHERE plan_cid=? AND state='done' AND evidence_cid IS NOT NULL",
                           (r["plan_cid"],)).fetchall():
            link(r["chat_id"], "branch", str(s["step_id"])); n += 1
    c.close()
    return {"ok": True, "linked": n}


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "rank"
    if cmd == "rank":
        rows = rank()
        t = {0: 0, 1: 0, 2: 0}
        for r in rows:
            t[r["tier"]] = t.get(r["tier"], 0) + 1
        print(f"  {len(rows)} chats · produced={t[0]} conversation={t[1]} below-loose={t[2]}\n")
        for r in rows[:18]:
            mark = "▲" if r["tier"] == 0 else ("·" if r["tier"] == 1 else "▽")
            cats = ",".join(r["categories"]) or "-"
            print(f"  {mark} [{r['produced']}] {cats:<16} {r['label'][:52]}")
    elif cmd == "link":
        print(json.dumps(link(sys.argv[2], sys.argv[3], sys.argv[4])))
    elif cmd == "produced":
        print(json.dumps(produced(sys.argv[2]), indent=2))
    elif cmd == "backfill":
        print(json.dumps(backfill()))
