"""composition_runtime.py — Transformer Sites two-tier composition engine.

Owner: Tom Lee (Zero2oneZ) — IP Confidential
Spec: /data/Projects/ATLAS/docs/architecture/transformer-sites.md
Task: phase=transformer-sites-fullbuild-2026-06-18, step_idx=1, agent=wave-A-1

Two tiers:
  baseline()  — precomputed at Case publish; <10ms JSON load; serves first
  overlay()   — async CODIE/LLM rewrite over baseline; fires only on signal

serve() returns (html, asyncio.Task | None). Caller awaits the task if it
wants to swap in the overlay; otherwise the baseline HTML is the answer.

Hard constraints (per spec):
  - Baseline always serves <100ms (no LLM in the request path).
  - Lock regions (mode=verbatim | mode=lock) are never modified by overlay.
  - Mode=lock is kept OUT of the LLM prompt entirely.
  - Mobile-first HTML (viewport meta + CSS Grid, stdlib templating only).
  - No edits to server.py, vector_db.py, app.jsx, style.css.

Stub discipline: STUB ledger rows are appended to forge/stubs.jsonl per
forge/STUB_DISCIPLINE.md. CODIE proxy is not yet wired (gold-hunt
finding) so _codie_proxy_call is stubbed and overlay falls back to
direct Anthropic via keychain.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import html as _html
import json
import os
import string
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request

ATLAS_ROOT = "/data/Projects/ATLAS"
SLUGS_DIR = os.path.join(ATLAS_ROOT, "slugs")
STUBS_LEDGER = os.path.join(ATLAS_ROOT, "forge", "stubs.jsonl")

# Ensure module path so we can import sibling files (vector_db, secrets_store, case_grammar).
if ATLAS_ROOT not in sys.path:
    sys.path.insert(0, ATLAS_ROOT)


# ────────────────────────────────────────────────────────────────────────
# Errors
# ────────────────────────────────────────────────────────────────────────
class CompositionError(Exception):
    """Raised when baseline cannot be located/loaded or composition is malformed."""


# ────────────────────────────────────────────────────────────────────────
# Stub ledger helper (per forge/STUB_DISCIPLINE.md)
# ────────────────────────────────────────────────────────────────────────
_LEDGER_LOCK = threading.Lock()
_STUB_ROWS_EMITTED: set = set()


def _stub_log(symbol: str, reason: str, todo: str, severity: str = "medium") -> None:
    """Append a JSON line to forge/stubs.jsonl. De-dupes per process."""
    key = (symbol, severity)
    if key in _STUB_ROWS_EMITTED:
        return
    _STUB_ROWS_EMITTED.add(key)
    row = {
        "ts": _dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "agent": "wave-A-1",
        "task_id": "19d",
        "file": "composition_runtime.py",
        "symbol": symbol,
        "reason": reason,
        "todo": todo,
        "severity": severity,
    }
    try:
        with _LEDGER_LOCK:
            with open(STUBS_LEDGER, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row) + "\n")
    except Exception:
        # Stub ledger must never break the runtime. Swallow.
        pass


# ────────────────────────────────────────────────────────────────────────
# Baseline I/O
# ────────────────────────────────────────────────────────────────────────
def _baseline_path(tenant: str, case_id: str) -> str:
    safe_tenant = "".join(c for c in tenant if c.isalnum() or c in "-_.") or "unknown"
    safe_case = "".join(c for c in case_id if c.isalnum() or c in "-_.") or "unknown"
    return os.path.join(SLUGS_DIR, f"{safe_tenant}.{safe_case}.baseline.json")


def baseline(tenant: str, case_id: str) -> dict:
    """Return the precomputed baseline composition blob. <10ms target.

    Just a JSON load — no LLM, no DB. If the baseline file doesn't exist
    (Case never published, or wrong tenant), raises CompositionError.
    """
    path = _baseline_path(tenant, case_id)
    if not os.path.exists(path):
        raise CompositionError(
            f"baseline not found for tenant={tenant} case_id={case_id} "
            f"(expected at {path}); call precompute_baseline() at publish time"
        )
    try:
        with open(path, "r", encoding="utf-8") as fh:
            blob = json.load(fh)
    except (json.JSONDecodeError, OSError) as e:
        raise CompositionError(f"baseline at {path} is corrupt: {e}") from e
    if not isinstance(blob, dict):
        raise CompositionError(f"baseline at {path} must be a JSON object")
    return blob


def precompute_baseline(tenant: str, case_id: str, case_spec: dict) -> dict:
    """Compute and persist the baseline composition blob from a Case spec.

    Called at Case publish time. The blob captures every region's resolved
    starting content, theme, intake, and lock metadata. Reading it back via
    baseline() must remain trivially fast.

    Returns the blob (also persisted to slugs/<tenant>.<case_id>.baseline.json).
    """
    if not isinstance(case_spec, dict):
        raise CompositionError("case_spec must be a dict")
    if case_spec.get("tenant") and case_spec["tenant"] != tenant:
        raise CompositionError(
            f"tenant mismatch: case_spec.tenant={case_spec.get('tenant')} arg={tenant}"
        )

    regions_in = case_spec.get("regions") or []
    regions_out = []
    for r in regions_in:
        if not isinstance(r, dict) or "name" not in r:
            continue
        mode = r.get("mode", "transform")
        if mode not in ("transform", "verbatim", "lock"):
            mode = "transform"
        content = r.get("baseline") or r.get("content") or ""
        regions_out.append({
            "name": r["name"],
            "mode": mode,
            "content": content,
        })

    blob = {
        "schema": "baseline_v0",
        "tenant": tenant,
        "case_id": case_id,
        "case_kind": case_spec.get("kind", "generic"),
        "label": case_spec.get("label", case_id),
        "tagline": case_spec.get("tagline", ""),
        "theme": case_spec.get("theme", {}) or {},
        "intake": case_spec.get("intake", []) or [],
        "regions": regions_out,
        "routing": case_spec.get("routing", {}) or {},
        "operator_lenses": case_spec.get("operator_lenses", []) or [],
        "billing_event": case_spec.get("billing_event", ""),
        "precomputed_at": _dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    os.makedirs(SLUGS_DIR, exist_ok=True)
    path = _baseline_path(tenant, case_id)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(blob, fh, indent=2, sort_keys=True)
    os.replace(tmp, path)
    return blob


# ────────────────────────────────────────────────────────────────────────
# Signal gating
# ────────────────────────────────────────────────────────────────────────
_SIGNAL_TRIGGERS = (
    "returning_visitor",
    "geo_mismatch",
    "referrer_competitor",
    "form_anomaly",
    "high_intent",
    "low_intent",
    "after_hours",
)


def signal_warrants_overlay(signal: dict) -> tuple[bool, str]:
    """Return (yes/no, reason). At least one trigger must be set true.

    The seven triggers per docs/architecture/transformer-sites.md
    §Composition signals. Anything else = baseline only.
    """
    if not isinstance(signal, dict) or not signal:
        return False, "no signal"
    fired = [k for k in _SIGNAL_TRIGGERS if bool(signal.get(k))]
    if not fired:
        return False, "no qualifying signal"
    return True, "fired:" + ",".join(fired)


# ────────────────────────────────────────────────────────────────────────
# LLM outbound — CODIE proxy first, Anthropic direct fallback
# ────────────────────────────────────────────────────────────────────────
def _keychain_anthropic_key() -> str | None:
    """Pull Anthropic key via secrets_store (tenant=main) — same source as server.py."""
    try:
        from secrets_store import secret_get  # late import to avoid boot cost
        rec = secret_get("main", "anthropic")
        if isinstance(rec, dict):
            return rec.get("api_key") or rec.get("key")
        if isinstance(rec, str):
            return rec
    except Exception:
        pass
    # Fallback: legacy keychain.json shape, atoms/keychain.json
    try:
        path = os.path.join(ATLAS_ROOT, "atoms", "keychain.json")
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                kc = json.load(fh)
            v = kc.get("anthropic")
            if isinstance(v, dict):
                return v.get("api_key")
            return v
    except Exception:
        pass
    return None


def _codie_proxy_call(prompt: str, *, max_tokens: int = 1024) -> str:
    """Outbound call through the CODIE compression proxy.

    STUB: CODIE Anthropic proxy is not yet wired in this repo (gold-hunt
    finding — see MEMORY.md atlas-gold-hunt-findings.md: "CODIE Anthropic
    proxy DOES NOT EXIST" — only a 32-line stub). Raises ImportError so
    callers can fall back to _anthropic_direct.
    """
    # STUB: CODIE proxy not yet wired — see gently_codie::squeeze TODO.
    _stub_log(
        symbol="_codie_proxy_call",
        reason="CODIE proxy not yet wired (gold-hunt finding)",
        todo="wire to gently_codie::squeeze once CODIE crate has HTTP face",
        severity="high",
    )
    raise ImportError("codie_proxy: not wired yet (stub)")


def _anthropic_direct(prompt: str, *, max_tokens: int = 1024,
                      model: str = "claude-opus-4-7-1m",
                      timeout: float = 30.0) -> str:
    """Direct Anthropic call via the same shape server.py uses (see llm()).

    Raises CompositionError if the key is missing or the call fails so the
    caller can fall back to baseline-only.
    """
    key = _keychain_anthropic_key()
    if not key:
        raise CompositionError("no anthropic key in secrets_store/keychain")
    body = json.dumps({
        "model": model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=body,
        headers={
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = json.load(r)
    except urllib.error.HTTPError as e:
        raise CompositionError(f"anthropic http {e.code}: {e.reason}") from e
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        raise CompositionError(f"anthropic call failed: {e}") from e
    parts = payload.get("content") or []
    return "".join(b.get("text", "") for b in parts if isinstance(b, dict)).strip()


# ────────────────────────────────────────────────────────────────────────
# Overlay
# ────────────────────────────────────────────────────────────────────────
_OVERLAY_PROMPT_TMPL = string.Template("""You are composing a personalized version of a microsite for a specific visitor.

CASE SPEC: $case_spec_json
BASELINE: $baseline_json
VISITOR SIGNAL: $signal_json
LOCK REGIONS (do NOT modify): $lock_regions_json

Return a JSON patch over the baseline composition. Only modify regions
with mode=transform. Output strictly valid JSON of shape:
{"region_patches": {"<region_name>": "<new_content>", ...}}
""")


def _load_case_spec(tenant: str, case_id: str) -> dict:
    """Load the Case spec via case_grammar (built in parallel). Late-bound.

    Falls back to reading slugs/<tenant>.cases.json directly if the module
    isn't on path yet — avoids deadlocking on wave-A peer agents.
    """
    try:
        # Late import — case_grammar.py is built by a sibling wave-A agent.
        from case_grammar import case_read  # type: ignore
        spec = case_read(tenant, case_id)
        if isinstance(spec, dict):
            return spec
    except Exception:
        pass
    # Fallback: walk slugs/<tenant>.cases.json
    try:
        path = os.path.join(SLUGS_DIR, f"{tenant}.cases.json")
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
            cases = doc.get("cases", doc) if isinstance(doc, dict) else []
            if isinstance(cases, list):
                for c in cases:
                    if isinstance(c, dict) and c.get("case_id") == case_id:
                        return c
    except Exception:
        pass
    # Last resort: synthesise from baseline so overlay can still proceed.
    try:
        b = baseline(tenant, case_id)
        return {
            "case_id": case_id,
            "tenant": tenant,
            "kind": b.get("case_kind", "generic"),
            "label": b.get("label", case_id),
            "tagline": b.get("tagline", ""),
            "theme": b.get("theme", {}),
            "intake": b.get("intake", []),
            "regions": b.get("regions", []),
            "routing": b.get("routing", {}),
        }
    except CompositionError:
        return {"case_id": case_id, "tenant": tenant, "regions": []}


def _case_context_overlay(tenant: str, case_id: str, query: str) -> list:
    """Tiered-RAG cascade for additional case context. Returns hit list or []."""
    try:
        from vector_db import vector_query_cascade  # type: ignore
        res = vector_query_cascade(
            tenant=tenant,
            chat_name=f"case-{case_id}",
            folder_id=f"case-{case_id}",
            query=query,
            top_k=6,
        )
        if isinstance(res, dict):
            return res.get("hits") or []
    except Exception:
        return []
    return []


def _partition_regions(case_spec: dict) -> tuple[list, list, list]:
    """Return (transform, verbatim, lock) region lists."""
    transform, verbatim, lock = [], [], []
    for r in case_spec.get("regions") or []:
        if not isinstance(r, dict):
            continue
        mode = r.get("mode", "transform")
        if mode == "lock":
            lock.append(r)
        elif mode == "verbatim":
            verbatim.append(r)
        else:
            transform.append(r)
    return transform, verbatim, lock


def overlay(tenant: str, case_id: str, signal: dict) -> dict:
    """LLM-rewritten composition delta over the baseline.

    Returns {"region_patches": {region_name: new_content, ...},
             "applied": bool, "fallback_reason": str | None}.

    Never raises — on any failure returns an empty patch with a reason so
    serve() can keep showing baseline. Lock regions are stripped before
    being sent to the LLM (mode=lock); verbatim regions go in only as a
    "do not touch" list.
    """
    base = baseline(tenant, case_id)  # may raise CompositionError; caller's problem
    case_spec = _load_case_spec(tenant, case_id)
    transform_regions, verbatim_regions, lock_regions = _partition_regions(case_spec)

    # Strip lock content from the prompt entirely (regulators' constraint).
    safe_case_spec = dict(case_spec)
    safe_case_spec["regions"] = [
        {**r, "content": "[LOCKED — NOT SHOWN]"} if r.get("mode") == "lock" else r
        for r in case_spec.get("regions") or []
    ]
    safe_baseline = dict(base)
    safe_baseline["regions"] = [
        {**r, "content": "[LOCKED — NOT SHOWN]"} if r.get("mode") == "lock" else r
        for r in base.get("regions") or []
    ]

    # Optional: pull related case context from tiered RAG to seed the prompt.
    rag_query = (signal.get("intent") or signal.get("query")
                 or base.get("tagline") or base.get("label") or case_id)
    hits = _case_context_overlay(tenant, case_id, rag_query)
    if hits:
        safe_case_spec["_rag_hints"] = [
            {"score": h.get("score"), "scope": h.get("scope"),
             "text": (h.get("text") or "")[:400]}
            for h in hits[:6]
        ]

    lock_names = [r.get("name") for r in (verbatim_regions + lock_regions)]
    prompt = _OVERLAY_PROMPT_TMPL.substitute(
        case_spec_json=json.dumps(safe_case_spec, sort_keys=True)[:8000],
        baseline_json=json.dumps(safe_baseline, sort_keys=True)[:8000],
        signal_json=json.dumps(signal, sort_keys=True)[:2000],
        lock_regions_json=json.dumps(lock_names),
    )

    # Try CODIE first, then Anthropic direct. STUB if neither answers.
    raw = None
    fallback_reason = None
    try:
        raw = _codie_proxy_call(prompt)
    except (ImportError, CompositionError) as e:
        # Expected path while CODIE is unwired.
        try:
            raw = _anthropic_direct(prompt)
        except CompositionError as e2:
            _stub_log(
                symbol="overlay.llm_unavailable",
                reason=f"both CODIE proxy and Anthropic direct failed: codie={e}; anthropic={e2}",
                todo="wire CODIE proxy OR ensure anthropic key in secrets_store(main)",
                severity="high",
            )
            return {"region_patches": {}, "applied": False,
                    "fallback_reason": f"llm unavailable: {e2}"}

    # Parse LLM JSON. LLMs love to wrap in prose — pull the {...} substring.
    patches = {}
    if raw:
        try:
            start = raw.find("{")
            end = raw.rfind("}")
            if start >= 0 and end > start:
                doc = json.loads(raw[start:end + 1])
                rp = doc.get("region_patches")
                if isinstance(rp, dict):
                    patches = {k: v for k, v in rp.items() if isinstance(v, str)}
        except (json.JSONDecodeError, ValueError):
            fallback_reason = "llm returned non-JSON"
            _stub_log(
                symbol="overlay.parse",
                reason="LLM overlay output failed JSON parse",
                todo="add structured-output grammar / retry once",
                severity="low",
            )

    # Strip any patches the model produced for lock/verbatim regions.
    forbidden = set(lock_names)
    patches = {k: v for k, v in patches.items() if k not in forbidden}

    return {
        "region_patches": patches,
        "applied": bool(patches),
        "fallback_reason": fallback_reason,
    }


# ────────────────────────────────────────────────────────────────────────
# HTML render (stdlib only)
# ────────────────────────────────────────────────────────────────────────
def _theme_css_vars(theme: dict) -> str:
    th = {
        "primary": "#1a3a6e",
        "accent": "#f4a300",
        "font_family": "Inter, system-ui, sans-serif",
        "radius_px": 12,
        "spacing_unit": 4,
    }
    if isinstance(theme, dict):
        th.update({k: v for k, v in theme.items() if v not in (None, "")})
    return (
        f"--primary:{th['primary']};"
        f"--accent:{th['accent']};"
        f"--font-family:{th['font_family']};"
        f"--radius:{th['radius_px']}px;"
        f"--space:{th['spacing_unit']}px;"
    )


def _region_html(region: dict) -> str:
    name = _html.escape(str(region.get("name", "")))
    mode = region.get("mode", "transform")
    content = region.get("content", "") or ""
    # Verbatim/lock content is shown as escaped text — never injected raw.
    safe = _html.escape(content)
    # Preserve simple line breaks.
    safe = safe.replace("\n", "<br>")
    return (
        f'<section data-region="{name}" data-mode="{_html.escape(mode)}" class="region region-{name}">'
        f"<div class=\"region-body\">{safe}</div>"
        f"</section>"
    )


def _intake_html(intake: list) -> str:
    if not intake:
        return ""
    rows = []
    for f in intake:
        if not isinstance(f, dict):
            continue
        field = _html.escape(str(f.get("field", "")))
        label = _html.escape(str(f.get("label", field)))
        req = " required" if f.get("required") else ""
        kind = _html.escape(str(f.get("type", "text")))
        rows.append(
            f'<label class="intake-row" data-tour-id="customer-intake-form">'
            f'<span class="intake-lbl">{label}</span>'
            f'<input name="{field}" type="{kind}"{req}>'
            f'</label>'
        )
    return (
        '<form class="intake" method="post" action="/api/case/intake">'
        + "".join(rows)
        + '<button type="submit" class="intake-submit">Continue</button>'
        + '</form>'
    )


_PAGE_TMPL = string.Template("""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>$title</title>
<style>
:root{$theme_vars}
*{box-sizing:border-box}
html,body{margin:0;padding:0;background:#fff;color:#101418;font-family:var(--font-family)}
main{display:grid;grid-template-columns:1fr;gap:calc(var(--space)*6);max-width:780px;margin:0 auto;padding:calc(var(--space)*6) calc(var(--space)*4)}
h1{font-size:28px;line-height:1.15;margin:0 0 calc(var(--space)*2);color:var(--primary)}
.tagline{color:#475065;font-size:16px;margin:0 0 calc(var(--space)*4)}
.region{border-radius:var(--radius);padding:calc(var(--space)*4);background:#f7f9fc}
.region[data-mode="verbatim"]{background:#eef2f6;border-left:4px solid var(--primary)}
.region[data-mode="lock"]{background:#eef2f6;border-left:4px solid #888;opacity:.95}
.region-body{font-size:15px;line-height:1.55}
.intake{display:grid;grid-template-columns:1fr;gap:calc(var(--space)*3);background:#fff;border:1px solid #d8dde6;border-radius:var(--radius);padding:calc(var(--space)*4)}
.intake-row{display:flex;flex-direction:column;gap:calc(var(--space)*1);font-size:13px;color:#475065}
.intake input{padding:calc(var(--space)*2);border:1px solid #ccd2dd;border-radius:calc(var(--radius)/2);font:inherit;font-size:15px}
.intake input:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px color-mix(in srgb, var(--accent) 25%, transparent)}
.intake-submit{background:var(--primary);color:#fff;border:0;border-radius:calc(var(--radius)/2);padding:calc(var(--space)*3) calc(var(--space)*4);font:inherit;font-size:15px;cursor:pointer}
.intake-submit:hover{filter:brightness(1.08)}
@media(min-width:720px){main{padding:calc(var(--space)*10) calc(var(--space)*6)}h1{font-size:36px}}
</style>
</head>
<body data-tenant="$tenant" data-case-id="$case_id" data-skin="customer">
<main>
<header>
<h1>$label</h1>
<p class="tagline">$tagline</p>
</header>
$regions_html
$intake_html
</main>
</body>
</html>
""")


def render_html(composition: dict, theme: dict, lock_regions: list) -> str:
    """Render a composition blob (baseline OR overlay-applied) to HTML.

    `lock_regions` is the list of region names that must not be modified
    (verbatim+lock). This function only uses it to annotate the HTML;
    enforcement is upstream in overlay().
    """
    if not isinstance(composition, dict):
        raise CompositionError("composition must be a dict")
    tenant = _html.escape(str(composition.get("tenant", "")))
    case_id = _html.escape(str(composition.get("case_id", "")))
    label = _html.escape(str(composition.get("label", "")))
    tagline = _html.escape(str(composition.get("tagline", "")))
    title = label or case_id or "nixzlab"

    regions = composition.get("regions") or []
    regions_html = "".join(_region_html(r) for r in regions if isinstance(r, dict))
    intake_html = _intake_html(composition.get("intake") or [])
    theme_vars = _theme_css_vars(theme or {})

    return _PAGE_TMPL.substitute(
        title=_html.escape(title),
        theme_vars=theme_vars,
        tenant=tenant,
        case_id=case_id,
        label=label,
        tagline=tagline,
        regions_html=regions_html,
        intake_html=intake_html,
    )


# ────────────────────────────────────────────────────────────────────────
# Serve — the two-tier orchestrator
# ────────────────────────────────────────────────────────────────────────
def _apply_overlay(blob: dict, patches: dict) -> dict:
    """Apply LLM region patches to a baseline blob — returns NEW dict (no mutate)."""
    if not patches:
        return blob
    out = dict(blob)
    new_regions = []
    for r in blob.get("regions") or []:
        if not isinstance(r, dict):
            new_regions.append(r)
            continue
        if r.get("mode") == "transform" and r.get("name") in patches:
            new_regions.append({**r, "content": patches[r["name"]]})
        else:
            new_regions.append(r)
    out["regions"] = new_regions
    out["overlay_applied"] = True
    return out


async def _overlay_then_record(tenant: str, case_id: str, signal: dict,
                                baseline_blob: dict) -> dict:
    """Run overlay in an executor (urllib is sync) and return the rendered HTML.

    Caller can await this task to get the swapped HTML, or fire-and-forget if
    they only want the baseline. Records a billing event on success.
    """
    loop = asyncio.get_event_loop()
    try:
        patch = await loop.run_in_executor(None, overlay, tenant, case_id, signal)
    except CompositionError as e:
        return {"html": render_html(baseline_blob, baseline_blob.get("theme", {}),
                                     [r.get("name") for r in baseline_blob.get("regions", [])
                                      if r.get("mode") in ("verbatim", "lock")]),
                "applied": False, "reason": str(e)}
    composed = _apply_overlay(baseline_blob, patch.get("region_patches") or {})
    lock_names = [r.get("name") for r in baseline_blob.get("regions", [])
                  if r.get("mode") in ("verbatim", "lock")]
    html_out = render_html(composed, composed.get("theme", {}), lock_names)
    # Best-effort billing event: overlay_invoked (per cases-substrate.md).
    if patch.get("applied"):
        _emit_billing_event(tenant, case_id, "overlay_invoked", signal)
    return {"html": html_out, "applied": bool(patch.get("applied")),
            "reason": patch.get("fallback_reason")}


def _emit_billing_event(tenant: str, case_id: str, event: str, payload: dict) -> None:
    """Append a billing event row. STUB until Trollz fork RLS lands (Week 5B).

    Per cases-substrate.md §Per-Case billing events: stored in `payment_events`
    table. Until that table exists, we tack a JSON line into a sidecar.
    """
    # STUB: payment_events table not yet provisioned (Trollz fork — Week 5B).
    _stub_log(
        symbol="_emit_billing_event",
        reason="payment_events table not yet provisioned (Trollz fork Week 5B)",
        todo="wire to payment_events insert once trollz schema migrates in",
        severity="medium",
    )
    try:
        path = os.path.join(SLUGS_DIR, f"{tenant}.billing_events.jsonl")
        row = {
            "ts": _dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tenant": tenant,
            "case_id": case_id,
            "event": event,
            "payload": payload or {},
        }
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    except Exception:
        pass


def serve(tenant: str, case_id: str, signal: dict):
    """Return (baseline_html, overlay_task_or_None).

    The baseline HTML is computed synchronously and serves <100ms. If the
    signal warrants overlay, an asyncio.Task is scheduled and returned so
    callers can either:
      - ignore it (visitor sees baseline — fine; SEO/crawler path)
      - await it (server-side swap)
      - hook into client-side HTMX swap via the returned future

    If no asyncio event loop is running (sync caller), returns (html, None)
    even when the signal would have warranted overlay — server.py will
    decide whether to fire a thread.
    """
    blob = baseline(tenant, case_id)  # raises CompositionError if not published
    theme = blob.get("theme", {})
    lock_names = [r.get("name") for r in blob.get("regions", [])
                  if r.get("mode") in ("verbatim", "lock")]
    html_out = render_html(blob, theme, lock_names)

    fire, _reason = signal_warrants_overlay(signal or {})
    if not fire:
        return html_out, None

    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            task = loop.create_task(
                _overlay_then_record(tenant, case_id, signal, blob)
            )
            return html_out, task
    except RuntimeError:
        pass
    # No running loop — caller is sync. They can re-invoke overlay() directly
    # in a thread if they want it. We honor the contract: baseline only.
    return html_out, None


# ────────────────────────────────────────────────────────────────────────
# Self-test (python3 -m composition_runtime)
# ────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import tempfile
    demo_tenant = "demo"
    demo_case = "smoke-test"
    demo_spec = {
        "case_id": demo_case,
        "tenant": demo_tenant,
        "kind": "insurance-quote",
        "label": "Smoke Test Quote",
        "tagline": "If you can read this, baseline render works.",
        "theme": {"primary": "#1a3a6e", "accent": "#f4a300"},
        "intake": [
            {"field": "name", "label": "Your name", "required": True},
            {"field": "email", "label": "Email", "required": True, "type": "email"},
        ],
        "regions": [
            {"name": "hero", "mode": "transform",
             "baseline": "Get a smoke-test quote in under 60 seconds."},
            {"name": "disclosures", "mode": "verbatim",
             "content": "Demo disclosure text — MA license #...."},
            {"name": "carrier_panel", "mode": "lock",
             "content": "INTERNAL ONLY"},
        ],
    }
    blob = precompute_baseline(demo_tenant, demo_case, demo_spec)
    html_out, task = serve(demo_tenant, demo_case, {})
    print(f"[smoke] baseline render: {len(html_out)} bytes, task={task!r}")
    fire, reason = signal_warrants_overlay({"high_intent": True})
    print(f"[smoke] signal gate: fire={fire} reason={reason}")
    # Clean up
    try:
        os.unlink(_baseline_path(demo_tenant, demo_case))
    except OSError:
        pass
