"""cursor_lens — AI-powered pointer looking glass.

Hover. Pause. The cursor becomes a lens.  A full-screen canvas overlay turns the
mouse into a **contextual action DAG**: target element + gesture + case context
→ prerealized valid actions → wheel-cycles them → confirm executes via
`token_gate`.
"""

from .lens import see, confirm, shoot
from .history import recent, clusters, by_tag
from .overlay import menu_spec, box_from_drag, region_for_box, latest_box, overlay_state
from .ingest import ingest, command, latest_ingest
from .dag import (
    prerealize, prerealize_level2, prerealize_pullback, is_pullback,
    default_edge, build_payload, EDGE_REGISTRY, LEVEL2_REGISTRY, PULLBACK_REGISTRY,
)
from .primitives import search, search_images, search_icons, search_fonts, search_local_media, build_css_dict

__all__ = [
    "see", "confirm", "shoot", "recent", "clusters", "by_tag",
    "menu_spec", "box_from_drag", "region_for_box", "latest_box", "overlay_state",
    "ingest", "command", "latest_ingest",
    "prerealize", "prerealize_level2", "prerealize_pullback", "is_pullback",
    "default_edge", "build_payload", "EDGE_REGISTRY", "LEVEL2_REGISTRY", "PULLBACK_REGISTRY",
    "search", "search_images", "search_icons", "search_fonts", "search_local_media", "build_css_dict",
]
