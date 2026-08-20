#!/data/Projects/ATLAS/.venv/bin/python3
"""emit_roadmap.py — push the full nixi_annotate + MEGA-PLAN roadmap to DCC.

One `kind=intent` claim per planned build item, with 5W body. Idempotent
on rerun (each scope is unique).

USAGE:
  BACKEND/logic/nixi_annotate/scripts/emit_roadmap.py

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations
import json, os, subprocess, sys
from datetime import datetime, timezone

DCC = "/data/Projects/ATLAS/bin/dcc"
ENV = {**os.environ, "DCC_AGENT": "nixi_annotate_builder"}

NOW = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

ITEMS = [
    # ───── MEGA-PLAN (nixstring.com universal intake + routing engine) ─────
    ("checkpoint", "megaplan/c1_done", {
        "status": "done", "who": "nixi_annotate_builder",
        "what": "Checkpoint 1 — furniture.com cleaning pipeline",
        "why": "MEGA-PLAN §4 Checkpoint 1 — seed task; reference pattern for new cleaning pipelines",
        "where_loc": "bin/furniture_pipeline + stores/furniture.sqlite + cleaned/furniture_priced.xlsx",
        "when_iso": NOW,
        "artifacts": [
            "BACKEND/logic/furniture/furniture_store.py",
            "bin/furniture_pipeline",
            "MEDIA/CLOTHING_MODELS/furniture_scrape/cleaned/furniture_priced.xlsx",
        ],
        "stats": {"priced": 1208, "deduped": 1016, "sheets": 10, "dcc_claims": 9},
    }),
    ("intent", "megaplan/c2_pending", {
        "status": "pending", "who": "nixi_annotate_builder",
        "what": "Checkpoint 2 — nixstring_intake service (port 7831)",
        "why": "MEGA-PLAN §4 Checkpoint 2 — canonical 5W label pattern; downstream of pdf_forms.spawn_intake",
        "where_loc": "BACKEND/api/nixstring_intake/server.py + BACKEND/logic/nixstring_intake/intake_store.py",
        "when_iso": NOW,
        "plan_steps": ["2.1 clone lennox/intake_store.py schema + add tenant_id/who/what/why/where_loc/when_iso/kind",
                       "2.2 build server.py on :7831 with /health /api/intakes /api/onboard/{start,save,upload,submit}",
                       "2.3 dcc_bridge.py emits 5W claims on every state transition",
                       "2.4 bin/nixstring_intake_seed (5 sample rows)",
                       "2.5 register in proxy_matrix_registry.json",
                       "2.6 FRONTEND/web/nixstring_intake.html 5-step wizard"],
        "blocked_by": "needs owner approval on signup auth + Stripe tier gating",
    }),
    ("intent", "megaplan/c3_pending", {
        "status": "pending", "who": "nixi_annotate_builder",
        "what": "Checkpoint 3 — nixstring_assets service (port 7832): Pinterest + NounProject + char_desc",
        "why": "MEGA-PLAN §4 Checkpoint 3 — visual substrate; icons label things, pictures get human char descriptions",
        "where_loc": "BACKEND/api/nixstring_assets/server.py + BACKEND/logic/nixstring_assets/",
        "when_iso": NOW,
        "plan_steps": ["3.1 asset_store.py with assets/asset_labels/asset_descriptions tables",
                       "3.2 char_desc.py using local ollama qwen3.5:0.8b (free-local default)",
                       "3.3 server.py routes: /api/assets/{search,label,describe,id}",
                       "3.4 register in proxy_matrix_registry.json"],
        "llm_default": "ollama qwen3.5:0.8b (per feedback-zero-budget-free-local-default.md)",
        "blocked_by": "needs Pinterest client_id/secret; NounProject API slot not yet defined",
    }),
    ("intent", "megaplan/c4_pending", {
        "status": "pending", "who": "nixi_annotate_builder",
        "what": "Checkpoint 4 — per-tenant subdomains + Porkbun DNS + Caddy wildcard cert",
        "why": "MEGA-PLAN §4 Checkpoint 4 — outward-facing half; <tenant>.nixstring.com routing",
        "where_loc": "BACKEND/api/proxy_matrix/server.py + droplet/Caddyfile.nixstring + bin/porkbun_wildcard",
        "when_iso": NOW,
        "plan_steps": ["4.1 BACKEND/db/nixstring_mail/0001_schema.sql — tenant_id + domains + mailbox_kind",
                       "4.2 extend nixstring_webmail/mail_store.py → add_tenant_domain(slug, owner_email)",
                       "4.3 bin/porkbun_wildcard cert|add|list for wildcard cert + subdomain A-records",
                       "4.4 droplet/Caddyfile.nixstring: *.nixstring.com block with dns porkbun tls",
                       "4.5 proxy_matrix/_match_host(host) — Host header → tenant backend target",
                       "4.6 HUBS/nixstring/CLAUDE.md (mirrors _NIXSTRING_BROWSER/CLAUDE.md voice)",
                       "4.7 HUBS/nixstring/{web,intake,webmail,assets,comms,storefront,logic,db}/ scaffolding",
                       "4.8 bin/droplet deploy of Caddyfile + bin/* + bin/porkbun_wildcard"],
        "porkbun_keys": "PORKBUN_API_KEY + PORKBUN_SECRET_KEY already in VAULT/secrets/.env",
        "blocked_by": "needs Caddy restart on droplet + DNS A-record provisioning for <tenant>.nixstring.com",
    }),

    # ───── nixi_annotate (ATH-MaaS) — DONE ─────
    ("checkpoint", "nixi_annotate/a_done", {
        "status": "done", "who": "nixi_annotate_builder",
        "what": "nixi_annotate Checkpoint A — doctrine + storage",
        "why": "5th nixi domain; anchors everything else",
        "where_loc": "_NIXSTRING_BROWSER/nixi/nixi_annotate/NIXI.md + BACKEND/logic/nixi_annotate/annotate_store.py",
        "when_iso": NOW,
        "artifacts": [
            "_NIXSTRING_BROWSER/nixi/nixi_annotate/NIXI.md",
            "BACKEND/logic/nixi_annotate/__init__.py",
            "BACKEND/logic/nixi_annotate/annotate_store.py",
            "bin/nixstring_annotate_seed",
        ],
        "stats": {"tables": 4, "seeded_rows": 8, "dcc_claims": 12},
    }),
    ("checkpoint", "nixi_annotate/b_done", {
        "status": "done", "who": "nixi_annotate_builder",
        "what": "nixi_annotate Checkpoint B — athmaas engine + HTTP server",
        "why": "lock-in core: sign element via VLM, attach note, rehydrate on drift",
        "where_loc": "BACKEND/logic/athmaas/ + BACKEND/api/nixi_annotate/server.py + proxy_matrix_registry.json",
        "when_iso": NOW,
        "artifacts": [
            "BACKEND/logic/athmaas/__init__.py",
            "BACKEND/logic/athmaas/signature.py",
            "BACKEND/logic/athmaas/attach.py",
            "BACKEND/logic/athmaas/rehydrate.py",
            "BACKEND/api/nixi_annotate/server.py",
            "BACKEND/registry/proxy_matrix_registry.json (nixi_annotate entry on /latex /nixi_annotate /api/annotate /api/pdf_forms)",
        ],
        "endpoints": ["/health", "/api/annotate/sign", "/api/annotate/attach", "/api/annotate/rehydrate",
                      "/api/annotate/list", "/api/annotate/domain_add", "/api/pdf_forms/extract",
                      "/api/pdf_forms/spawn"],
        "vlm_default": "ollama qwen3-vl:2b",
        "ocr_default": "ollama glm-ocr:latest",
    }),
    ("checkpoint", "nixi_annotate/c_done", {
        "status": "done", "who": "nixi_annotate_builder",
        "what": "nixi_annotate Checkpoint C — pdf_forms",
        "why": "PDF form-line extraction + side-by-side intake spawn",
        "where_loc": "BACKEND/logic/pdf_forms/",
        "when_iso": NOW,
        "artifacts": [
            "BACKEND/logic/pdf_forms/__init__.py",
            "BACKEND/logic/pdf_forms/extract_lines.py",
            "BACKEND/logic/pdf_forms/spawn_intake.py",
            "stores/pdf_fixtures/dec-test.pdf",
            "bin/nixi_annotate (launcher with LD_LIBRARY_PATH fix)",
        ],
        "nixos_fix": "libstdc++.so.6 → LD_LIBRARY_PATH=/nix/store/27vbihy8wkbvm7am0n8x9pk573g4zixj-steam-1.0.0.85-fhsenv-rootfs/usr/lib64",
        "stub_state": "nixstring_intake :7831 not yet built; spawn_intake emits kind=state claim with what=pdf_form_spawn_stubbed_until_port_7831_live",
    }),
    ("checkpoint", "nixi_annotate/d_done", {
        "status": "done", "who": "nixi_annotate_builder",
        "what": "nixi_annotate Checkpoint D — frontend + chrome button",
        "why": "user-visible half: 3-pane UI + chrome tab wiring",
        "where_loc": "FRONTEND/web/nixi_annotate.html + chrome.html + tabs.js + FRONTEND/design_loop/latex_editor/ + HUBS/nixstring/CLAUDE.md",
        "when_iso": NOW,
        "artifacts": [
            "FRONTEND/design_loop/latex_editor/ (Figma drop)",
            "FRONTEND/web/nixi_annotate.html (399 lines, Monaco + iframe + pdf.js)",
            "_NIXSTRING_BROWSER/.nixstring_shell/chrome.html (5th system button 📝)",
            "_NIXSTRING_BROWSER/.nixstring_shell/basement/tabs.js (SHELF_PATHS['nixi_annotate'])",
            "_NIXSTRING_BROWSER/nixi/CLAUDE.md (added nixi_annotate to layout)",
            "HUBS/nixstring/CLAUDE.md (LAW 0 + nixi_annotate section)",
        ],
        "panes": ["Monaco LaTeX editor", "Browse iframe + ALLOWED allowlist", "PDF.js with form-line click-spawn"],
    }),

    # ───── nixi_annotate — DEFERRED (out-of-scope per plan §6) ─────
    ("intent", "nixi_annotate/deferred/multi_tab_graph", {
        "status": "pending", "who": "nixi_annotate_builder",
        "what": "Multi-tab annotation graph (nixi_mix integration)",
        "why": "cross-tab synthesis: same doc open in two tabs targeting same site",
        "where_loc": "BACKEND/logic/nixi_annotate/mix.py (new) + nixi_mix bridge",
        "when_iso": NOW,
        "plan_steps": ["new mix.py module that takes (doc_id, tab_ids) and emits cross-tab annotation context",
                       "bridge to existing nixi_mix in _NIXSTRING_BROWSER/nixi/nixi_mix/NIXI.md",
                       "emits DCC kind=mix claim with shared annotations + score"],
    }),
    ("intent", "nixi_annotate/deferred/note_playback", {
        "status": "pending", "who": "nixi_annotate_builder",
        "what": "Note playback via nixi_instructions — 'navigate the iframe in the order I wrote these notes'",
        "why": "replayable annotation-graph — turns annotations into automation",
        "where_loc": "BACKEND/logic/nixi_annotate/playback.py + nixi_instructions bridge",
        "when_iso": NOW,
        "plan_steps": ["walk \\begin{annotate} blocks in doc order",
                       "for each block, emit nixi_instructions verb: atlas.verb('iframe.navigate', url)",
                       "on navigation, re-run REHYDRATE to scroll + highlight the target element",
                       "emits DCC kind=instruction claim with graph_id + step count"],
    }),
    ("intent", "nixi_annotate/deferred/visual_diff", {
        "status": "pending", "who": "nixi_annotate_builder",
        "what": "Visual diff UI for partial rehydration failures",
        "why": "when signature misses but text-similarity is high, surface side-by-side to user for manual lock-in",
        "where_loc": "FRONTEND/web/nixi_annotate.html (extend) + new api/annotate/diff endpoint",
        "when_iso": NOW,
    }),
    ("intent", "nixi_annotate/deferred/paid_membership", {
        "status": "pending", "who": "nixi_annotate_builder",
        "what": "Paid tier for nixi_annotate (multi-doc, multi-tenant, longer signature retention)",
        "why": "tier the feature: free = 1 doc / 50 annots, paid = unlimited + cross-doc graph",
        "where_loc": "BACKEND/api/nixstring_intake/ (Stripe webhook → paid_membership DCC claim)",
        "when_iso": NOW,
        "blocked_by": "nixstring_intake :7831 must exist first (Checkpoint 2)",
    }),
    ("intent", "nixi_annotate/deferred/element_signature_audit", {
        "status": "pending", "who": "nixi_annotate_builder",
        "what": "Audit pass over all existing annotations — verify every visual_hash is still findable",
        "why": "scheduled weekly job that re-runs REHYDRATE on every annotation, emits DCC kind=audit claim with health %",
        "where_loc": "bin/nixi_annotate_audit (new) — runs via bin/orchestrator_loop on Sunday 03:00",
        "when_iso": NOW,
    }),
    ("intent", "nixi_annotate/deferred/wildcard_signing_key", {
        "status": "pending", "who": "nixi_annotate_builder",
        "what": "Wildcard signing key for ATH-MaaS so visual_hashes verify across ATL-AS instances",
        "why": "today every install computes visual_hash locally; cross-instance verification needs a canonical hash",
        "where_loc": "BACKEND/logic/athmaas/signature.py + atlas_master.key reuse (VAULT/secrets/.atlas_master.key)",
        "when_iso": NOW,
    }),

    # ───── Per-feature follow-ups ─────
    ("intent", "followup/install_pymupdf_native", {
        "status": "pending", "who": "nixi_annotate_builder",
        "what": "Drop the LD_LIBRARY_PATH hack — pip install pymupdf with --no-binary :all: or build from source",
        "why": "the current steam FHS rootfs path is brittle; if steam updates the lib moves",
        "where_loc": "/data/Projects/ATLAS/.venv/lib/python3.13/site-packages/pymupdf/",
        "when_iso": NOW,
        "blocked_by": "NixOS gcc + libstdc++ + libmupdf toolchain",
    }),
    ("intent", "followup/drop_legacy_safeSrc", {
        "status": "pending", "who": "nixi_annotate_builder",
        "what": "Extend basement/router.js safeSrc() to use the same ALLOWED allowlist (single source of truth)",
        "why": "right now safeSrc only blocks javascript:/data: — every other iframe is wide open",
        "where_loc": "_NIXSTRING_BROWSER/.nixstring_shell/basement/router.js safeSrc()",
        "when_iso": NOW,
    }),
    ("intent", "followup/chrome_nixi_status_pill", {
        "status": "pending", "who": "nixi_annotate_builder",
        "what": "Wire #bb-nixi status pill to nixi_annotate server counts (annots/sigs/domains_approved)",
        "why": "the pill currently reads bb.nixiStatus; once nixi_annotate is real, expose its counts there",
        "where_loc": "_NIXSTRING_BROWSER/.nixstring_shell/basement/bottombar.js",
        "when_iso": NOW,
    }),
]


def emit(kind, scope, body):
    r = subprocess.run(
        [DCC, "claim", kind, scope, json.dumps(body)],
        capture_output=True, text=True, env=ENV, timeout=30,
    )
    ok = r.returncode == 0
    last = (r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "") or r.stderr.strip()
    return ok, last[:90]


def main():
    done = 0
    fail = 0
    for kind, scope, body in ITEMS:
        ok, last = emit(kind, scope, body)
        print(f"  {'OK' if ok else 'XX'}  {kind:11s} {scope:48s} {last}")
        if ok:
            done += 1
        else:
            fail += 1
    print(f"\n{'-' * 70}\n{ITEMS[0][0]} claims: {done} ok, {fail} failed (of {len(ITEMS)} items)")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())