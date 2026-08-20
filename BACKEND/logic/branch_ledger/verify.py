"""verify — make closing a branch mechanical instead of honour-system.

branch_ledger.close_branch() takes an `evidence_cid` that nothing checks. On
2026-07-31 it was closed with hand-typed strings ("session-2026-07-31",
"cdc6db859"). A ledger whose closes are unverified records intent, not fact —
it can tell you a branch was marked done, never that the work happened.

This module makes the close deterministic:

    resolve the evidence ref   -> must exist in git, or refuse
    extract its hunks          -> (file, start, count, blake2b of the hunk body)
    check the writeset         -> touched files must match the branch's declared
                                  patterns; violations are recorded, not ignored
    record anchors             -> hunk_hash -> (step, file, lines, ref)
    only then set state='done'

No model is involved in any step. The failure is the useful part: a mismatch
means the branch did not do what it claimed, or its scope was wrong. Both are
signal.

Anchors land in `cold_labels` (slot='hunk'), which already stores addressable
content labels — same table shape as the file labels it holds today. Writesets
land in `bot_memory` keyed by the branch's node_path. No new schema.
"""

import fnmatch
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import time

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
DB = os.path.join(ATLAS, "stores", "bot_memory.sqlite")

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def _db():
    c = sqlite3.connect(DB, isolation_level=None, timeout=8.0)
    c.row_factory = sqlite3.Row
    return c


def _git(*args):
    return subprocess.run(["git", "-C", ATLAS, *args],
                          capture_output=True, text=True, timeout=60)


def ref_exists(ref):
    return _git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode == 0


def hunks_of(ref):
    """[(file, first_new_line, n_lines, hunk_hash, sample)] for one commit."""
    # --unified=0 keeps hunks minimal so a hash identifies a real edit, not the
    # untouched context that happens to surround it.
    r = _git("show", "--format=", "--unified=0", "--no-color", ref)
    if r.returncode != 0:
        return []
    out, cur_file, cur = [], None, None

    def flush():
        if cur and cur["body"]:
            body = "\n".join(cur["body"])
            out.append((cur["file"], cur["start"], cur["count"],
                        hashlib.blake2b(f"{cur['file']}\n{body}".encode(),
                                        digest_size=8).hexdigest(),
                        cur["body"][0][:70]))

    for line in r.stdout.splitlines():
        if line.startswith("diff --git "):
            flush(); cur = None
            m = re.search(r" b/(.+)$", line)
            cur_file = m.group(1) if m else None
        elif line.startswith("@@"):
            flush()
            m = _HUNK_RE.match(line)
            cur = {"file": cur_file, "start": int(m.group(1)) if m else 0,
                   "count": int(m.group(2) or 1) if m else 0, "body": []}
        elif cur is not None and line[:1] in "+-" and not line.startswith(("+++", "---")):
            cur["body"].append(line)
    flush()
    return out


# ── writeset ───────────────────────────────────────────────────────────────
def set_writeset(step_id, patterns):
    """Declare which paths this branch may touch. Globs, repo-relative."""
    c = _db()
    row = c.execute("SELECT node_path FROM plan_steps WHERE step_id=?", (step_id,)).fetchone()
    if not row:
        c.close(); return {"ok": False, "error": f"no step {step_id}"}
    c.execute("""INSERT OR REPLACE INTO bot_memory(bot_name, node_path, key, value, ts)
                 VALUES(?,?,?,?,?)""",
              ("branch_ledger", row["node_path"], "writeset",
               json.dumps(list(patterns)), time.time()))
    c.close()
    return {"ok": True, "step_id": step_id, "writeset": list(patterns)}


def writeset_of(step_id):
    c = _db()
    row = c.execute("SELECT node_path FROM plan_steps WHERE step_id=?", (step_id,)).fetchone()
    if not row:
        c.close(); return None
    r = c.execute("""SELECT value FROM bot_memory
                     WHERE bot_name='branch_ledger' AND node_path=? AND key='writeset'""",
                  (row["node_path"],)).fetchone()
    c.close()
    if not r:
        return None
    try:
        return json.loads(r["value"])
    except Exception:
        return None


def verify(step_id, evidence_ref):
    """Check evidence without mutating anything. Safe to call repeatedly."""
    c = _db()
    step = c.execute("SELECT * FROM plan_steps WHERE step_id=?", (step_id,)).fetchone()
    c.close()
    if not step:
        return {"ok": False, "error": f"no branch {step_id}"}
    if not evidence_ref:
        return {"ok": False, "error": "no evidence ref — a branch cannot close on assertion"}
    if not ref_exists(evidence_ref):
        return {"ok": False, "error": f"evidence ref does not resolve: {evidence_ref!r}"}

    hunks = hunks_of(evidence_ref)
    files = sorted({h[0] for h in hunks})
    ws = writeset_of(step_id)
    violations = []
    if ws:
        for f in files:
            if not any(fnmatch.fnmatch(f, p) for p in ws):
                violations.append(f)

    return {
        "ok": not violations,
        "step_id": step_id,
        "title": step["title"],
        "ref": evidence_ref,
        "files": files,
        "hunks": len(hunks),
        "writeset": ws,
        "violations": violations,
        "note": None if ws else "no writeset declared — evidence checked, scope unchecked",
    }


def record_anchors(step_id, evidence_ref, hunks):
    """hunk_hash -> (step, file, lines, ref). The example's anchors.bb.

    Row key is "<hunk_hash>:<step_id>", not the bare hunk hash. cold_labels has
    `cold_hash` as PRIMARY KEY, so keying on the hunk alone means two branches
    closing against the same commit silently overwrite each other — observed
    2026-08-01, step 28 erased step 40's anchors. A hunk legitimately carries
    several anchors over time (that is the whole point of the chronology), so
    the step is part of the identity. The bare hunk hash stays in meta_json so
    content lookup still works.
    """
    c = _db()
    n = 0
    for f, start, count, h, sample in hunks:
        c.execute("""INSERT OR REPLACE INTO cold_labels
                     (cold_hash, slot, type, ts, stream_id, snippet, meta_json, bb_token)
                     VALUES(?,?,?,?,?,?,?,?)""",
                  (f"{h}:{step_id}", "hunk", "diff", time.time(), f"step:{step_id}", sample,
                   json.dumps({"hunk": h, "step_id": step_id, "file": f, "start": start,
                               "count": count, "ref": evidence_ref}),
                   f"#{h[:8]}"))
        n += 1
    c.close()
    return n


def anchors_by_hunk(hunk_hash):
    """Every branch that ever touched this exact hunk — the chronology."""
    c = _db()
    rows = [dict(r) for r in c.execute(
        "SELECT cold_hash, ts, snippet, meta_json FROM cold_labels WHERE slot='hunk'")]
    c.close()
    out = []
    for r in rows:
        try:
            m = json.loads(r["meta_json"])
        except Exception:
            continue
        if m.get("hunk") == hunk_hash:
            out.append({"step_id": m["step_id"], "ref": m["ref"],
                        "file": m["file"], "ts": r["ts"]})
    return sorted(out, key=lambda x: x["ts"])


def close_verified(step_id, evidence_ref, force=False, confirmed_by="tom"):
    """The only sanctioned close. Refuses on unresolvable or out-of-scope evidence."""
    rep = verify(step_id, evidence_ref)
    if not rep.get("ok") and not force:
        rep["refused"] = True
        rep["hint"] = ("evidence touches files outside the writeset"
                       if rep.get("violations") else rep.get("error"))
        return rep

    hunks = hunks_of(evidence_ref)
    rep["anchors_recorded"] = record_anchors(step_id, evidence_ref, hunks)
    c = _db()
    c.execute("""UPDATE plan_steps SET state='done', evidence_cid=?, confirmed_by=?
                 WHERE step_id=?""", (evidence_ref, confirmed_by, step_id))
    c.close()
    rep["closed"] = True
    rep["forced"] = bool(force and rep.get("violations"))
    return rep


def anchors_for(path):
    """Which branches touched this file — the reverse lookup that makes it useful."""
    c = _db()
    rows = [dict(r) for r in c.execute(
        "SELECT cold_hash, snippet, meta_json FROM cold_labels WHERE slot='hunk'")]
    c.close()
    out = []
    for r in rows:
        try:
            m = json.loads(r["meta_json"])
        except Exception:
            continue
        if m.get("file") == path:
            out.append({"hunk": m.get("hunk", r["cold_hash"]), "step_id": m["step_id"],
                        "lines": f"{m['start']}-{m['start']+max(m['count'],1)-1}",
                        "ref": m["ref"], "sample": r["snippet"]})
    return sorted(out, key=lambda x: (x["step_id"], x["lines"]))


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    if cmd == "verify":
        print(json.dumps(verify(int(sys.argv[2]), sys.argv[3]), indent=2))
    elif cmd == "close":
        print(json.dumps(close_verified(int(sys.argv[2]), sys.argv[3],
                                        force="--force" in sys.argv), indent=2))
    elif cmd == "writeset":
        print(json.dumps(set_writeset(int(sys.argv[2]), sys.argv[3:]), indent=2))
    elif cmd == "anchors":
        print(json.dumps(anchors_for(sys.argv[2]), indent=2))
    else:
        print("verify <step> <ref> | close <step> <ref> [--force] | "
              "writeset <step> <glob>... | anchors <path>")
