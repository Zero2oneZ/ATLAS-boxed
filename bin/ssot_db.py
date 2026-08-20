#!/usr/bin/env python3
"""ssot_db.py — ATLAS single-source-of-truth vector index.

ONE store for the whole system: code (bin/server/fn/data/gui-docs) + session chats,
every row keyed by a canonical fractal coordinate (grammar locked by the agentic scan):

    [{[-1,A]{[0,<region>]{[1,<slug>]{[2,<sub>]}}}}]
      -1=A (ATLAS root) · 0=region {bin server fn data gui-docs chats} · 1+=component slug
    coord = primary key (prefix-queryable) · region = cheap facet · path = human anchor

Pure stdlib + local ollama. No torch/faiss/numpy. Vectors unit-normalized at write so
query-time cosine == dot product. Content-hash cache skips unchanged chunks on re-index.

  python3 ssot_db.py build                 # code SSoT: bin server fn data gui-docs (396 units)
  python3 ssot_db.py chats [cap]           # session chats, redacted, turn-windowed (heavy; cap=300)
  python3 ssot_db.py query "q" [--region R] [--prefix '[{[-1,A]{[0,bin'] [-k N]
  python3 ssot_db.py stats                 # row counts per region (validation)
"""
import json, os, glob, re, urllib.request, math, sys, hashlib, heapq, datetime
from collections import defaultdict

OLLAMA       = "http://localhost:11434/api/embeddings"      # legacy: {prompt} -> {embedding}
OLLAMA_EMBED = "http://localhost:11434/api/embed"           # modern: {input}  -> {embeddings:[[...]]}
MODEL  = os.environ.get("SSOT_MODEL", "nomic-embed-text")   # real embed model; qwen2.5:0.5b = weak fallback
A      = "/data/Projects/ATLAS"
STORE  = f"{A}/ssot.index.jsonl"
CACHE  = f"{A}/.ssot_cache.json"
TEMPORAL = f"{A}/ssot.temporal.json"                    # append-only supersession sidecar (index untouched)

def parse_ts(s):
    try: return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception: return 0.0

# ── secrets never get embedded ──────────────────────────────────────────────
REDACT = [re.compile(p) for p in (
    r"sk-[A-Za-z0-9]{16,}", r"ghp_[A-Za-z0-9]{20,}", r"hf_[A-Za-z0-9]{20,}",
    r"AKIA[0-9A-Z]{12,}", r"AIza[0-9A-Za-z_\-]{20,}", r"-----BEGIN[^-]+PRIVATE KEY-----",
    r"\b[A-Fa-f0-9]{40,}\b")]
SKIP = ("keychain.json", ".env", "secrets", "credential", "token.json", ".key")

def redact(t):
    for r in REDACT: t = r.sub("«REDACTED»", t)
    return t

# ── coordinate canonicalizer (the SSoT key generator) ────────────────────────
def slug(s):
    return re.sub(r"[^a-z0-9]+", "_", str(s).lower()).strip("_") or "x"

def coord(region, *segs):
    """[{[-1,A]{[0,region]{[1,seg1]{[2,seg2]{}}}}}] — strict containment; depth = nesting level."""
    children = ""                                    # leaf has empty children braces
    for i, s in enumerate(reversed(segs)):
        d = len(segs) - i                            # 1..len, deepest first
        children = f"[{d},{slug(s)}]{{{children}}}"   # each level WRAPS the level below it
    return f"[{{[-1,A]{{[0,{region}]{{{children}}}}}}}]"

# ── embedding (unit-normalized) + content cache ──────────────────────────────
def _cache():
    return json.load(open(CACHE)) if os.path.exists(CACHE) else {}

def embed(text):
    text = text[:2000]; v = None
    try:                                                    # modern endpoint (nomic/bge/mxbai)
        body = json.dumps({"model": MODEL, "input": text}).encode()
        req  = urllib.request.Request(OLLAMA_EMBED, data=body, headers={"Content-Type": "application/json"})
        d = json.load(urllib.request.urlopen(req, timeout=60))
        v = d.get("embeddings"); v = v[0] if v and isinstance(v[0], list) else (v or d.get("embedding"))
    except Exception: v = None
    if not v:                                               # legacy fallback (chat models as embedders)
        try:
            body = json.dumps({"model": MODEL, "prompt": text}).encode()
            req  = urllib.request.Request(OLLAMA, data=body, headers={"Content-Type": "application/json"})
            v = json.load(urllib.request.urlopen(req, timeout=60)).get("embedding")
        except Exception: v = None
    if not v: return None
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n else v

# ── chunkers per region ──────────────────────────────────────────────────────
def read(path):
    try: return open(path, errors="ignore").read()
    except Exception: return ""

def chunk_code(txt):
    """split source on top-level def/cmd_/function boundaries; (name, body) pairs."""
    lines = txt.splitlines(keepends=True)
    cuts, names = [], []
    for i, ln in enumerate(lines):
        m = re.match(r"(?:def|async def)\s+(\w+)|^(cmd_\w+)\(\)|^function\s+(\w+)|^(\w[\w-]*)\(\)\s*\{", ln)
        if m and not ln.startswith((" ", "\t")):
            cuts.append(i); names.append(next(g for g in m.groups() if g))
    if not cuts: return [(None, txt)]
    out, cuts = [], cuts + [len(lines)]
    if cuts[0] > 0: out.append((None, "".join(lines[:cuts[0]])))   # module header
    for j in range(len(names)):
        out.append((names[j], "".join(lines[cuts[j]:cuts[j+1]])))
    return out

def chunk_doc(txt):
    """split markdown on H2 (## ) section boundaries; (heading, body) pairs."""
    parts = re.split(r"(?m)^(##\s+.*)$", txt)
    if len(parts) <= 1: return [(None, txt)]
    out = [(None, parts[0])] if parts[0].strip() else []
    for i in range(1, len(parts), 2):
        out.append((parts[i].lstrip("# ").strip()[:48], parts[i] + (parts[i+1] if i+1 < len(parts) else "")))
    return out

# ── the build: code SSoT ──────────────────────────────────────────────────────
REGIONS = {
    "bin":      [f"{A}/bin/*"],
    "server":   [f"{A}/server.py", f"{A}/app/*.py", f"{A}/cc_cloud.py"],
    "fn":       [f"{A}/fn/*.html"],
    "gui-docs": [f"{A}/*.md"],
    "data":     [f"{A}/*.jsonl", f"{A}/atoms/*.json", f"{A}/presence/*.json"],
}

def build():
    cache = _cache(); rows = []; counts = {}
    for region, pats in REGIONS.items():
        for pat in pats:
            for path in sorted(glob.glob(pat)):
                if not os.path.isfile(path) or any(s in path.lower() for s in SKIP): continue
                rel = path.replace(A + "/", "")
                if region == "data":
                    # one descriptive chunk per state file (don't embed raw logs)
                    pieces = [(None, f"{rel} — ATLAS {region} artifact. head:\n{read(path)[:1200]}")]
                elif region in ("gui-docs",):
                    pieces = chunk_doc(read(path))
                elif region == "fn":
                    pieces = [(os.path.basename(path)[:-5], read(path))]   # one row per fn card
                else:  # bin, server → per function/route
                    pieces = chunk_code(read(path))
                fslug = slug(os.path.basename(path))
                for name, body in pieces:
                    body = redact(body.strip())
                    if len(body) < 12: continue
                    c = coord(region, fslug, name) if name else coord(region, fslug)
                    h = hashlib.blake2b((MODEL + c + body).encode(), digest_size=16).hexdigest()
                    v = cache.get(h) or embed(body)
                    if not v: continue
                    cache[h] = v
                    rows.append({"coord": c, "region": region, "path": rel, "kind": "code",
                                 "name": name, "text": body[:500], "vec": v})
                    counts[region] = counts.get(region, 0) + 1
    _write(rows); json.dump(cache, open(CACHE, "w"))
    print(f"built code SSoT → {len(rows)} rows", dict(sorted(counts.items())))

# ── chats ingest (heavy; capped, redacted, turn-windowed) ─────────────────────
def chats(cap=300):
    cache = _cache(); rows = []; n = 0; win = 3
    _purge_region("chats")                              # idempotent: re-runs don't duplicate
    sources = sorted(glob.glob(f"{A}/chats/*.jsonl")) + sorted(glob.glob(f"{A}/dataset/cc-chats.jsonl")) \
              + sorted(glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl")))
    for path in sources:
        if n >= cap: break
        sess = slug(os.path.basename(path)[:24])
        proj = slug(os.path.basename(os.path.dirname(path))[:32])   # project bucket from path
        turns = []                                       # (ts, text) per turn
        for ln in open(path, errors="ignore"):
            try: o = json.loads(ln)
            except Exception: continue
            msg = o.get("message", o); role = msg.get("role") or o.get("type", "")
            c = msg.get("content", "")
            if isinstance(c, list): c = " ".join(b.get("text", "") for b in c if isinstance(b, dict))
            if isinstance(c, str) and c.strip(): turns.append((parse_ts(o.get("timestamp")), f"[{role}] {c.strip()}"))
        for w in range(0, len(turns), win):
            if n >= cap: break
            window = turns[w:w+win]
            body = redact("\n".join(t for _, t in window))[:1800]
            if len(body) < 24: continue
            c = coord("chats", sess, f"turn_{w}")
            h = hashlib.blake2b((MODEL + c + body).encode(), digest_size=16).hexdigest()
            v = cache.get(h) or embed(body)
            if not v: continue
            cache[h] = v
            rows.append({"coord": c, "region": "chats", "path": f"{path}#{w}", "kind": "chat",
                         "name": f"turn_{w}", "ts": window[0][0], "project": proj, "text": body[:500], "vec": v})
            n += 1
    _write(rows); json.dump(cache, open(CACHE, "w"))
    print(f"embedded {len(rows)} chat-turn rows (cap={cap}) from {len(sources)} sessions")

# ── temporal normalization: classify → time-order → supersede (append-only) ───
def temporal(thr=0.74):                                 # 0.74 tuned for nomic-embed-text (qwen needed ~0.62)
    """Cluster chat rows by cosine, then within each topic the LATEST turn is the canonical
    head; older turns are marked superseded. Writes a sidecar — the index is never mutated.
    This is the chain rule: new extends, old is preserved + flagged, drift stays auditable."""
    rows = [r for r in _load() if r["region"] == "chats" and r.get("vec")]
    cents = []                                           # (centroid_unit_vec, topic_id, count)
    for r in rows:
        v = r["vec"]; best, bi = -1.0, -1
        for i, (c, _, _) in enumerate(cents):
            s = sum(x * y for x, y in zip(v, c))
            if s > best: best, bi = s, i
        if best >= thr:
            r["topic"] = cents[bi][1]                     # join nearest topic
        else:
            tid = f"topic_{len(cents)}"; cents.append((v, tid, 1)); r["topic"] = tid
    buckets = defaultdict(list)
    for r in rows: buckets[r["topic"]].append(r)
    sidecar, superseded = {}, 0
    for tid, rs in buckets.items():
        rs.sort(key=lambda r: r.get("ts", 0.0))          # oldest → newest
        head = rs[-1]                                    # latest = canonical head
        for r in rs:
            cur = r is head
            if not cur: superseded += 1
            sidecar[r["coord"]] = {"topic": tid, "status": "current" if cur else "superseded",
                                   "superseded_by": None if cur else head["coord"],
                                   "head_coord": head["coord"], "ts": r.get("ts", 0.0)}
    json.dump(sidecar, open(TEMPORAL, "w"))
    multi = {t: rs for t, rs in buckets.items() if len(rs) > 1}
    print(f"temporal pass: {len(rows)} chat rows → {len(buckets)} topics "
          f"({len(multi)} with history), {superseded} superseded, {len(rows)-superseded} current heads")
    if multi:                                            # show one lineage as proof
        tid, rs = max(multi.items(), key=lambda kv: len(kv[1]))
        rs.sort(key=lambda r: r.get("ts", 0.0))
        print(f"\n  e.g. {tid} ({len(rs)} turns), oldest→head:")
        for r in (rs[0], rs[-1]):
            st = "HEAD/current" if r is rs[-1] else "superseded"
            when = datetime.datetime.fromtimestamp(r["ts"]).isoformat()[:16] if r.get("ts") else "?"
            print(f"    [{st:12}] {when}  {r['text'][:80].strip()}")

# ── store I/O + query ──────────────────────────────────────────────────────────
def _write(rows):
    with open(STORE, "a") as f:
        for r in rows: f.write(json.dumps(r) + "\n")

def _load():
    return [json.loads(l) for l in open(STORE)] if os.path.exists(STORE) else []

def _purge_region(reg):
    if not os.path.exists(STORE): return
    keep = [l for l in open(STORE) if json.loads(l).get("region") != reg]
    open(STORE, "w").writelines(keep)

def query(q, k=5, region=None, prefix=None, current=False):
    qv = embed(q); rows = _load()
    if current and os.path.exists(TEMPORAL):             # drop superseded chat turns
        sc = json.load(open(TEMPORAL))
        rows = [r for r in rows if sc.get(r["coord"], {}).get("status") != "superseded"]
    if region: rows = [r for r in rows if r["region"] == region]
    if prefix: rows = [r for r in rows if r["coord"].startswith(prefix)]
    scored = heapq.nlargest(k, ((sum(x*y for x, y in zip(qv, r["vec"])), r) for r in rows), key=lambda x: x[0])
    flt = f" region={region}" if region else ""; flt += f" prefix={prefix}" if prefix else ""; flt += " current-only" if current else ""
    print(f'QUERY: "{q}"  ({len(rows)} rows{flt})\n')
    for s, r in scored:
        print(f"  [{s:.3f}] {r['region']:8} {r['coord']}")
        print(f"          {r['path']}  ·  {r['text'][:110].strip().replace(chr(10),' ')}")

def stats():
    rows = _load(); c = {}
    for r in rows: c[r["region"]] = c.get(r["region"], 0) + 1
    print(f"SSoT index: {len(rows)} rows  →  {dict(sorted(c.items()))}")

# ── CLI ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    a = sys.argv[1:] or ["build"]
    cmd = a[0]
    if cmd == "build": build()
    elif cmd == "chats": chats(int(a[1]) if len(a) > 1 else 300)
    elif cmd == "temporal": temporal(float(a[1]) if len(a) > 1 else 0.74)
    elif cmd == "stats": stats()
    elif cmd == "query":
        rest = a[1:]; region = prefix = None; k = 5; current = False; terms = []
        i = 0
        while i < len(rest):
            if rest[i] == "--region": region = rest[i+1]; i += 2
            elif rest[i] == "--prefix": prefix = rest[i+1]; i += 2
            elif rest[i] == "-k": k = int(rest[i+1]); i += 2
            elif rest[i] == "--current": current = True; i += 1
            else: terms.append(rest[i]); i += 1
        query(" ".join(terms) or "collision prevention between agents", k, region, prefix, current)
    else: print(__doc__)
