# HUBS/nixstring · nixstring.com platform hub

*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-27*

**Read first:** `ATLAS/CLAUDE.md`, then this file.

## LAW 0 — Proxy-first tenant routing

> All nixstring.com traffic enters the droplet → Caddy → proxy_matrix →
> tenant backend. Tenants are resolved by Host header. Never by path alone.

## One sentence

**HUBS/nixstring is the universal nixstring.com tenant platform: apex +
per-tenant subdomains (`<tenant>.nixstring.com`), routed by Host header
through proxy_matrix to per-tenant backends, with a universal intake form
and a per-tenant webmail surface.**

## Tenant map

```
HUBS/nixstring/
├── web/             (apex landing + tenant site renderer — TODO)
├── intake/          (signup/intake forms — TODO)
├── webmail/         (per-tenant webmail shell — see BACKEND/api/nixstring_webmail)
├── assets/          (Pinterest/NounProject/char_desc client UI — TODO)
├── comms/           (mail + SMS + social surface — TODO)
├── storefront/      (shop, checkout, slug management — TODO)
├── logic/           → SOFT LINK → BACKEND/logic/nixstring (TODO)
└── db/              → SOFT LINK → BACKEND/db/nixstring (TODO)
```

## Annotation Lock-in (ATH-MaaS) — nixi_annotate

A first-class nixstring surface built on top of the existing
`_NIXSTRING_BROWSER/nixi/nixi_annotate/NIXI.md` doctrine. Notes written
in a LaTeX/notes doc **lock into** the targeted web element via
OvisOCR2-style element signatures, survive DOM drift via nixi_div,
and re-attach when the page mutates.

### Files

| Layer | Path |
|---|---|
| Chrome button | `_NIXSTRING_BROWSER/.nixstring_shell/chrome.html` (`data-shelf="nixi_annotate"`) |
| SHELF_PATHS | `_NIXSTRING_BROWSER/.nixstring_shell/basement/tabs.js` |
| HTML mount | `FRONTEND/web/nixi_annotate.html` |
| Figma source | `FRONTEND/design_loop/latex_editor/` (dropped from `/home/tom/Datasets/3d/LaTeX Code Editor UI (Community)`) |
| Doctrine | `_NIXSTRING_BROWSER/nixi/nixi_annotate/NIXI.md` |
| HTTP server | `BACKEND/api/nixi_annotate/server.py` (port 7840) |
| Store | `BACKEND/logic/nixi_annotate/annotate_store.py` → `stores/nixi_annotate.sqlite` |
| Signature | `BACKEND/logic/athmaas/{signature,attach,rehydrate}.py` |
| PDF | `BACKEND/logic/pdf_forms/{extract_lines,spawn_intake}.py` |
| Seeder | `bin/nixstring_annotate_seed` |
| Registry | `BACKEND/registry/proxy_matrix_registry.json` (`nixi_annotate` entry, paths `/latex /nixi_annotate /api/annotate /api/pdf_forms`) |

### 5W labels (DCC kinds)

| Kind | Source |
|---|---|
| `page_signature` | element sign via Ollama VLM |
| `annotation` | note attached to signature |
| `lock_in_rehydrated` | re-attached on drifted page |
| `pdf_form_extracted` | PyMuPDF extraction done |
| `domain_add_request` | user requested new allowlist domain |
| `state` (with `what=pdf_form_spawn_stubbed_until_port_7831_live`) | intake spawn fell through to stub |

### Domain allowlist (built-in)

```
ALLOWED = [
  /^https?:\/\/([\w-]+\.)?nixstring\.com/,
  /^https?:\/\/([\w-]+\.)?3xonnel\.com/,
  /^https?:\/\/([\w-]+\.)?lennoxrisk\.com/,
  /^https?:\/\/([\w-]+\.)?homerender3d\.com/,
  /^https?:\/\/([\w-]+\.)?github\.io/,
  /^https?:\/\/localhost(:\d+)?\//,
  /^https?:\/\/127\.0\.0\.1(:\d+)?\//,
]
```

User-added domains are NOT immediately accepted — they emit a DCC
`kind=domain_add_request` claim and require review (`status='approved'`)
before they're added to the in-page `ALLOWED` list.

### Local LLM (free-local default)

ATH-MaaS uses local Ollama:
- **`qwen3-vl:2b`** (1.9 GB) — VLM, visual element signatures
- **`glm-ocr:latest`** (2.2 GB) — dedicated OCR, PDF text

### Out-of-scope / deferred

- `nixstring_intake :7831` is not yet built (MEGA-PLAN §4 Checkpoint 2).
  Until then, `pdf_forms/spawn_intake.py` emits a `kind=state` claim with
  `what=pdf_form_spawn_stubbed_until_port_7831_live` and persists the
  extracted fields with `source='stubbed'`.
- Multi-tab annotation graph (`nixi_mix` integration) — TODO.
- Note playback via `nixi_instructions` — TODO.

## How to run

```bash
# 1. Seed sample data (3 sigs + 3 annots + 2 PDF fields → 12 DCC claims)
bin/nixstring_annotate_seed

# 2. Start the HTTP server
nohup /data/Projects/ATLAS/.venv/bin/python3 \
  /data/Projects/ATLAS/BACKEND/api/nixi_annotate/server.py &
# listening on 127.0.0.1:7840

# 3. Open in the browser shell
./launch shell
# click the 📝 button in the top-shelf system row
```

## Hash chain
- `canary_nixi_annotate.md` status: **ACTIVE**
- Next review: when pdf_forms gets a non-stub spawn (nixstring_intake :7831 ships)