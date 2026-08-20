"""_horus_lib — shared helpers for the HORUS / HEPHAESTUS / GAEA / PROMETHEUS bins.

Common: paths, cid hashing, manifest write, atlas_log emit, comfy env, slugify,
ollama-via-HTTP classifier.

Not invoked directly — `from _horus_lib import *` at the top of each bin.
"""
from __future__ import annotations
import hashlib, json, os, re, subprocess, sys, time, urllib.request
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
BIN = ATLAS / "bin"
POOL = ATLAS / "media_pool"
PASSES = ATLAS / "passes"
ORCX = Path("/data/Projects/claudius-maximus/.orcx/agents")

CAPTURES = ATLAS / "captures"
WALKTHROUGHS = ATLAS / "walkthroughs"
MINTS = ATLAS / "mints"
SENSOR_STREAMS = ATLAS / "sensor_streams"
GAME_BRIEFS = ATLAS / "game_briefs"
BUILDS = ATLAS / "builds"
LISTINGS = ATLAS / "listings"


def now_iso(): return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def slug(s, n=60):
    s = re.sub(r"[^\w\s-]", "", (s or "")).strip().lower()
    return (re.sub(r"[\s_-]+", "_", s)[:n] or "untitled")


def cid_from(s, n=16):
    """Content-address by hashing. Default 16 hex chars (matches sha256[:16] convention)."""
    return hashlib.sha256(str(s).encode()).hexdigest()[:n]


def comfy_env():
    """Inherit atlas-comfy LD_LIBRARY_PATH so torch + whisper + ffmpeg load on NixOS."""
    env = os.environ.copy()
    try:
        r = subprocess.run(["systemctl","--user","show","atlas-comfy","-p","Environment"],
                           capture_output=True, text=True, timeout=5)
        for tok in r.stdout.split("Environment=",1)[-1].split():
            if "=" in tok:
                k, v = tok.split("=", 1)
                env[k.strip('"')] = v.strip('"')
    except Exception: pass
    env.setdefault("CUDA_VISIBLE_DEVICES", "1")
    return env


def emit_log(jsonl_name, event, **fields):
    """Append a structured event row to logs/<jsonl_name>.jsonl."""
    p = ATLAS / "logs" / jsonl_name
    p.parent.mkdir(parents=True, exist_ok=True)
    row = {"ts": now_iso(), "event": event, **fields}
    open(p, "a").write(json.dumps(row, default=str) + "\n")


def atlas_log_emit(bin_name, kind, *, path=None, cid_=None, inputs=None, meta=None):
    """Cross-call to bin/atlas_log emit for the central events index."""
    cmd = [str(BIN / "atlas_log"), "emit", "--bin", bin_name, "--kind", kind]
    if path: cmd += ["--path", str(path)]
    if cid_: cmd += ["--cid", cid_]
    try: subprocess.run(cmd, capture_output=True, timeout=10)
    except Exception: pass


def write_manifest(dst_path, record):
    """Write a JSON manifest atomically (write to tmp, rename)."""
    dst_path = Path(dst_path)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst_path.with_suffix(dst_path.suffix + ".tmp")
    tmp.write_text(json.dumps(record, indent=2, default=str))
    tmp.replace(dst_path)
    return dst_path


def ollama_json(prompt, model="qwen2.5:3b", host="http://127.0.0.1:11434", timeout=60):
    """Call ollama HTTP API with structured JSON output. Returns parsed dict."""
    body = json.dumps({
        "model": model, "prompt": prompt, "stream": False, "format": "json",
        "options": {"num_predict": 256, "temperature": 0.2},
    }).encode()
    req = urllib.request.Request(f"{host}/api/generate", data=body,
                                  headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read())
    raw = (payload.get("response") or "").strip()
    try: return json.loads(raw)
    except Exception:
        m = re.search(r"\{.*\}", raw, re.S)
        return json.loads(m.group(0)) if m else {}


def load_pass(name):
    """Load passes/<name>_v0.json (auto-suffix)."""
    p = PASSES / (name if name.endswith(".json") else f"{name}_v0.json")
    if not p.is_file(): return None
    return json.loads(p.read_text())


def require_chain(chain_id):
    """Look up a chain entry in nft_ownership_layer_v0.json. Returns the dict or exits."""
    nl = load_pass("nft_ownership_layer")
    if not nl: sys.exit("✗ passes/nft_ownership_layer_v0.json missing — run HORUS scaffold")
    for c in nl.get("chains", []):
        if c["id"] == chain_id: return c
    sys.exit(f"✗ unknown chain: {chain_id} · known: {[c['id'] for c in nl.get('chains',[])]}")
