#!/usr/bin/env python3
"""Repair truncated records in a parts JSON file.

Some walker records lost their trailing `severity`/`status`/`}` fields,
ending right after the `bugs` string. This script scans line-by-line:
any record line that starts with `{"file":` and ends with `",` (i.e. the
bugs string closed but no `}`) gets `"severity": <inferred>, "status": "buggy"}`
appended. Severity is inferred from bug-text keywords.
"""
import re, sys, json

PATH = sys.argv[1] if len(sys.argv) > 1 else "parts/backend_electron.json"

def infer_severity(bugs: str) -> str:
    b = bugs.lower()
    high = ["xss", "stored xss", "unauthenticated", "remote script injection",
            "arbitrary css", "exploitable", "throws uncaught", "referenceerror",
            "no origin check", "persistent stored xss", "injection"]
    med = ["no auth", "no escaping", "malicious", "unhandled", "500",
           "no validation", "not validated", "race", "silent", "no .catch",
           "not verified", "non-atomic", "broad except"]
    for kw in high:
        if kw in b:
            return "high"
    for kw in med:
        if kw in b:
            return "med"
    return "low"

def main():
    with open(PATH) as f:
        lines = f.readlines()
    out = []
    fixed = 0
    for ln in lines:
        stripped = ln.rstrip("\n")
        # record line begins with optional spaces then { and has "file":
        if re.match(r'^\s*\{".*"\s*:\s*"', stripped) and '"file":' in stripped:
            # broken if ends with `",` (bugs string closed, no `}`)
            if stripped.endswith('",') and not stripped.endswith('"},'):
                # extract the bugs value (last "bugs": "...") to infer severity
                m = re.search(r'"bugs":\s*("((?:[^"\\]|\\.)*)")\s*,?\s*$', stripped)
                if m:
                    bugs_text = m.group(2)
                    sev = infer_severity(bugs_text)
                    # replace trailing `",` with `", "severity": "...", "status": "buggy"},`
                    new = stripped[:-2] + ', "severity": "' + sev + '", "status": "buggy"},'
                    out.append(new + "\n")
                    fixed += 1
                    continue
        out.append(ln)
    with open(PATH, "w") as f:
        f.writelines(out)
    # validate
    with open(PATH) as f:
        data = json.load(f)
    print(f"repaired {fixed} truncated records; file now valid: {len(data)} recs")

if __name__ == "__main__":
    main()