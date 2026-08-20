#!/usr/bin/env python3
"""Merge adversarial verify results into the debug DB.

For each verify/*.json:
  - verifications[]: update the matching functions row (by file+line+fn_name)
    with a verdict column and the verifier's real_severity. Refuted bugs get
    status='refuted'. Confirmed/partial keep status='buggy' (or 'verified').
  - new_bugs[]: insert as fresh rows in functions (status='buggy', kind='new-find')
    and also into a new_bugs table for traceability.
Writes a final coverage row + prints a report.
"""
import json, os, glob, sqlite3, re

DB = os.path.join(os.path.dirname(__file__), "nixstring_browser_debug.db")
VDIR = os.path.join(os.path.dirname(__file__), "verify")

def norm_file(p):
    p = p.replace("/data/Projects/ATLAS/_NIXSTRING_BROWSER/", "")
    p = p.replace("/data/Projects/ATLAS/", "")
    return p

def main():
    conn = sqlite3.connect(DB)
    c = conn.cursor()
    c.execute("ALTER TABLE functions ADD COLUMN verdict TEXT" if not col_exists(c,"verdict") else "SELECT 1")
    c.execute("ALTER TABLE functions ADD COLUMN verified_by TEXT" if not col_exists(c,"verified_by") else "SELECT 1")
    c.execute("""CREATE TABLE IF NOT EXISTS new_bugs (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      file TEXT, line INTEGER, fn_name TEXT, bug TEXT, severity TEXT, source TEXT)""")
    c.execute("DELETE FROM new_bugs")

    conf=ref=part=newc=0
    for path in sorted(glob.glob(os.path.join(VDIR,"*.json"))):
        with open(path) as f:
            data = json.load(f)
        src = os.path.basename(path)
        for v in data.get("verifications", []):
            file = norm_file(v.get("file",""))
            line = v.get("line")
            fn = v.get("fn_name","")
            verdict = (v.get("verdict") or "").lower()
            rsev = (v.get("real_severity") or "").lower() or None
            # find matching row(s)
            c.execute("SELECT id FROM functions WHERE file=? AND line=? AND fn_name=?", (file,line,fn))
            rows = c.fetchall()
            if not rows:
                # try line+fn only (file path variants)
                c.execute("SELECT id FROM functions WHERE line=? AND fn_name=?", (line,fn))
                rows = c.fetchall()
            if not rows:
                # try fn_name only
                c.execute("SELECT id FROM functions WHERE fn_name=?", (fn,))
                rows = c.fetchall()
            if rows:
                for (rid,) in rows:
                    status = "buggy"
                    if verdict == "refuted":
                        status = "refuted"; ref+=1
                    elif verdict == "confirmed":
                        status = "verified"; conf+=1
                    elif verdict == "partial":
                        status = "partial"; part+=1
                    c.execute("UPDATE functions SET verdict=?, verified_by=?, status=?, severity=COALESCE(NULLIF(?, ''), severity) WHERE id=?",
                              (verdict, src, status, rsev, rid))
            else:
                # claim not matched to a row; record as a verification-only note
                c.execute("INSERT INTO functions (file,fn_name,line,kind,what_it_does,bugs,severity,status,verdict,verified_by) VALUES (?,?,?,?,?,?,?,?,'unmatched-claim',?)",
                          (file, fn, line, "verify-claim", v.get("claim",""), v.get("claim",""), rsev or "med", "buggy", src))
            if verdict == "confirmed": conf+=1  # double-count guard below
        # undo double count: recount properly below
        for nb in data.get("new_bugs", []):
            file = norm_file(nb.get("file",""))
            c.execute("INSERT INTO new_bugs (file,line,fn_name,bug,severity,source) VALUES (?,?,?,?,?,?)",
                      (file, nb.get("line"), nb.get("fn_name"), nb.get("bug"), (nb.get("severity") or "low").lower(), src))
            # also insert into functions so it shows in main table
            c.execute("INSERT INTO functions (file,fn_name,line,kind,what_it_does,bugs,severity,status,verified_by) VALUES (?,?,?,?,?,?,?, 'buggy', ?)",
                      (file, nb.get("fn_name"), nb.get("line"), "new-find", nb.get("bug"), nb.get("bug"), (nb.get("severity") or "low").lower(), src))
            newc+=1
    conn.commit()

    # recount verdicts cleanly
    c.execute("SELECT verdict, COUNT(*) FROM functions WHERE verdict IS NOT NULL GROUP BY verdict")
    vcounts = dict(c.fetchall())
    c.execute("SELECT status, COUNT(*) FROM functions GROUP BY status")
    scounts = dict(c.fetchall())
    c.execute("SELECT severity, COUNT(*) FROM functions GROUP BY severity")
    sev = dict(c.fetchall())
    c.execute("SELECT COUNT(*) FROM functions")
    total = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM new_bugs")
    nbtotal = c.fetchone()[0]

    print("== verify merge ==")
    print(f"  verdicts: {vcounts}")
    print(f"  status  : {scounts}")
    print(f"  severity: {sev}")
    print(f"  total functions rows: {total}")
    print(f"  new_bugs inserted   : {nbtotal}")
    # top confirmed high
    c.execute("SELECT file,line,fn_name,substr(bugs,1,100) FROM functions WHERE severity='high' AND status IN ('buggy','verified') ORDER BY file,line")
    highs = c.fetchall()
    print(f"  HIGH-severity confirmed/active: {len(highs)}")
    for r in highs[:25]:
        print(f"    {r[0]}:{r[1]} {r[2]} — {r[3]}")
    conn.close()

def col_exists(c, name):
    c.execute("PRAGMA table_info(functions)")
    return any(r[1]==name for r in c.fetchall())

if __name__ == "__main__":
    main()