# CAGE × TAU — the hybrid harness
*2026-08-19 · the synthesis: take the best of claude-cage, keep tau's accessible chat, decentralize what must be decentralized*

> Tom: "take whats the best and update, but there is much useful stuff here —
> keep the tau chat accessibility, the stuff that need to be really
> decentralized — the claude-code chats do weird shit, deep and hidden, crappy."

---

## The thesis

**claude-cage is a great sandbox wrapped around a bad agent format. tau is a
great agent format with no sandbox. The hybrid takes the cage's walls and tau's
soul.**

Claude Code's session model is the thing Tom is rejecting: transcripts as
deep-nested JSONL in `~/.claude/projects/<hash>/`, hidden, unqueryable, keyed
by an opaque path hash — "weird, deep, hidden, crappy." tau's sessions are
append-only JSONL you can read, branch, fold, and chain. **The chat layer
switches to tau. The sandbox layer stays cage.**

## What we take from the cage (the best)

| piece | why it's the best |
|---|---|
| **8-layer sandbox** (seccomp/AppArmor/cap-drop/read-only/iptables/limits) | real, verified, agent-agnostic. tau gets the walls for free |
| **PTC engine** (Intent→Triage→Plan→Review→Execute→Verify→Integrate→Ship) | orchestration brain, agent-agnostic, risk-gated approvals in Python before any binary runs |
| **35-agent tree + crate graph** (blast radius, build order, departments→captains) | the org chart IS the build system IS the docs graph |
| **supervision** (labels, idle reap, stats, MongoDB logging, session lifecycle) | container-level, never reads the agent's stream |
| **cage-web dashboard** (axum+HTMX) | the ops surface |
| **docs circle** (hash-tracked staleness, bidirectional doc graph) | living docs — the "updates itself as people build" pattern |

## What tau brings (the soul)

| piece | why it beats CC |
|---|---|
| **append-only JSONL sessions** (`~/.tau/sessions/`) | readable, branchable, foldable — the chat is a chain |
| **provider-neutral** | ollama/kimi/local — the sovereign-stack direction, not Anthropic-locked |
| **session branching** (parent_id tree) | fork/resume for free; CC transcripts never offered it |
| **"events are the contract"** | one typed stream feeds TUI/RPC/extensions/persistence |
| **compaction as replay-time fold** | the raw record is immortal, context compacts without rewriting |
| **the gate philosophy matches** | tau's tools + our token_gate: model output is untrusted, confirmed before it acts |

## What gets decentralized (the "really decentralized" list)

From Tom: the stuff that *needs* to be decentralized — not the sandbox (that's
local by definition), but the coordination and the record:

| layer | centralized (bad) | decentralized (the hybrid) |
|---|---|---|
| **chat sessions** | CC's hidden local JSONL | tau JSONL **+ chained into the genesis lanes** — sessions become chain links, portable across the user's devices |
| **the work record** | MongoDB on one host | the chain + DCC — claims/proofs replicated, no single store |
| **agent identity** | a container label | the genesis chain — each agent/session links to a lane |
| **compute** | the cage's local containers | the droplet router — jobs fan out to client GPUs |
| **coordination** | the PTC tree on one box | DCC claims — many clients, many agents, one append-only board |

The sandbox stays local (it must — it's the wall around a process). The
*record* and the *coordination* decentralize.

## The hybrid architecture

```
┌─ the cage's WALLS (8-layer Docker sandbox — unchanged) ─────────────┐
│                                                                    │
│   tau terminal (the agent)                                         │
│   ├─ append-only JSONL sessions  → chained into the genesis lane   │
│   ├─ provider-neutral (ollama local / kimi cloud / frontier)       │
│   └─ tools pass token_gate before they act                         │
│                                                                    │
│   PTC engine (orchestration) → spawns tau via a --print shim       │
│   supervision (container-level, agent-agnostic)                    │
└────────────────────────────────────────────────────────────────────┘
         │ genesis-chain proofs
         ▼
   droplet = router + ledger (no secrets, no sessions, no keys)
         │
   DCC = the shared coordination board (append-only claims)
```

## The one thing we deliberately drop

The `.claude/` plugin layer (slash commands, hooks, subagents, output-styles,
CLAUDE.md auto-load). tau can't run it, and it was already latent (no
settings.json registered the hooks). The *content* worth keeping (the slash
commands' actual operations) re-implements as tau middleware or shell verbs —
not the dispatch format.

## Build order

1. **the `--print` shim** (ptc/executor.py:310) — the one programmatic contract
2. tau Dockerfile (pip install, python-slim base) + state volume → `~/.tau/sessions`
3. AppArmor exec whitelist + egress policy (the provider-hosts decision)
4. tau sessions → genesis lane links (the chat-as-chain wire)
5. PTC traces + tau sessions → DCC claims (the decentralized record)

*Sources: CAGE_TAU_SWAP_DEEPDIVE_2026-08-19.md (the verdict), the tau deep scan
(3 reports), GENESIS_CHAIN_PROTOCOL_2026-08-19.md (the chain).*
