#!/usr/bin/env python3
"""Load walker parts JSON into the nixstring_browser_debug.db.

Reads every *.json in parts/, inserts each function record, updates the
files table with walked=1 + fn_count + bugs_found, and writes a coverage
pass row. Idempotent: clears functions/files/coverage pass counter first.
"""
import json, os, sqlite3, sys, glob

DB = os.path.join(os.path.dirname(__file__), "nixstring_browser_debug.db")
PARTS = os.path.join(os.path.dirname(__file__), "parts")

def main(pass_no=None):
    conn = sqlite3.connect(DB)
    c = conn.cursor()
    # Determine pass number
    if pass_no is None:
        c.execute("SELECT COALESCE(MAX(pass),0)+1 FROM coverage")
        pass_no = c.fetchone()[0]
    # Wipe function rows from prior load (re-load fresh each pass)
    c.execute("DELETE FROM functions")
    c.execute("DELETE FROM files")

    files_stat = {}   # path -> {lines, purpose, fn_count, bugs}
    total_fn = 0
    total_bugs = 0
    parts_loaded = 0

    for path in sorted(glob.glob(os.path.join(PARTS, "*.json"))):
        try:
            with open(path) as f:
                recs = json.load(f)
        except Exception as e:
            print(f"  ! bad json {path}: {e}", file=sys.stderr)
            continue
        if not isinstance(recs, list):
            print(f"  ! not a list {path}", file=sys.stderr)
            continue
        parts_loaded += 1
        for r in recs:
            if not isinstance(r, dict) or "fn_name" not in r:
                continue
            file = r.get("file", "?")
            bugs = (r.get("bugs") or "").strip()
            sev = (r.get("severity") or "none").strip() or "none"
            status = "buggy" if bugs and bugs.lower() not in ("", "none") else "mapped"
            c.execute(
                "INSERT INTO functions (file,fn_name,line,kind,signature,what_it_does,leads_to,bugs,severity,status,mapped_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (file, r.get("fn_name","?"), r.get("line"), r.get("kind"),
                 r.get("signature"), r.get("what_it_does"), r.get("leads_to"),
                 bugs, sev, status, f"pass{pass_no}"),
            )
            st = files_stat.setdefault(file, {"fn_count":0,"bugs":0})
            st["fn_count"] += 1
            if status == "buggy":
                st["bugs"] += 1
                total_bugs += 1
            total_fn += 1

    # files table
    for file, st in files_stat.items():
        c.execute("INSERT OR REPLACE INTO files (path,lines,purpose,fn_count,walked,bugs_found) VALUES (?,?,?,?,1,?)",
                  (file, st.get("lines"), st.get("purpose"), st["fn_count"], st["bugs"]))

    # coverage row
    c.execute("INSERT INTO coverage (pass,files_total,files_walked,functions_total,functions_mapped,bugs_total,notes) VALUES (?,?,?,?,?,?,?)",
              (pass_no, len(files_stat), len(files_stat), total_fn, total_fn, total_bugs,
               f"loaded {parts_loaded} parts files"))
    conn.commit()

    # Summary
    print(f"== pass {pass_no} ==")
    print(f"  parts files loaded : {parts_loaded}")
    print(f"  files walked       : {len(files_stat)}")
    print(f"  functions mapped   : {total_fn}")
    print(f"  bugs flagged       : {total_bugs}")
    # top buggy files
    c.execute("SELECT path, bugs_found, fn_count FROM files WHERE bugs_found>0 ORDER BY bugs_found DESC LIMIT 10")
    rows = c.fetchall()
    if rows:
        print("  buggiest files:")
        for p,b,n in rows:
            print(f"    {b:3d} bugs / {n:3d} fns  {p}")
    # severity hist
    c.execute("SELECT severity, COUNT(*) FROM functions GROUP BY severity")
    print("  severity:", dict(c.fetchall()))
    c.execute("SELECT kind, COUNT(*) FROM functions GROUP BY kind ORDER BY 2 DESC LIMIT 12")
    print("  kinds:", dict(c.fetchall()))
    conn.close()
    return total_fn, total_bugs, len(files_stat)

if __name__ == "__main__":
    main()