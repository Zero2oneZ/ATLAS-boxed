#!/usr/bin/env python3
"""Fix invalid JSON backslash escapes in walker parts files.

Walkers sometimes embed regex/JS strings verbatim (\w, \., \', \-),
which are not valid JSON escapes. This doubles any backslash that is
not part of a valid JSON escape sequence (quote, backslash, slash,
b, f, n, r, t, or u+4 hex).
"""
import json, os, re, glob, sys

PARTS = os.path.join(os.path.dirname(__file__), "parts")
VALID = set('"\\/bfnrtu')

def fix(text):
    out = []
    i = 0
    n = len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if not in_str:
            out.append(ch)
            if ch == '"':
                in_str = True
            i += 1
            continue
        # inside a string
        if ch == '\\':
            nxt = text[i+1] if i+1 < n else ''
            if nxt in VALID:
                out.append(ch); out.append(nxt); i += 2; continue
            elif nxt == 'u' and i+5 < n:
                out.append(ch); out.append(nxt); i += 2; continue
            else:
                # invalid escape — double the backslash
                out.append('\\\\'); i += 1; continue
        if ch == '"':
            in_str = False
        out.append(ch)
        i += 1
    return ''.join(out)

def main():
    for path in sorted(glob.glob(os.path.join(PARTS, "*.json"))):
        with open(path) as f:
            raw = f.read()
        try:
            json.loads(raw)
            print(f"OK   {os.path.basename(path)}")
            continue
        except json.JSONDecodeError as e:
            pass
        fixed = fix(raw)
        try:
            data = json.loads(fixed)
            with open(path, 'w') as f:
                f.write(fixed)
            print(f"FIXED {os.path.basename(path)}  ({len(data)} recs)")
        except json.JSONDecodeError as e:
            print(f"STILL BROKEN {os.path.basename(path)}: {e}")
            # show area
            pos = e.pos
            print(f"  ...{fixed[max(0,pos-120):pos+120]!r}")

if __name__ == "__main__":
    main()