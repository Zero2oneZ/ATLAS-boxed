# Nixi — Cached Sandboxed Browser Reconstruction Layer
*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-26*

> **For Claude:** Nixi is the instruction-cache layer for browser automation. Every `nixi_*` folder carries a `NIXI.md` — these are server-rendered, cached, and sandboxed. When confused, return here.

---

## One sentence

**Nixi caches reconstructable browser instructions as `.md` files that the server renders into live automation sequences.**

---

## Root layout

| Path | What | Navigate with |
|------|------|---------------|
| `CLAUDE.md` | **This file.** | `cat Nixi/CLAUDE.md` |
| `.claude/CLAUDE.md` | Proxy to all `nixi_*/NIXI.md` | `cat Nixi/.claude/CLAUDE.md` |
| `nixi_focus/` | Single-tab focus + attention reconstruction | `cat Nixi/nixi_focus/NIXI.md` |
| `nixi_instructions/` | Command sequences + replay automation | `cat Nixi/nixi_instructions/NIXI.md` |
| `nixi_div/` | DOM divergence tracking + sandbox rebuild | `cat Nixi/nixi_div/NIXI.md` |
| `nixi_mix/` | Cross-tab context blending + synthesis | `cat Nixi/nixi_mix/NIXI.md` |
| `nixi_annotate/` | Annotation lock-in (ATH-MaaS) — notes bind to element signatures | `cat Nixi/nixi_annotate/NIXI.md` |

**Rule:** Every `nixi_*` folder must contain exactly one `NIXI.md`. The server watches these files and re-renders automation graphs on change.

---

## How to extend

1. **New nixi domain** → Add `nixi_<name>/` with `NIXI.md`
2. **Server render** → Backend reads `NIXI.md` → emits `.bb` → browser ingests
3. **Cache invalidation** → Touch `NIXI.md` → server rebuilds → sandbox reloads

## New domains (added 2026-07-27)

- **`nixi_annotate/`** — Annotation Lock-in (ATH-MaaS). Notes written in a
  LaTeX/notes doc bind to OvisOCR2-style element signatures on a targeted
  web page; re-attaches when the page mutates via `nixi_div` drift detection.
  Wired through `BACKEND/api/nixi_annotate/server.py` (:7840) +
  `BACKEND/logic/athmaas/` (sign/attach/rehydrate) +
  `BACKEND/logic/pdf_forms/` (extract/spawn). Storage in
  `stores/nixi_annotate.sqlite`. Chrome tab: `data-shelf="nixi_annotate"`
  in `chrome.html` system-button row.

## Hash chain
- `canary_nixi.md` status: **ACTIVE**
- Next review: when new `nixi_*` folder is added
