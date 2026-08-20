# NIXI · Instruction Caching & Replay
*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-26*

## Purpose

Cache **reconstructable command sequences** as portable instruction graphs. Any action that can be described in a `NIXI.md` can be cached, sandboxed, and replayed across tabs or sessions without re-deriving the logic.

## Instruction set

### 1. Instruction graph format
```json
{
  "graph_id": "uuid",
  "source_nixi": "nixi_instructions",
  "instructions": [
    { "id": 1, "verb": "dom.query", "args": { "selector": "..." }, "deps": [] },
    { "id": 2, "verb": "inject.button", "args": { "anchor_selector": "...", "label": "..." }, "deps": [1] },
    { "id": 3, "verb": "rewrite.text", "args": { "selector": "...", "text": "..." }, "deps": [1] }
  ],
  "sandbox": {
    "origin_whitelist": ["*.nixstring.com"],
    "max_runtime_ms": 5000,
    "dry_run_first": true
  }
}
```

### 2. Cache policy
- **Hot cache:** In-memory Map keyed by `graph_id` (survives tab switches, cleared on shell restart).
- **Warm cache:** JSONL on disk at `<userData>/nixi/instructions_cache.jsonl`.
- **Cold source:** This `NIXI.md` file — re-parsed on server restart.

### 3. Replay modes
| Mode | Behavior |
|------|----------|
| `exact` | Replay against identical DOM (xpath match required) |
| `fuzzy` | Replay against semantic similar elements (vector match) |
| `adaptive` | Re-derive selectors using current page context |

### 4. Sandboxing
- Every replay runs inside `nixstring_smart_browser` bridge IPC.
- Network requests from replayed scripts are intercepted (`net.js` rules).
- If `dry_run_first` is true, the graph executes in a CDP `Runtime.evaluate` with no side effects, then confirms before applying.

## Automation hooks

| Trigger | Action |
|---------|--------|
| User types `!replay <graph_id>` in chat | Validate → execute in active tab |
| Page matches `origin_whitelist` | Auto-suggest applicable cached graphs |
| Graph fails at step N | Emit `nixi.instruction.partial` → allow resume from N |

## Cross-links
- [[nixi_focus]] for deriving the initial anchor before replay.
- [[nixi_div]] for detecting when a replay target has diverged from the cached graph.
- [[nixi_mix]] for merging multiple instruction graphs across tabs.

## Hash
- `NIXI.md` sha: *(computed at render time)*
- Render target: `BACKEND/db/nixstring/nixi_instructions_cache.jsonl`
