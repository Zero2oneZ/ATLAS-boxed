# NIXI · Focus Reconstruction
*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-26*

## Purpose

Reconstruct the user's **focused attention** inside a single tab. This is not eye-tracking; it is a semantic reconstruction of what the user is currently attending to based on mouse position, scroll depth, click history, and visible element signatures.

## Instruction set

### 1. Capture focus anchor
```
FOCUS_ANCHOR(tab_id) → {
  element: { tag, id, class, xpath, rect },
  text_preview: string(200),
  viewport_pct: { x, y },
  scroll_depth: px,
  ts: ms
}
```
- Recorded on every significant mouse stop (>500ms hover) or click.
- Cached for 5 minutes; overwritten by newer anchors.

### 2. Reconstruct focus context
```
RECONSTRUCT_FOCUS(tab_id, anchor) → {
  surrounding_chunks: [],       // from nixstring_smart_browser vector store
  semantic_summary: string,      // qwen2.5:3b generated
  suggested_next_action: string    // based on element type
}
```
- Queries the smart browser's vector store for chunks near `anchor.rect`.
- Generates a summary that can be injected into Claude prompts.

### 3. Sandbox rules
- Focus data never leaves the device.
- Anchors are keyed by `session_cid + tab_id`; no cross-session persistence.
- Sensitive inputs (`input[type="password"]`, `[autocomplete]`) are redacted before caching.

## Automation hooks

| Event | Action | Cached? |
|-------|--------|---------|
| mousestop >500ms | Capture FOCUS_ANCHOR | yes (5min TTL) |
| click | Update anchor + trigger RECONSTRUCT | yes |
| scroll | Debounce 1s → update scroll_depth | no (live only) |
| tab.activate | Inject last anchor into Claude context | no (runtime) |

## Cross-links
- [[nixi_instructions]] for command sequences that can be triggered from focus.
- [[nixi_div]] when the focused element mutates and needs divergence tracking.
- [[nixstring_smart_browser]] for the vector store + mouse tracker.

## Hash
- `NIXI.md` sha: *(computed at render time)*
- Render target: `BACKEND/db/nixstring/nixi_focus_graph.json`
