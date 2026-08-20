"""cascade_drive.cascade — planner → router → actor pipeline.

Every tier routes through ai_cache (events.sqlite:recipes).
Every state transition is logged to drive.state + drive.chain.
"""
from __future__ import annotations
import json
import os
import sys
import time
from typing import Any

# ── import ai_cache from bin/ ─────────────────────────────────────────────
_ATLAS_BIN = "/data/Projects/ATLAS/bin"
if _ATLAS_BIN not in sys.path:
    sys.path.insert(0, _ATLAS_BIN)
import ai_cache  # noqa: E402

from . import drive, ollama_client, index, tree_ingest, claude_spawner

# ── P1 system imports (lazy, best-effort) ─────────────────────────────────
_ATLAS_LOGIC = "/data/Projects/ATLAS/BACKEND/logic"
if _ATLAS_LOGIC not in sys.path:
    sys.path.insert(0, _ATLAS_LOGIC)
try:
    from risk_manager import manager as _risk_mgr
except Exception:
    _risk_mgr = None
try:
    from gpu_pool import pool_store as _gpu_pool
except Exception:
    _gpu_pool = None

# ── tier models (override via env) ────────────────────────────────────────
PLANNER_MODEL = os.environ.get("CASCADE_PLANNER", "qwen3.5:27b")
ROUTER_MODEL = os.environ.get("CASCADE_ROUTER", "llama3:latest")
ACTOR_MODEL_DEFAULT = os.environ.get("CASCADE_ACTOR", "qwen3.5:0.8b")

# ── planner prompt ────────────────────────────────────────────────────────
PLANNER_SYSTEM = """You are ATLAS_PLANNER, a deterministic task-decomposition engine.

Decompose the user request into a JSON array of executable steps.
Rules:
- Output ONLY a JSON object. No markdown fences. No prose.
- Shape: {"steps": [{"id": int, "action": str, "prompt": str, "expected_format": str, "cache_policy": str}]}
- action must be one of: generate, classify, extract, transform, validate
- expected_format must be one of: json, text, markdown, bb. DEFAULT is bb unless the step needs structured data (json).
- cache_policy must be one of: hot (cache forever), cold (cache short), skip (no cache)
- prompt must be self-contained — an actor with zero context can execute it.
- Keep steps atomic: one output artifact per step.
"""

# ── router prompt ─────────────────────────────────────────────────────────
ROUTER_SYSTEM = """You are ATLAS_ROUTER, a plan validator and model assigner.

Input: a JSON plan object.
Output: ONLY a JSON object: {"valid": bool, "steps": [{"id": int, "actor_model": str, "note": str}]}

actor_model choices:
- qwen3.5:0.8b — default for simple generation/classification/extraction
- qwen2.5:3b — use ONLY if step requires multi-step reasoning or code logic
- llama3:latest — use ONLY if step requires creative/narrative generation

Rules:
- If the plan is incoherent or has circular dependencies, set valid=false and explain in note.
- Otherwise valid=true and assign the cheapest capable model per step.
- Output ONLY JSON. No markdown fences. No prose.
"""

# ── actor prompt ─────────────────────────────────────────────────────────
ACTOR_SYSTEM = """You are ATLAS_ACTOR. Execute the instruction EXACTLY.
- DEFAULT format is .bb: emit #[bb_node] / #[bb_elem] tokens unless another format is requested.
- If JSON is requested, output valid JSON only.
- If markdown is requested, output Markdown only.
- No extra prose, no apologies, no "Here is the result:".
- .bb rules:
  - #[bb_node] name      → opens a node
  - #[bb_elem] key value → attaches a typed element
  - #>                    → closes the current node
"""


def _dcc_claim(scope: str, kind: str, payload: dict) -> None:
    """Best-effort DCC claim. Never blocks cascade on failure."""
    try:
        import subprocess
        body = json.dumps(payload)
        subprocess.run(
            ["bin/dcc", "claim", kind, scope, body],
            cwd="/data/Projects/ATLAS",
            capture_output=True,
            timeout=10,
        )
    except Exception:
        pass


def _now_ms() -> int:
    return int(time.time() * 1000)


def _chain_emit(task_id: str, status: str, tokens: list[str]) -> None:
    """Emit .bb chain tokens through ai_cache before appending to disk.
    Identical structural signatures (task_id+status+token-shapes) are cached
    so repeated patterns hit the transposition table."""
    def _infer():
        drive.chain_append(tokens)
        return "\n".join(tokens)
    ai_cache.cached(
        workflow="cascade:chain",
        inputs=[task_id, status, json.dumps(tokens, sort_keys=True)],
        infer=_infer,
        params={"status": status},
        scope="rlp-cascade",
        label=f"chain:{task_id}:{status}",
        kind="bb",
        intent=f"chain:{task_id}:{status}",
        model="cascade",
    )


# ── planner tier ──────────────────────────────────────────────────────────
def run_planner(task_id: str, prompt: str, scope: str) -> dict:
    drive.state_transition(task_id, "planning", f"model={PLANNER_MODEL}")
    _dcc_claim(scope, "intent", {"task_id": task_id, "tier": "planner", "model": PLANNER_MODEL})

    plan_prompt = f"USER REQUEST (scope={scope}):\n{prompt}\n\nProduce the plan JSON now."

    def _infer():
        for attempt, num_predict in enumerate((8192, 16384), start=1):
            r = ollama_client.generate(
                plan_prompt, PLANNER_MODEL,
                system=PLANNER_SYSTEM,
                temperature=0.2, num_predict=num_predict,
                num_ctx=16384,
            )
            if r.get("error"):
                if attempt == 2:
                    raise RuntimeError(f"ollama planner error: {r['error']}")
                continue
            out = r.get("response", "")
            if out.strip():
                return out
        raise RuntimeError("ollama planner returned empty after retry")

    cached = ai_cache.cached(
        workflow="cascade:plan",
        inputs=[prompt, scope],
        infer=_infer,
        params={"model": PLANNER_MODEL, "temperature": 0.2},
        scope=scope,
        label="cascade plan",
        kind="inference",
        intent=f"plan:{task_id}",
        model=PLANNER_MODEL,
    )

    raw = cached["output"]
    try:
        plan = json.loads(raw)
        if "steps" not in plan:
            raise ValueError("missing 'steps' key")
    except Exception as e:
        drive.state_transition(task_id, "error", f"planner json parse: {e}")
        index.upsert_task(task_id, scope, prompt, "error")
        _chain_emit(task_id, "error", [
            f"#[bb_node] task {task_id}",
            f"  #[bb_elem] planner error {PLANNER_MODEL}",
            f"  #[bb_elem] raw {raw[:200]}",
            "#>",
            f"<%9> planner parse fail: {e}",
        ])
        return {"ok": False, "error": str(e), "raw": raw}

    plan_cid = drive.plan_write(task_id, plan)
    drive.state_transition(task_id, "planned", f"plan_cid={plan_cid} steps={len(plan['steps'])}")
    index.upsert_task(task_id, scope, prompt, "planned", plan_cid, PLANNER_MODEL)
    _chain_emit(task_id, "planned", [
        f"#[bb_node] task {task_id}",
        f"  #[bb_elem] plan {plan_cid}",
        f"  #[bb_elem] planner {PLANNER_MODEL}",
        f"  #[bb_elem] steps {len(plan['steps'])}",
        "#>",
    ])
    return {"ok": True, "plan": plan, "plan_cid": plan_cid, "cache_hit": cached["cache_hit"], "dt_ms": cached["dt_ms"]}


# ── router tier ─────────────────────────────────────────────────────────────
def run_router(task_id: str, plan: dict, scope: str) -> dict:
    drive.state_transition(task_id, "routing", f"model={ROUTER_MODEL}")

    router_prompt = f"PLAN:\n{json.dumps(plan, indent=2)}\n\nValidate and assign actor models. Output JSON only."

    def _infer():
        r = ollama_client.generate(
            router_prompt, ROUTER_MODEL,
            system=ROUTER_SYSTEM,
            temperature=0.1, num_predict=4096,
            num_ctx=8192,
        )
        if r.get("error"):
            raise RuntimeError(f"ollama router error: {r['error']}")
        return r.get("response", "")

    cached = ai_cache.cached(
        workflow="cascade:route",
        inputs=[plan.get("plan_cid", task_id)],
        infer=_infer,
        params={"model": ROUTER_MODEL, "temperature": 0.1},
        scope=scope,
        label="cascade route",
        kind="inference",
        intent=f"route:{task_id}",
        model=ROUTER_MODEL,
    )

    raw = cached["output"]
    try:
        routed = json.loads(raw)
        if not routed.get("valid"):
            raise ValueError(f"router rejected plan: {routed.get('steps', [{}])[0].get('note', 'no note')}")
    except Exception as e:
        drive.state_transition(task_id, "error", f"router: {e}")
        index.upsert_task(task_id, "", "", "error")
        _chain_emit(task_id, "error", [
            f"#[bb_node] task {task_id}",
            f"  #[bb_elem] router error {ROUTER_MODEL}",
            f"  #[bb_elem] note {str(e)[:200]}",
            "#>",
            f"<%9> router reject: {e}",
        ])
        return {"ok": False, "error": str(e), "raw": raw}

    # Merge router assignments back into plan
    steps = plan.get("steps", [])
    for rstep in routed.get("steps", []):
        for s in steps:
            if s["id"] == rstep["id"]:
                s["actor_model"] = rstep.get("actor_model", ACTOR_MODEL_DEFAULT)
                s["router_note"] = rstep.get("note", "")
                break
    # Fallback for any step router missed
    for s in steps:
        if "actor_model" not in s:
            s["actor_model"] = ACTOR_MODEL_DEFAULT

    new_plan = {**plan, "steps": steps}
    plan_cid = drive.plan_write(task_id, new_plan)  # overwrite with actor_model
    drive.state_transition(task_id, "routed", f"plan_cid={plan_cid}")
    index.upsert_task(task_id, "", "", "routed", plan_cid, router_model=ROUTER_MODEL)
    _chain_emit(task_id, "routed", [
        f"#[bb_node] task {task_id}",
        f"  #[bb_elem] routed {plan_cid}",
        f"  #[bb_elem] router {ROUTER_MODEL}",
        "#>",
    ])
    return {"ok": True, "plan": {"steps": steps}, "plan_cid": plan_cid,
            "cache_hit": cached["cache_hit"], "dt_ms": cached["dt_ms"]}


# ── actor tier ──────────────────────────────────────────────────────────────
def run_actor(task_id: str, plan: dict, scope: str) -> dict:
    steps = plan.get("steps", [])
    drive.state_transition(task_id, "acting", f"steps={len(steps)}")
    _dcc_claim(scope, "intent", {"task_id": task_id, "tier": "actor", "steps": len(steps)})

    results: list[dict] = []
    total_dt_ms = 0
    cache_hits = 0
    cache_misses = 0
    for idx, step in enumerate(steps):
        actor_model = step.get("actor_model", ACTOR_MODEL_DEFAULT)
        step_prompt = step["prompt"]
        expected = step.get("expected_format", "bb")
        cache_policy = step.get("cache_policy", "hot")

        step_label = f"task:{task_id}:step:{idx}"

        # ── P1: GPU VRAM scheduling ────────────────────────────────────────
        if _gpu_pool:
            try:
                vram_need = _gpu_pool.estimate_vram(actor_model, "inference")
                best = _gpu_pool._best_node_for(vram_need)
                if best:
                    drive.act_write(task_id, idx, {"gpu_scheduled": True, "node_id": best["node_id"], "vram_mb": vram_need})
                else:
                    # No GPU available — soft-fail and continue (cascade is CPU-capable)
                    drive.act_write(task_id, idx, {"gpu_scheduled": False, "vram_mb": vram_need, "note": "no GPU slot"})
            except Exception:
                pass

        # ── CLAUDE frontier actor ──────────────────────────────────────────
        if actor_model.startswith("claude-"):
            _dcc_claim(scope, "intent", {"task_id": task_id, "tier": "claude", "model": actor_model})
            spawn_start = time.time()
            sp = claude_spawner.spawn(
                task_id=f"{task_id}_{idx}",
                prompt=step_prompt,
                cwd=str(ATLAS),
                model=actor_model,
            )
            if not sp.get("ok"):
                output = f"<%9> claude spawn error: {sp.get('error')}"
                drive.act_write(task_id, idx, {"output": output, "model": actor_model, "error": True})
                results.append({"step_id": step["id"], "output": output, "model": actor_model, "error": True})
                index.upsert_step(f"{task_id}:{idx}", task_id, idx, step.get("action", "generate"),
                                  actor_model, None, False, 0)
                _chain_emit(task_id, "acting", [
                    f"#[bb_node] task {task_id}",
                    f"  #[bb_elem] step {step['id']}",
                    f"    #[bb_elem] actor {actor_model}",
                    f"    #[bb_elem] spawn_error {sp.get('error')}",
                    "#>",
                ])
                continue

            # Block until claude finishes or timeout
            final = claude_spawner.wait_for_session(sp["task_id"], timeout=claude_spawner.DEFAULT_TIMEOUT)
            dt_ms = int((time.time() - spawn_start) * 1000)
            output = final.get("stdout", "")
            if not output.strip():
                output = final.get("stderr", "") or "<empty stdout>"

            total_dt_ms += dt_ms
            cache_misses += 1  # claude is never cached via ai_cache (frontier live execution)

            drive.act_write(task_id, idx, {
                "output": output,
                "model": actor_model,
                "dt_ms": dt_ms,
                "cache_hit": False,
                "step_id": step["id"],
            })
            results.append({
                "step_id": step["id"],
                "output": output,
                "model": actor_model,
                "cache_hit": False,
            })
            index.upsert_step(f"{task_id}:{idx}", task_id, idx, step.get("action", "generate"),
                              actor_model, None, False, dt_ms)
            _chain_emit(task_id, "acting", [
                f"#[bb_node] task {task_id}",
                f"  #[bb_elem] step {step['id']}",
                f"    #[bb_elem] actor {actor_model}",
                f"    #[bb_elem] status {final.get('status', 'unknown')}",
                "#>",
            ])
            continue

        # ── OLLAMA local actor ─────────────────────────────────────────────
        def _infer():
            full_prompt = (
                f"{ACTOR_SYSTEM}\nExpected output format: {expected}\n\n"
                f"INSTRUCTION:\n{step_prompt}\n\nOUTPUT:"
            )
            models_to_try = [actor_model]
            if actor_model != "llama3:latest":
                models_to_try.append("llama3:latest")
            for model in models_to_try:
                for attempt, num_predict in enumerate((4096, 8192), start=1):
                    r = ollama_client.generate(
                        full_prompt, model,
                        temperature=0.3, num_predict=num_predict,
                        num_ctx=8192,
                    )
                    if r.get("error"):
                        if attempt == 2 and model == models_to_try[-1]:
                            raise RuntimeError(f"ollama actor error: {r['error']}")
                        continue
                    out = r.get("response", "")
                    if out.strip():
                        return out
            raise RuntimeError("ollama actor returned empty after retry")

        use_cache = cache_policy != "skip"
        cached = ai_cache.cached(
            workflow="cascade:act",
            inputs=[step_prompt, expected],
            infer=_infer,
            params={"model": actor_model, "temperature": 0.3, "task_id": task_id, "step": idx},
            scope=scope,
            label=step_label,
            kind="inference",
            intent=f"act:{task_id}:{idx}",
            model=actor_model,
            use_cache=use_cache,
        )

        output = cached["output"]
        total_dt_ms += cached.get("dt_ms", 0) or 0
        if cached["cache_hit"]:
            cache_hits += 1
        else:
            cache_misses += 1

        drive.act_write(task_id, idx, {
            "output": output,
            "output_cid": cached["output_cid"],
            "model": actor_model,
            "dt_ms": cached["dt_ms"],
            "cache_hit": cached["cache_hit"],
            "step_id": step["id"],
        })
        results.append({
            "step_id": step["id"],
            "output": output,
            "output_cid": cached["output_cid"],
            "cache_hit": cached["cache_hit"],
            "model": actor_model,
        })
        index.upsert_step(f"{task_id}:{idx}", task_id, idx, step.get("action", "generate"),
                          actor_model, cached["output_cid"], cached["cache_hit"], cached.get("dt_ms", 0) or 0)
        _chain_emit(task_id, "acting", [
            f"#[bb_node] task {task_id}",
            f"  #[bb_elem] step {step['id']}",
            f"    #[bb_elem] actor {actor_model}",
            f"    #[bb_elem] output {cached['output_cid']}",
            f"    #[bb_elem] cache {'hit' if cached['cache_hit'] else 'miss'}",
            "#>",
        ])

    drive.state_transition(task_id, "done", f"results={len(results)}")
    index.finish_task(task_id, len(steps), len(results), cache_hits, cache_misses, total_dt_ms)
    _chain_emit(task_id, "done", [
        f"#[bb_node] task {task_id}",
        f"  #[bb_elem] done results={len(results)}",
        "#>",
    ])
    return {"ok": True, "results": results, "task_id": task_id}


# ── full pipeline ─────────────────────────────────────────────────────────
def run_task(prompt: str, scope: str = "rlp-cascade", *,
             include_tree: bool = True, focus_paths: list[str] | None = None,
             task_id: str | None = None) -> dict:
    if task_id is None:
        task_id = drive.inbox_append(prompt, scope)

    # ── P1: risk gate — block before entering pipeline ────────────────────
    if _risk_mgr:
        try:
            budget = _risk_mgr.check_budget(scope="global", target="_", verb="cascade.run_task", payload=json.dumps({"scope": scope, "prompt": prompt[:200]}))
            if not budget.get("ok"):
                drive.state_transition(task_id, "blocked", f"risk_gate: {budget.get('reason', 'budget exceeded')}")
                index.upsert_task(task_id, scope, prompt, "blocked")
                return {"ok": False, "error": budget.get("reason", "budget exceeded"), "gate": "risk", "task_id": task_id}
        except Exception:
            pass

    drive.state_transition(task_id, "pending")
    index.upsert_task(task_id, scope, prompt, "pending")

    # Inject file tree into planner context so it knows what exists
    enriched_prompt = prompt
    if include_tree:
        try:
            tree = tree_ingest.ingest_for_prompt(scope=scope, max_depth=4, focus_paths=focus_paths or [])
            enriched_prompt = f"# ATLAS FILE TREE (depth=4)\n{tree}\n\n# USER REQUEST\n{prompt}"
        except Exception:
            # Tree ingestion is best-effort; never block the cascade
            pass

    # planner
    p = run_planner(task_id, enriched_prompt, scope)
    if not p["ok"]:
        index.upsert_task(task_id, scope, prompt, "error")
        return {**p, "task_id": task_id}

    # router
    r = run_router(task_id, p["plan"], scope)
    if not r["ok"]:
        index.upsert_task(task_id, scope, prompt, "error")
        return {**r, "task_id": task_id}

    # actor
    a = run_actor(task_id, r["plan"], scope)
    return {**a, "plan_cid": r["plan_cid"]}
