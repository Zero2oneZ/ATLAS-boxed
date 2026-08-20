"""compute_router — droplet-as-router: capability registry, dispatch, circuit breakers."""
from .registry import Registry, init_db
from .router import Router
from .bundle_store import BundleStore

__all__ = ["Registry", "Router", "BundleStore", "init_db"]
