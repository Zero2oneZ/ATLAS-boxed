"""agent_chain — ASCII heartbeat + inline IDE chain engine.

Core symbols (meaning fixed; names configurable):
  -<>      heartbeat / one loop completed
  <# ... #>  open inline IDE/RAG block
  <@>      collapsed IDE block
  <|>      halt / conflict detected
  [>}      bang — reset agent chain back to glyph, then resume

Persistence: stores/agent_chain_log.jsonl
"""
from .engine import (
    AgentChain,
    ChainStore,
    SymbolConfig,
    launch_agent,
    heartbeat,
    block_open,
    block_close,
    bang,
    halt,
    query_block,
    get_state,
)

__all__ = [
    "AgentChain",
    "ChainStore",
    "SymbolConfig",
    "launch_agent",
    "heartbeat",
    "block_open",
    "block_close",
    "bang",
    "halt",
    "query_block",
    "get_state",
]
