"""ai_cache — the ONE cache-and-label layer every AI model call routes through.

The walk (2026-07-22) found: route_api LABELS but never CACHES; ~20 raw-ollama sites do
NEITHER; only runtime/prompt_pipe/image_dispatch/gen_bridge cache, each with its own key;
and model RESPONSES never become nodes in the CCU unison graph. This module closes both gaps
with one primitive so "every AI call is cached AND labeled" is a single call.

  CACHE  recipe_cid (canonical, via bin/_hash.recipe_cid) → stores/events.sqlite:recipes
         (the transposition table; check→infer→write, hit_count bumped on reuse).
  LABEL  every result → CCU (atlaslib.register_root = note + pin + enqueue) so the inference
         becomes a searchable, vectorized node in the unison graph (stores/ccu.sqlite).

Usage:
    import ai_cache
    r = ai_cache.cached(workflow="chat", inputs=[prompt], params={"model": m, "temperature": t},
                        infer=lambda: call_model(prompt), scope="rlp-lyv-realty",
                        label="chat turn", kind="inference", model=m)
    text, was_hit = r["output"], r["cache_hit"]

    # drop-in for the raw-ollama sites (cache+label for free):
    text = ai_cache.ollama(prompt, model="qwen2.5:3b", scope="rlp-x")["output"]
"""
from __future__ import annotations
import os, sys, json, time, hashlib, sqlite3

ATLAS = "/data/Projects/ATLAS"
if os.path.join(ATLAS, "bin") not in sys.path:
    sys.path.insert(0, os.path.join(ATLAS, "bin"))
if ATLAS not in sys.path:
    sys.path.insert(0, ATLAS)

CACHE_DB = os.path.join(ATLAS, "stores", "events.sqlite")
OLLAMA = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")

def _now():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def _recipe_cid(workflow, inputs, params):
    try:
        import _hash
        return _hash.recipe_cid(workflow, list(inputs or []), params or {})
    except Exception:
        seed = f"{workflow}|{','.join(sorted(inputs or []))}|{json.dumps(params or {}, sort_keys=True)}"
        return hashlib.sha256(seed.encode()).hexdigest()[:32]

def _content_cid(text):
    return hashlib.sha256((text or "").encode("utf-8", "replace")).hexdigest()[:16]

# ─── cache: events.sqlite:recipes ─────────────────────────────────────────
def _cache_get(rc):
    try:
        with sqlite3.connect(CACHE_DB, timeout=5) as c:
            row = c.execute("SELECT output_cid FROM recipes WHERE recipe_cid=? AND intent IS NOT NULL", (rc,)).fetchone()
            if row and row[0] is not None:
                c.execute("UPDATE recipes SET hit_count=COALESCE(hit_count,0)+1, last_hit_at=? WHERE recipe_cid=?", (_now(), rc))
                c.commit()
                return row[0]
    except Exception:
        pass
    return None

def _cache_put(rc, output, workflow, params, intent, model, bin_name, dt_ms):
    try:
        with sqlite3.connect(CACHE_DB, timeout=5) as c:
            c.execute(
                "INSERT OR REPLACE INTO recipes "
                "(recipe_cid, workflow_kind, params_json, output_cid, computed_at, dt_ms, bin, "
                " intent, model, output_kind, tokens_used, hit_count, last_hit_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL)",
                (rc, workflow, json.dumps(params or {})[:4000], output, _now(), int(dt_ms or 0),
                 bin_name, intent or workflow, model, "text", max(1, len(output) // 4)),
            )
            c.commit()
    except Exception:
        pass

# ─── label: CCU unison graph (best-effort · never breaks the call) ─────────
def _label(output_cid, kind, text, scope, label, recipe_cid, cache_hit, model):
    try:
        import atlaslib
        atlaslib.register_root(
            "ai:" + output_cid, kind, (text or "")[:2000],
            scope=scope, label=(label or kind),
            dims={"recipe_cid": recipe_cid, "cache_hit": bool(cache_hit), "model": model or ""},
        )
    except Exception:
        pass

# ─── the one entrypoint ───────────────────────────────────────────────────
def cached(*, workflow, inputs, infer, params=None, scope="rlp-browser",
           label=None, kind="inference", intent=None, model=None,
           bin_name="ai_cache", use_cache=True, do_label=True):
    """check → (infer on miss) → write → label. `infer` is a 0-arg callable returning the model
    output (str); only invoked on a cache MISS. Returns a dict {output, recipe_cid, output_cid,
    cache_hit, dt_ms}."""
    params = params or {}
    rc = _recipe_cid(workflow, inputs, params)
    if use_cache:
        hit = _cache_get(rc)
        if hit is not None:
            if do_label:
                _label(_content_cid(hit), kind, hit, scope, label, rc, True, model)
            return {"output": hit, "recipe_cid": rc, "output_cid": _content_cid(hit),
                    "cache_hit": True, "dt_ms": 0}
    t0 = time.time()
    out = infer()
    dt = int((time.time() - t0) * 1000)
    out = out if isinstance(out, str) else json.dumps(out)
    if use_cache:
        _cache_put(rc, out, workflow, params, intent, model, bin_name, dt)
    ocid = _content_cid(out)
    if do_label:
        _label(ocid, kind, out, scope, label, rc, False, model)
    return {"output": out, "recipe_cid": rc, "output_cid": ocid, "cache_hit": False, "dt_ms": dt}

# ─── drop-in raw-ollama replacement (cache+label for free) ────────────────
def ollama(prompt, *, model="qwen2.5:3b", scope="rlp-browser", label=None,
           kind="inference", options=None, use_cache=True, **kw):
    opts = dict(options or {}); opts.update(kw)
    def _infer():
        import urllib.request
        body = json.dumps({"model": model, "prompt": prompt, "stream": False,
                           **({"options": opts} if opts else {})}).encode()
        req = urllib.request.Request(OLLAMA + "/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(r.read().decode()).get("response", "")
    return cached(workflow="ollama:" + model, inputs=[prompt],
                  params={"model": model, **opts}, infer=_infer, scope=scope,
                  label=label, kind=kind, model=model, bin_name="ai_cache.ollama",
                  use_cache=use_cache)


if __name__ == "__main__":
    # self-test: same prompt twice → 2nd is a cache hit ($0, no model call)
    p = "say the single word: ping"
    a = ollama(p, model="qwen2.5:3b", scope="rlp-test", label="selftest")
    b = ollama(p, model="qwen2.5:3b", scope="rlp-test", label="selftest")
    print(json.dumps({"first_hit": a["cache_hit"], "second_hit": b["cache_hit"],
                      "recipe_cid": a["recipe_cid"], "same_rc": a["recipe_cid"] == b["recipe_cid"],
                      "out": (a["output"] or "")[:40]}, indent=2))
