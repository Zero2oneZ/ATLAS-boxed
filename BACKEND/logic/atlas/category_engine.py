"""
category_engine.py — Auto-categorization engine for ATLAS left rail.

Doctrine: The left rail should populate from live system state, not static config.
Categories derive from:
  1. Persona scopes (dev, ops, business, knowledge, root)
  2. WORKFLOW taxonomy (media, build, business, ops)
  3. Cold label slot activity (tools, workflow, rag, dcc, mcp)
  4. Recent stream activity (last N minutes)

Categories are computed on-the-fly; the dashboard fetches them every poll cycle.
"""
import json, time, sqlite3, os
from typing import List, Dict, Any

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
DB_PATH = f"{ATLAS}/stores/bot_memory.sqlite"

# ── Static taxonomy derived from personas + workflows ────────────────
SCOPE_TO_CAT = {
    "root":       {"id": "root",       "icon": "🎯", "label": "Root",       "order": 0},
    "dev":        {"id": "dev",        "icon": "🧠", "label": "Dev",        "order": 1},
    "ops":        {"id": "ops",        "icon": "🔧", "label": "Ops",        "order": 2},
    "business":   {"id": "business",   "icon": "🏢", "label": "Business",   "order": 3},
    "knowledge":  {"id": "knowledge",  "icon": "📚", "label": "Knowledge",  "order": 4},
}

SLOT_TO_CAT = {
    "tools":    {"id": "tools",    "icon": "🛠️", "label": "Tools",     "order": 5},
    "workflow": {"id": "workflow", "icon": "🔗", "label": "Chains",    "order": 6},
    "rag":      {"id": "rag",      "icon": "🔍", "label": "RAG",       "order": 7},
    "dcc":      {"id": "dcc",      "icon": "📡", "label": "DCC",       "order": 8},
    "mcp":      {"id": "mcp",      "icon": "🔌", "label": "MCP",       "order": 9},
}

WORKFLOW_CAT = {
    "archviz": {"id": "media", "icon": "🏠", "label": "Media", "order": 10},
    "video":   {"id": "media", "icon": "🏠", "label": "Media", "order": 10},
    "image":   {"id": "media", "icon": "🏠", "label": "Media", "order": 10},
    "3d":      {"id": "media", "icon": "🏠", "label": "Media", "order": 10},
    "insurance-intake": {"id": "business", "icon": "🏢", "label": "Business", "order": 3},
    "agency-quote":     {"id": "business", "icon": "🏢", "label": "Business", "order": 3},
}

class CategoryEngine:
    """Live category computer for the left rail."""

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path

    # ── Public API ───────────────────────────────────────────────────────
    def get_categories(self, active_only: bool = True,
                       lookback_s: float = 3600) -> List[Dict[str, Any]]:
        """
        Return the full category list for the left rail.
        If active_only=True, only show categories with recent activity.
        """
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        now = time.time()
        cutoff = now - lookback_s

        categories: Dict[str, Dict] = {}

        # 1. Scope-derived categories from personas
        rows = conn.execute(
            "SELECT DISTINCT scope FROM personas WHERE active=1"
        ).fetchall()
        for r in rows:
            scope = r["scope"]
            if scope in SCOPE_TO_CAT:
                cat_id = SCOPE_TO_CAT[scope]["id"]
                categories[cat_id] = {
                    **SCOPE_TO_CAT[scope],
                    "source": "persona_scope",
                    "count": 0,
                    "threads": [],
                    "recent_ts": 0,
                }

        # 2. Slot-derived categories from cold_labels activity
        rows = conn.execute("""
            SELECT slot, COUNT(*) as n, MAX(ts) as recent_ts
            FROM cold_labels WHERE ts > ?
            GROUP BY slot
        """, (cutoff,)).fetchall()
        for r in rows:
            slot = r["slot"]
            if slot in SLOT_TO_CAT:
                cat_id = SLOT_TO_CAT[slot]["id"]
                categories[cat_id] = {
                    **SLOT_TO_CAT[slot],
                    "source": "slot_activity",
                    "count": r["n"],
                    "threads": [],
                    "recent_ts": r["recent_ts"],
                }

        # 3. Thread membership by inferred category
        #    A thread gets its primary category from its most-used mask scope
        rows = conn.execute("""
            SELECT stream_id, bot_name, COUNT(*) as n
            FROM chat_turns WHERE ts > ? AND bot_name IS NOT NULL
            GROUP BY stream_id, bot_name
        """, (cutoff,)).fetchall()
        thread_masks: Dict[str, Dict[str, int]] = {}
        for r in rows:
            sid = r["stream_id"]
            bn = r["bot_name"] or "unknown"
            n = r["n"]
            if sid not in thread_masks:
                thread_masks[sid] = {}
            thread_masks[sid][bn] = thread_masks[sid].get(bn, 0) + n

        # Resolve mask → scope → category
        mask_scope = {}
        for r in conn.execute("SELECT mask, scope FROM personas WHERE active=1").fetchall():
            mask_scope[r["mask"]] = r["scope"]

        thread_cats: Dict[str, str] = {}
        for sid, masks in thread_masks.items():
            top_mask = max(masks.items(), key=lambda x: x[1])[0]
            scope = mask_scope.get(top_mask, "root")
            cat_id = SCOPE_TO_CAT.get(scope, SCOPE_TO_CAT["root"])["id"]
            thread_cats[sid] = cat_id
            if cat_id in categories:
                categories[cat_id]["threads"].append(sid)
                categories[cat_id]["count"] += sum(masks.values())

        # 4. Workflow-derived categories from stream content
        rows = conn.execute("""
            SELECT stream_id, content FROM chat_turns
            WHERE ts > ? AND role='user'
        """, (cutoff,)).fetchall()
        keyword_map = {
            "media": ["video", "image", "3d", "render", "scene", "flux", "photo", "picture"],
            "business": ["insurance", "quote", "customer", "billing", "invoice", "crm"],
            "ops": ["scan", "health", "check", "status", "stale", "domain"],
            "dev": ["code", "build", "deploy", "fix", "run", "write", "script"],
            "knowledge": ["summarize", "canon", "doc", "record", "note"],
        }
        for r in rows:
            sid, content = r["stream_id"], r["content"].lower()
            for cat_id, keywords in keyword_map.items():
                if any(k in content for k in keywords):
                    thread_cats[sid] = cat_id
                    if cat_id in categories:
                        if sid not in categories[cat_id]["threads"]:
                            categories[cat_id]["threads"].append(sid)
                            categories[cat_id]["count"] += 1
                    break

        conn.close()

        # 5. Always-on categories
        base = {
            "all": {"id": "all", "icon": "💬", "label": "All", "order": -1,
                    "source": "system", "count": len(thread_masks), "threads": list(thread_masks.keys()), "recent_ts": now},
            "recent": {"id": "recent", "icon": "🕐", "label": "Recent", "order": -2,
                       "source": "system", "count": len([s for s, ts in thread_masks.items()]), "threads": [], "recent_ts": now},
            "new": {"id": "new", "icon": "+", "label": "New", "order": 99,
                    "source": "system", "count": 0, "threads": [], "recent_ts": now},
        }
        # Populate recent threads (last 5 active)
        recent_sids = sorted(thread_masks.items(),
                            key=lambda x: sum(x[1].values()), reverse=True)[:5]
        base["recent"]["threads"] = [s[0] for s in recent_sids]
        base["recent"]["count"] = len(base["recent"]["threads"])

        # Merge
        for k, v in base.items():
            categories[k] = v

        # Filter active_only: keep categories with count > 0 or system ones
        if active_only:
            categories = {k: v for k, v in categories.items()
                          if v.get("count", 0) > 0 or v["source"] == "system"}

        # Sort by order
        return sorted(categories.values(), key=lambda x: x["order"])

    def get_threads(self, category_id: str, lookback_s: float = 3600) -> List[Dict]:
        """Return threads that belong to a given category."""
        cats = self.get_categories(active_only=False, lookback_s=lookback_s)
        for c in cats:
            if c["id"] == category_id:
                threads = []
                for sid in c.get("threads", [])[:20]:
                    threads.append({
                        "id": sid,
                        "title": sid,  # Could be enriched from first user msg
                        "category": category_id,
                    })
                return threads
        return []

    def categorize_stream(self, stream_id: str) -> List[str]:
        """Return all category IDs that apply to a specific stream."""
        cats = self.get_categories(active_only=False, lookback_s=86400 * 7)
        matched = []
        for c in cats:
            if stream_id in c.get("threads", []):
                matched.append(c["id"])
        return matched if matched else ["all"]
