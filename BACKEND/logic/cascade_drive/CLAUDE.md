# cascade_drive — Deep-Level Drive Organization System

## One sentence

A cascading multi-agent local inference drive where the big model (qwen3.5:27b) plans,
the mid model (llama3:latest) routes/validates, and the tiny model (qwen3.5:0.8b) acts —
all cached content-addressed and emitted as a .bb program chain.

## Tiers

| Tier | Model | Role | Cache key |
|------|-------|------|-----------|
| planner | qwen3.5:27b | Decompose prompt → structured instruction array (.bb plan) | `plan:<recipe_cid>` |
| router | llama3:latest | Validate plan coherence, pick actor model per step | `route:<plan_cid>` |
| actor | qwen3.5:0.8b | Execute one instruction step, emit artifact | `act:<step_recipe_cid>` |

## Drive layout (stores/cascade_drive/)

```
stores/cascade_drive/
├── inbox.jsonl      # raw tasks queued for cascade
├── plan/            # planner output .json per task
├── act/             # actor output .json per step
├── chain.jsonl      # append-only .bb program tokens
└── state.jsonl      # task state machine log
```

## State machine

```
pending → planning → planned → routing → routed → acting → done
   |          |         |         |        |         |      |
   +----------+---------+---------+--------+---------+------+
   | (any → error on exception, logged to chain as <%9>)
```

## Rules

- Every inference call routes through `ai_cache.cached()` (events.sqlite:recipes).
- Every task posts a DCC `intent` claim on its scope before planning.
- The chain is append-only; `#> ` closes each block.
- Planner emits `#[bb_node]` `#[bb_elem]` attrs via bb-emit.
- No external packages. stdlib + urllib only.
