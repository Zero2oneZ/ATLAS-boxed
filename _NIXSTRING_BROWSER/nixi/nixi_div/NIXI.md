# NIXI · DOM Divergence & Sandbox Rebuild
*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-26*

## Purpose

Track **DOM divergence** — the delta between what was cached and what is currently rendered — and provide sandboxed reconstruction paths. When a page mutates (SPA navigation, dynamic content, A/B test), cached selectors and instruction graphs may become stale. `nixi_div` detects this and rebuilds.

## Instruction set

### 1. Snapshot signature
```
SNAPSHOT_SIG(tab_id) → {
  root_hash: sha256_of_textContent,
  heading_fingerprint: [h1_count, h2_count, ...],
  link_count: int,
  form_count: int,
  sig_ts: ms
}
```
- Captured after every `did-stop-loading` and every mutation batch (debounced 3s).
- Stored in `nixstring_smart_browser` store with `chunk_type: 'mutation'`.

### 2. Divergence detection
```
DETECT_DIV(tab_id, cached_sig, current_sig) → {
  diverged: bool,
  drift_score: float(0-1),
  likely_cause: 'navigation' | 'dynamic_content' | 'A/B' | 'user_mutation'
}
```
- `drift_score` = weighted Jaccard of heading fingerprint + link count delta.
- Threshold: `drift_score > 0.3` triggers a rebuild.

### 3. Sandbox rebuild
```
REBUILD(tab_id, old_graph, current_dom) → new_graph
```
- Re-anchors selectors using semantic similarity (vector match on `text_preview`).
- If re-anchoring fails, falls back to `atlas.verb('dom.query')` with fuzzy selectors.
- New graph is validated (`dry_run_first`) before replacing the cached graph.

### 4. Divergence history
- Every divergence event is logged as a `div` record in the smart browser store.
- History enables pattern detection: "this SPA always diverges at `/checkout` after 3s."

## Automation hooks

| Event | Action |
|-------|--------|
| Mutation batch received | Debounce 3s → SNAPSHOT_SIG → DETECT_DIV |
| `drift_score > 0.3` | Emit `nixi.div.diverged` → trigger REBUILD |
| Rebuild succeeds | Replace cached graph, emit `nixi.div.rebuilt` |
| Rebuild fails | Emit `nixi.div.failed` → fall back to manual user prompt |

## Rust runtime tags

The `nixstring_transformer` (Rust crate) emits structured tags that `nixi_div` tracks as divergence signals. These tags surface in the smart browser store as `chunk_type: 'rust_event'`.

| Tag | Payload | Meaning |
|-----|---------|---------|
| `rust.svg.generated` | `{path, bytes, cycle, phase}` | Transformer wrote a new `.svg` frame to disk. |
| `rust.cycle.complete` | `{cycle, phase, tab_count}` | One boolean-rotation cycle finished. |
| `rust.sandbox.opened` | `{tab_id}` | New sandbox tab opened. |
| `rust.sandbox.duplicated` | `{tab_id, source_tab}` | Tab duplicated from existing. |
| `rust.error.svg_write` | `{path, reason}` | Failed to write SVG to disk. |
| `rust.error.inject` | `{tab_id, reason}` | Failed to inject overlay (legacy path). |

### Divergence rule for Rust tags
- `rust.svg.generated` with `bytes == 0` → immediate `drift_score = 1.0` (empty frame).
- `rust.error.svg_write` → emit `nixi.div.rebuild` to regenerate from last known good.
- `rust.cycle.complete` with `tab_count == 0` → sandbox died; trigger full rebuild.

## Cross-links
- [[nixi_focus]] for the focus anchor that may have drifted.
- [[nixi_instructions]] for the instruction graphs that need re-anchoring.
- [[nixstring_smart_browser]] for the mutation stream + vector store.
- [[nixstring_transformer]] for the Rust crate that produces the tags above.

## Hash
- `NIXI.md` sha: *(computed at render time)*
- Render target: `BACKEND/db/nixstring/nixi_div_log.jsonl`
