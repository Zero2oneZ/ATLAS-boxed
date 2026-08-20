# NIXI · Cross-Tab Context Mix & Synthesis
*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-26*

## Purpose

Blend **semantic context across multiple tabs** into a unified synthesis. When the user has 5 tabs open and asks "compare the insurance forms," `nixi_mix` retrieves relevant chunks from all tabs, ranks them, and assembles a cross-tab context block for the AI.

## Instruction set

### 1. Cross-tab query
```
CROSS_TAB_QUERY(text, opts) → {
  results: [
    { tab_id, url, title, chunk_type, text, score, spatial: {mouse_x, mouse_y} }
  ],
  synthesis: string   // qwen2.5:3b generated cross-tab summary
}
```
- Queries `nixstring_smart_browser` store across all tabs (no `tab_id` filter).
- Groups results by `tab_id` and `chunk_type`.
- Generates a synthesis that highlights similarities and contradictions.

### 2. Context assembly
```
ASSEMBLE_CONTEXT(query, results) → context_string
```
- Formats results as:
```
[Tab: <title> @ <url>]
<relevant chunk text>
---
[Tab: <title> @ <url>]
<relevant chunk text>
```
- Injected into Claude prompt as a `system` message or prepended to user message.

### 3. Mix modes
| Mode | Behavior |
|------|----------|
| `union` | Return all results, dedup by text hash |
| `intersection` | Only return chunks present in ≥2 tabs |
| `contrast` | Highlight differences between top-2 tab results |
| `summarize` | Generate a single paragraph synthesis, discard raw chunks |

### 4. Sandbox rules
- Cross-tab queries never expose cookies, auth tokens, or POST bodies.
- Only `chunk_type: 'html'`, `'link'`, and `'screenshot_desc'` are eligible for cross-tab mixing.
- `chunk_type: 'js'` and `'css'` are excluded by default (too noisy).

## Automation hooks

| Event | Action |
|-------|--------|
| User asks a question in chat | Detect if multi-tab → auto-inject CROSS_TAB_QUERY |
| Tab count > 3 | Pre-compute cross-tab synthesis every 60s in background |
| `nixi.div.diverged` | Re-run CROSS_TAB_QUERY for affected tab to refresh synthesis |

## Cross-links
- [[nixi_focus]] for per-tab attention anchors.
- [[nixi_instructions]] for cross-tab command replay (e.g. "fill this form on both pages").
- [[nixi_div]] for detecting when a tab's context has drifted out of the mix.

## Hash
- `NIXI.md` sha: *(computed at render time)*
- Render target: `BACKEND/db/nixstring/nixi_mix_synthesis.json`
