"""bb_state_chain — canonical .bb state machine for codebase governance."""
from .store import StateChainStore, get_store

__all__ = ["StateChainStore", "get_store"]
