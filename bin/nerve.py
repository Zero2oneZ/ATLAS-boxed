#!/usr/bin/env python3
"""nerve.py — the self-organizing symbolic spine of the projects folder.

Walks /data/Projects from the [-1,A] root (ATLAS = the cortex / level-0 host) and emits
ONE row per node into directory_nerve.jsonl, keyed by the locked bracket coordinate grammar:

    [{[-1,A]{[0,service]{}}}]              level 0  — host services (lasso scripts, shared)
    [{[-1,A]{[1,<slug>]{}}}]               level 1  — a project / model / tool under the host
    [{[-1,A]{[1,<slug>]{[2,<folder>]{}}}}] level 2  — a governed folder/sub-project inside one

Self-organizing rule (the chain rule applied to the file tree): on every re-run, symbolic
nerve-labels already assigned PERSIST — new projects are appended, nothing is renamed or lost.
Re-run any time you add a project:  python3 nerve.py   (then it's git-shareable + diffable.)
"""
import json, os, re, sys, hashlib, html, socket, datetime

ROOT = "/data/Projects"
HOST = "ATLAS"                                   # the cortex; coordinate root A
NERVE = f"{ROOT}/{HOST}/directory_nerve.jsonl"
ATLAS_HTML = f"{ROOT}/{HOST}/atlas.generated.html"   # SAFE target — never overwrites atlas.html, never deletes

def slug(s): return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_") or "x"

def coord(level, name, parent=None):
    if level == -1: return "[{[-1,A]{}}]"
    if level == 0:  return f"[{{[-1,A]{{[0,{slug(name)}]{{}}}}}}]"
    if level == 1:  return f"[{{[-1,A]{{[1,{slug(name)}]{{}}}}}}]"
    return f"[{{[-1,A]{{[1,{slug(parent)}]{{[2,{slug(name)}]{{}}}}}}}}]"

# ── seed classification from the agentic scan (symbolic nerve-label + kind) ────
SEED = {
  "ATLAS":("the-cortex","host"), "gently":("the-spine","project"),
  "GentlyOS-Rusted-Metal":("the-reactor","project"), "GentlyOS-PRODUCTION":("the-live-mesh","project"),
  "gently-cc":("the-compiler","project"), "gently-scope-explorer":("the-scope","tooling"),
  "ComfyUI":("the-eyes","project"), "MediaLab":("the-forge","project"), "Frontend":("the-canvas","project"),
  "FLUX.1-dev":("flux-primary","model"), "FLUX.1-schnell":("flux-fast","model"),
  "Llama-3.1-8B-Instruct":("llama-instruct","model"), "sdxl-turbo":("sdxl-fast","model"),
  "symphonia":("the-audio-codec","project"), "Data":("the-vault","dataset"), "tom-llm":("the-trainer","project"),
  "lasso-synth":("lasso-synthesis","project"), "BusterBrowser":("the-crawler","project"),
  "Social-Media-Manager":("the-broadcast","project"), "CodieShow":("codie-studio","project"),
  "codie-oracle":("codie-memory","project"), "codie-infer":("codie-inference","project"),
  "codie-v3":("codie-runtime","project"), "MySpace++":("myspace-suite","project"),
  "trade-blob":("trader-agent","project"), "lyv-realty-ai":("realty-ai","project"),
  "Doom-Neural":("doom-agent","project"), "Doom-HuggingSpace":("doom-host","project"),
  "FaceValueX":("face-analyzer","project"), "chromium-lasso":("chromium-fork","project"),
  "cog-musicgen-remixer":("music-remix","project"), "2saneChain":("chain-protocol","project"),
  "GitNexus":("git-nexus","tooling"), "Orc-Argent-Jurisdiction-Manager":("jurisdiction-mgr","tooling"),
  "HIVECATCH":("hive-cache","tooling"), "REEF":("reef-indexer","project"), "ScatterBrainz":("scatter-mesh","project"),
  "PinTap":("pin-network","project"), "bb-research-development":("bb-lab","project"),
  "ClaudePlusPlus":("claude-ext","project"), "Defold-x86_64-linux":("defold-engine","tooling"),
  "CellLink":("cell-network","project"), "jimmy":("jimmy-agent","project"),
  "circlepinpop":("circle-pins","project"), "rigging":("rig-suite","project"),
}
MODEL_HINT = (".safetensors", ".gguf", ".ckpt", ".pth", ".onnx")

def classify(path, name):
    """auto-classify a node not in SEED (kind only; symbolic auto-derived)."""
    try: entries = os.listdir(path)
    except Exception: entries = []
    if any(e.endswith(MODEL_HINT) for e in entries[:200]): return "model"
    if os.path.isdir(os.path.join(path, ".git")): return "project"
    return "tooling"

def load_prior():
    out = {}
    if os.path.exists(NERVE):
        for ln in open(NERVE):
            try: r = json.loads(ln); out[r["name"]] = r
            except Exception: pass
    return out

def build():
    prior = load_prior(); rows = []
    rows.append({"coordinate": coord(-1, HOST), "name": "ATLAS-HOST", "symbolic": "the-cortex",
                 "level": -1, "kind": "host", "path": ROOT, "governed_by": "system"})
    # level-0 host service: the loose lasso/dataset scripts
    if any(f.endswith(".py") and ("lasso" in f or "dataset" in f) for f in os.listdir(ROOT)):
        rows.append({"coordinate": coord(0, "lasso-pipeline"), "name": "lasso-pipeline",
                     "symbolic": "lasso-scripts", "level": 0, "kind": "service",
                     "path": f"{ROOT}/*-to-lasso.py,*-dataset-generator.py", "governed_by": "A"})
    for name in sorted(os.listdir(ROOT)):
        path = os.path.join(ROOT, name)
        if not os.path.isdir(path) or name == HOST or name.startswith("."): continue
        sym, kind = SEED.get(name, (slug(name), classify(path, name)))
        if name in prior and prior[name].get("symbolic"):     # persist prior label (self-organizing)
            sym = prior[name]["symbolic"]
        node = {"coordinate": coord(1, name), "name": name, "symbolic": sym, "level": 1,
                "kind": kind, "path": path, "governed_by": "A",
                "git": os.path.isdir(os.path.join(path, ".git"))}
        rows.append(node)
        # level-2: nested git sub-projects inside this project (one tier deep)
        try:
            for sub in sorted(os.listdir(path)):
                subp = os.path.join(path, sub)
                if os.path.isdir(os.path.join(subp, ".git")) and sub not in (".",):
                    rows.append({"coordinate": coord(2, sub, name), "name": f"{name}/{sub}",
                                 "symbolic": f"{sym}.{slug(sub)}", "level": 2, "kind": "sub-project",
                                 "path": subp, "governed_by": slug(name)})
        except Exception: pass
    # ATLAS host's own row
    rows.append({"coordinate": coord(1, "ATLAS"), "name": "ATLAS", "symbolic": "the-engine",
                 "level": 1, "kind": "host-self", "path": f"{ROOT}/ATLAS", "governed_by": "A"})
    rows.sort(key=lambda r: (r["level"], r["coordinate"]))
    with open(NERVE, "w") as f:
        for r in rows: f.write(json.dumps(r) + "\n")
    by = {}
    for r in rows: by[r["kind"]] = by.get(r["kind"], 0) + 1
    print(f"directory_nerve: {len(rows)} nodes -> {NERVE}")
    print(f"  kinds: {dict(sorted(by.items()))}")
    emit_atlas(rows)

# ── atlas.html emitter — data-driven from the SAME rows; NEVER deletes anything ────────
# (faithful to atlas.py's look, MINUS its rm -rf, PLUS symbolic name + coordinate per card)
_CSS = """*{box-sizing:border-box}body{background:#0b0e14;color:#e6edf3;font:14px/1.4 ui-monospace,monospace;margin:0;padding:18px}
a{color:#58a6ff;text-decoration:none}a:hover{text-decoration:underline}
h1{font-size:22px;margin:0 0 2px}h2{font-size:15px;color:#7d8590;margin:22px 0 8px;border-bottom:1px solid #21262d;padding-bottom:4px}
.sub{color:#7d8590;font-size:12px;margin-bottom:14px}
#q{width:100%;padding:10px;background:#161b22;border:1px solid #30363d;color:#e6edf3;border-radius:8px;font:14px monospace;margin:10px 0}
.svcs{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}.svc{background:#161b22;border:1px solid #21262d;border-radius:6px;padding:6px 10px;font-size:12px}
.svc .dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}
.svc.up .dot{background:#3fb950}.svc.down{opacity:.5}.svc.down .dot{background:#f85149}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px}
.card{background:#161b22;border:1px solid #21262d;border-left:3px solid #30363d;border-radius:8px;padding:10px;display:block}
.card:hover{border-color:#58a6ff}
.card.platform{border-left-color:#3fb950}.card.product{border-left-color:#58a6ff}.card.brain{border-left-color:#bc8cff}
.card.tool{border-left-color:#d29922}.card.media{border-left-color:#db61a2}.card.archive{border-left-color:#484f58}.card.runtime{border-left-color:#f85149}
.nm{font-weight:bold;font-size:15px}.hs{color:#6e7681;font-size:11px}.sym{color:#bc8cff;font-size:11px}.co{color:#3a4150;font-size:10px}
.ds{color:#8b949e;font-size:12px;margin:4px 0}.drill{display:inline-block;margin-top:4px;font-size:12px;color:#d29922}
.b{display:inline-block;background:#21262d;color:#7d8590;font-size:10px;padding:1px 6px;border-radius:10px;margin-right:4px}"""

# curated taxonomy (mirrors atlas.py KNOWN/ACTIVE so we preserve Tom's grouping)
_KNOWN = {"gently":("PLATFORM","THE platform — 175+ Rust crates, all domains"),
  "gently-cc":("PLATFORM","gently-cc install path"),
  "lasso-synth":("TOOL","function-corpus indexer → crate_registry.db (47.8k fns)"),
  "gently-scope-explorer":("TOOL","canonical scope oracle (:7392)"),
  "GitNexus":("TOOL","external code-intelligence (read-only, not ours)"),
  "zero2onez":("BRAIN","orchestration brain — 8 agents, lasso corpus, MCP host"),
  "MySpace++":("BRAIN","sister session — Python studio, Tesseract 8-DAG inventory"),
  "TrollzDotFun":("PRODUCT","product — 29 Move contracts, 162 tables, on gently"),
  "lyv-realty-ai":("PRODUCT","product — Homeowner OS (Trident arch), on gently"),
  "trade-blob":("PRODUCT","standalone Python futures scalper (TopstepX)"),
  "HIVECATCH":("PRODUCT","AI brain-surgeon project"),
  "MediaLab":("MEDIA","media hub — FLUX / HunyuanVideo / Kokoro / ComfyUI"),
  "GentlyOS-Rusted-Metal":("ARCHIVE","substrate archive — 44 crates (READ-ONLY)"),
  "GentlyOS-Archive-v1.2":("ARCHIVE","archived GentlyOS snapshot"),
  "GentlyOS-PRODUCTION":("ARCHIVE","production GentlyOS snapshot"),
  "gently.broken":("ARCHIVE","broken gently copy — probably safe to delete")}
_ACTIVE = {"gently","zero2onez","MySpace++","TrollzDotFun","lyv-realty-ai","trade-blob",
  "MediaLab","lasso-synth","HIVECATCH"}
_SERVICES = [(7392,"gently-scope-explorer — scope oracle"),(7681,"claude-terminal — PTY server"),
  (7778,"companion-server / droplet relay"),(7779,"ClaudeCompanion — Electron bridge"),
  (7780,"embed-server"),(8090,"zero2onez — cross-post"),(8091,"zero2onez — MCP host"),
  (11434,"ollama — local inference")]
_CATS = ["RUNTIME","PLATFORM","BRAIN","PRODUCT","TOOL","MEDIA","ARCHIVE","OTHER"]

def _short_hash(p): return hashlib.sha256(os.path.realpath(p).encode()).hexdigest()[:12]
def _desc(path):
    for fn in ("CLAUDE.md", "README.md", "readme.md"):
        p = os.path.join(path, fn)
        if os.path.isfile(p):
            try:
                for line in open(p, encoding="utf-8", errors="ignore"):
                    t = line.strip().lstrip("#").strip()
                    if t and not t.startswith("<!--"): return t[:90]
            except Exception: pass
    return ""
def _classify(name):
    low = name.lower()
    if any(k in low for k in ("flux","llama","doom","comfy","kokoro","hunyuan","musicgen","-dev","-schnell","8b","qwen","sdxl","model")): return "MEDIA"
    if low.startswith(("gently","telos","codie","bb","face")): return "PLATFORM"
    return "OTHER"
def _port_up(p):
    s = socket.socket(); s.settimeout(0.3)
    try: return s.connect_ex(("127.0.0.1", p)) == 0
    except Exception: return False
    finally: s.close()

def emit_atlas(rows, out=ATLAS_HTML):
    ents = []
    for r in rows:
        if r["level"] != 1 or r["kind"] == "host-self": continue   # the project grid = level-1 only
        name, path = r["name"], r["path"]
        kv = _KNOWN.get(name)
        cat = kv[0] if kv else _classify(name)
        desc = (kv[1] if kv else "") or (_desc(path) if os.path.isdir(path) else "")
        ents.append({"name": name, "path": path, "cat": cat, "desc": desc,
                     "hash": _short_hash(path), "symbolic": r.get("symbolic", ""), "coordinate": r.get("coordinate", ""),
                     "git": os.path.isdir(os.path.join(path, ".git")),
                     "claude": os.path.isfile(os.path.join(path, "CLAUDE.md")),
                     "drill": os.path.isfile(f"{ROOT}/{HOST}/fn/{name}.html"),
                     "active": name in _ACTIVE})

    def card(e):
        badges = "".join(f"<span class=b>{x}</span>" for x in (["git"] if e["git"] else []) + (["CLAUDE.md"] if e["claude"] else []))
        drill = f"<a class=drill href='fn/{html.escape(e['name'])}.html'>▸ functions</a>" if e["drill"] else ""
        dn = html.escape((e["name"] + " " + e["desc"] + " " + e["symbolic"] + " " + e["coordinate"]).lower())
        return (f"<div class='card {e['cat'].lower()}' data-n='{dn}' title='{html.escape(e['coordinate'])}'>"
                f"<a href='file://{html.escape(e['path'])}'><div class=nm>{html.escape(e['name'])}</div></a>"
                f"<div class=hs>{e['hash']} · <span class=sym>{html.escape(e['symbolic'])}</span></div>"
                f"<div class=co>{html.escape(e['coordinate'])}</div>"
                f"<div class=ds>{html.escape(e['desc'])}</div>{drill}<div>{badges}</div></div>")

    svc = [(p, l, _port_up(p)) for p, l in _SERVICES]
    svc_html = "".join(f"<div class='svc {'up' if u else 'down'}'><span class=dot></span>:{p} {html.escape(l)}"
                       + (f" <a href='http://127.0.0.1:{p}'>open</a>" if u else "") + "</div>" for p, l, u in svc)
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    sections = ""
    act = [e for e in ents if e["active"]]
    if act: sections += "<h2>⭐ Active — what you actually work in</h2><div class=grid>" + "".join(card(e) for e in act) + "</div>"
    for c in _CATS:
        grp = [e for e in ents if e["cat"] == c and not e["active"]]
        if grp: sections += f"<h2>{c}</h2><div class=grid>" + "".join(card(e) for e in grp) + "</div>"
    body = (f"<h1>ATLAS</h1><div class=sub>{len(ents)} projects · regenerated from <b>directory_nerve.jsonl</b> · {now}<br>"
            f"each card shows <span class=sym>symbolic nerve-name</span> + <span class=co>bracket coordinate</span> · "
            f"⭐ = active · ▸ = drill into functions · search matches names, coords + symbolic labels</div>"
            f"<div class=svcs>{svc_html}</div>"
            f"<input id=q placeholder='filter projects, coordinates, symbolic names…' oninput='f(this.value)'>{sections}")
    doc = (f"<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
           f"<title>ATLAS</title><style>{_CSS}</style></head><body>{body}"
           f"<script>function f(v){{v=v.toLowerCase();document.querySelectorAll('[data-n]').forEach(c=>"
           f"{{c.style.display=c.dataset.n.includes(v)?'':'none'}})}}</script></body></html>")
    open(out, "w").write(doc)
    up = sum(1 for _, _, u in svc if u)
    print(f"atlas page: {len(ents)} cards, {up}/{len(svc)} services up -> {out}  (SAFE — atlas.html untouched)")

if __name__ == "__main__":
    build()
