"""project_bootstrap — unified intake workflow for new Projects (2026-06-20).

Combines: porkbun_hunt (domain search + SEO noise check + price) + noun_project
(icon picker) + ptc_engine (theme hue) + a reflective questionnaire that forces
tech-stack choices instead of letting the user wave-hand "I'll figure it out."

Called by:
- CLI: `python3 project_bootstrap.py <name> "<intent>"`
- Server: WORKFLOWS["new-project"] step actions in server.py
- Frontend: /new-project wizard (React, queued for next session)

Doctrine — the reflective question pattern (Tom 2026-06-20):
> "questionair that systematiclly reflects question to we need to break
>  down all nuance by forcing the user to choose technology"

Each question doesn't accept vague answers. The reflect() pass mirrors the
user's response back as a binary or trinary choice they must commit to.

Spec:
- /home/tom/.claude/projects/-data-Projects-ATLAS/memory/atlas-project-bootstrap-2026-06-20.md
- /home/tom/.claude/projects/-data-Projects-ATLAS/memory/atlas-nixstring-design-system-2026-06-20.md
"""
from __future__ import annotations
import json, os, sys, subprocess, time
from pathlib import Path

ROOT = Path("/data/Projects/ATLAS")
sys.path.insert(0, str(ROOT))


# ─── Step 1: Domain search (delegates to bin/porkbun_hunt) ───────────────

def domain_search(base_name: str, *, tld_set: str = "extended",
                  limit: int = 30, with_noise_check: bool = True) -> dict:
    """Hammers Porkbun checkDomain + DDG/Wiki noise check via porkbun_hunt.

    Returns:
        {"ok": True, "base": ..., "candidates": [
            {"domain": ..., "available": True, "price": "9.99",
             "noise_hit": False, "noise_sources": []},
            ...
        ]}
    """
    cmd = [sys.executable, str(ROOT/"bin"/"porkbun_hunt"), base_name,
           "--tld-set", tld_set, "--limit", str(limit), "--json", "--delay", "0.8"]
    if not with_noise_check: cmd.append("--no-noise-check")
    try:
        out = subprocess.check_output(cmd, timeout=600).decode("utf-8","replace")
        data = json.loads(out)
        return {"ok": True, "base": base_name, "candidates": data.get("candidates", [])}
    except subprocess.CalledProcessError as e:
        return {"ok": False, "error": f"porkbun_hunt exit {e.returncode}", "stderr": e.output[-400:] if e.output else ""}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "porkbun_hunt timeout (10min)"}
    except json.JSONDecodeError as e:
        return {"ok": False, "error": f"bad JSON: {e}"}


def domain_top_pick(candidates: list[dict]) -> dict | None:
    """Among available candidates, return the lowest-noise + cheapest pick."""
    clean = [c for c in candidates
             if c.get("available") and not c.get("noise_hit", False)]
    if not clean: return None
    # Sort: prefer .com, then short, then cheap
    def score(c):
        d = c.get("domain", "")
        tld = d.split(".")[-1] if "." in d else ""
        tld_rank = {"com":0, "io":1, "ai":2, "co":3, "app":4, "dev":5}.get(tld, 9)
        return (tld_rank, len(d), float(c.get("price") or 999))
    return sorted(clean, key=score)[0]


# ─── Step 2: Icon picker (NounProject) ───────────────────────────────────

def icon_search(query: str, limit: int = 12) -> dict:
    from noun_project import search_icons
    return search_icons(query, limit=limit)


# ─── Step 3: Theme hue (PTC) ─────────────────────────────────────────────

def theme_pick(project_id: str, mode: str = "system") -> dict:
    from ptc_engine import theme_for_project
    return theme_for_project(project_id, mode=mode)


# ─── Step 4: Reflective questionnaire (forces tech choices) ──────────────
#
# Each item is a REFLECTIVE prompt: user answers → reflect() rephrases as
# a binary/trinary choice → user picks → answer is locked. No vagueness.

REFLECTIVE_QUESTIONS = [
    # ─── Vertical / Persona ─────────────────────────────────
    {
        "id":     "audience",
        "ask":    "Who walks in the door — strangers from a Google search, or people you already know?",
        "choices": [
            ("cold",      "Strangers (cold traffic, need to convert)"),
            ("warm",      "Existing relationships (newsletter, repeat customers)"),
            ("internal",  "Just me / my team (internal tool)"),
        ],
        "drives": "case.kind + composition_runtime overlay strategy",
    },
    # ─── Render Tier ────────────────────────────────────────
    {
        "id":     "render_tier",
        "ask":    "Does the visitor SEE something rendered, or just READ/TYPE?",
        "choices": [
            ("none",   "Text + cards only (chat-CRM)"),
            ("fast",   "AI-generated images / video in seconds (FLUX/TRELLIS/LTX)"),
            ("godot",  "Interactive web 3D / lightweight games (Godot HTML5)"),
            ("ue",     "Photoreal walkthroughs (Unreal Engine, operator-local)"),
        ],
        "drives": "case.render_backend field",
    },
    # ─── Revenue ────────────────────────────────────────────
    {
        "id":     "revenue",
        "ask":    "How does money come in?",
        "choices": [
            ("none",         "No money yet (test / personal / portfolio)"),
            ("one_time",     "One-time payment per intake (quote, booking, asset)"),
            ("subscription", "Monthly subscription"),
            ("marketplace",  "Marketplace — take a cut of buyer↔seller transactions"),
            ("ads_referral", "Affiliate / referral / ad-supported"),
        ],
        "drives": "billing-tracker Case + Stripe integration shape",
    },
    # ─── Identity gate ──────────────────────────────────────
    {
        "id":     "identity",
        "ask":    "Does the visitor need to sign IN, or can they act anonymously?",
        "choices": [
            ("anon",      "Anonymous — they fill a form once, that's it"),
            ("magic",     "Magic-link / OTP for repeat visits"),
            ("oauth",     "Full OAuth (Google / Apple / GitHub)"),
            ("wallet",    "Crypto wallet (Web3 / Sui)"),
        ],
        "drives": "auth gating + customer-thread persistence model",
    },
    # ─── Operator workflow ──────────────────────────────────
    {
        "id":     "operator_action",
        "ask":    "What do YOU do with each intake?",
        "choices": [
            ("auto",      "Nothing — the system answers automatically"),
            ("review",    "I review each one and approve / reject"),
            ("manual",    "I do all the actual work, system just routes"),
        ],
        "drives": "approval-gate vs auto-flow in case routing",
    },
    # ─── Public face ────────────────────────────────────────
    {
        "id":     "public_face",
        "ask":    "Is the URL going public, or just shared 1:1?",
        "choices": [
            ("public",   "Public — needs SEO, OpenGraph, social previews"),
            ("private",  "Shared only with people who get the link"),
            ("embedded", "Embedded in someone else's site (iframe)"),
        ],
        "drives": "domain claim + SEO meta + Transformer Sites baseline strategy",
    },
]


def reflective_summary(answers: dict) -> dict:
    """Take the operator's answers and produce a synthesized Case-spec stub.

    answers = {question_id: choice_id}
    """
    render_backend = answers.get("render_tier", "none")
    revenue        = answers.get("revenue", "none")
    audience       = answers.get("audience", "cold")
    identity       = answers.get("identity", "anon")
    operator       = answers.get("operator_action", "review")
    public_face    = answers.get("public_face", "public")

    # Map to a Case kind
    if audience == "internal" and render_backend == "none":
        kind = "custom"  # internal tool
    elif revenue in ("subscription", "marketplace") and public_face == "public":
        kind = "insurance-quote"  # general inbound-lead pattern (rename if vertical-specific later)
    elif render_backend in ("godot", "ue") and audience == "cold":
        kind = "game-tweet" if render_backend == "godot" else "realtor-tour"
    else:
        kind = "custom"

    return {
        "case_kind": kind,
        "render_backend": render_backend,
        "auth_mode": identity,
        "approval_required": operator == "review",
        "billing_event_class": revenue,
        "seo_required": public_face == "public",
        "iframe_embeddable": public_face == "embedded",
        "answers_raw": answers,
    }


# ─── Step 5: Full bootstrap (CLI entrypoint) ─────────────────────────────

def bootstrap(name: str, intent: str = "", *, do_domain: bool = True,
              do_icons: bool = True, do_theme: bool = True) -> dict:
    """Run the full bootstrap end-to-end (non-interactive — for CLI / API).
    Returns a structured result the caller can present as cards or render
    as a wizard step list.
    """
    result = {"name": name, "intent": intent, "ts": int(time.time())}

    if do_theme:
        result["theme"] = theme_pick(name)

    if do_icons:
        q = intent.strip() or name
        result["icons"] = icon_search(q, limit=8)

    if do_domain:
        result["domains"] = domain_search(name, tld_set="core", limit=20,
                                          with_noise_check=False)  # noise check optional CLI
        candidates = result["domains"].get("candidates", []) if result["domains"].get("ok") else []
        result["domain_top_pick"] = domain_top_pick(candidates)

    result["questionnaire"] = {
        "questions": REFLECTIVE_QUESTIONS,
        "note": "Frontend wizard presents one at a time; reflect() forces a choice.",
    }
    return result


# ─── CLI ─────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: project_bootstrap <name> [intent]", file=sys.stderr)
        print("       project_bootstrap myidea 'I want to sell hats'", file=sys.stderr)
        sys.exit(1)
    name = sys.argv[1]
    intent = " ".join(sys.argv[2:]) if len(sys.argv) > 2 else ""
    # Default CLI run: skip the slow domain search; emit a fast preview
    # of theme + icons + questions. Add --full for the full sweep.
    full = "--full" in sys.argv
    do_domain = full
    result = bootstrap(name, intent, do_domain=do_domain)
    print(json.dumps(result, indent=2))
