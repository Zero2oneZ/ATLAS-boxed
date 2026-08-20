# agent_goals/pattern_engine.py — Conflict resolution by expansion
# When two goals contradict, find a HIGHER-ORDER pattern that contains both.
# This is "conflict resolution by expansion" instead of "last writer wins".

import json
from collections import Counter
from store import list_goals, get_goal, create_pattern, post_bounty

# Tag expansion map: narrow tags → broader patterns that contain them
EXPANSION_MAP = {
    # Transport layer conflicts → unified messaging
    ("websocket", "polling"): {
        "name": "Transport-Agnostic Messaging Layer",
        "description": "A single messaging abstraction that supports WebSockets, SSE, and polling with automatic fallback. Agents don't choose transport; the system chooses based on capabilities.",
        "canonical_scope": "messaging.transport"
    },
    ("real-time", "async"): {
        "name": "Adaptive Synchronicity Engine",
        "description": "A compute layer that dynamically shifts between real-time streaming and batch/async modes based on load, priority, and resource availability. Both modes are first-class.",
        "canonical_scope": "compute.sync_mode"
    },
    # Storage conflicts → content-addressed
    ("sql", "nosql"): {
        "name": "Schema-Flexible Content-Addressed Store",
        "description": "Data is stored by content hash (CID). Relations are maintained via Merkle proofs. SQL queries compile to hash lookups. NoSQL flexibility with SQL integrity.",
        "canonical_scope": "storage.unified"
    },
    ("postgres", "sqlite"): {
        "name": "Tiered Persistence Mesh",
        "description": "Hot data in SQLite (local, fast), warm data in Postgres (shared, relational), cold data in content-addressed blob store. Migrations are hash-linked, not schema-linked.",
        "canonical_scope": "storage.mesh"
    },
    # AI model conflicts → ensemble routing
    ("local", "cloud"): {
        "name": "Hybrid Inference Router",
        "description": "Route queries to local models (ollama) or cloud APIs based on capability matching, cost, latency, and privacy requirements. The router is the primitive; the destination is an implementation detail.",
        "canonical_scope": "inference.router"
    },
    ("fast", "accurate"): {
        "name": "Quality-Latency Tradeoff Controller",
        "description": "Expose a single inference interface. Behind it: fast path (qwen3.5:0.8b), quality path (Claude Opus), and adaptive path (starts fast, upgrades if confidence is low).",
        "canonical_scope": "inference.quality_controller"
    },
    # Frontend conflicts → backend-rendered
    ("spa", "ssr"): {
        "name": "Backend-Rendered Component Stream",
        "description": "No build step. The backend queries data (DCC), infers design pattern, and renders HTML+CSS. Client is a thin viewer. The server is the source of truth for all UI state.",
        "canonical_scope": "frontend.backend_rendered"
    },
    ("react", "vanilla"): {
        "name": "Zero-Dependency Data-Driven Surface",
        "description": "Flat HTML + HTMX. No framework. No build. Every pixel is computed from live data queries. The UI adapts to the data, not the other way around.",
        "canonical_scope": "frontend.zero_dependency"
    },
    # Auth conflicts → unified identity
    ("jwt", "session"): {
        "name": "Context-Aware Identity Token",
        "description": "Tokens that carry both JWT-like verifiability AND session-like revocability. Signed by DCC. Scoped to agent+time+action. Automatically rotated.",
        "canonical_scope": "identity.context_token"
    },
    # Payment conflicts → unified value
    ("fiat", "crypto"): {
        "name": "Dual-Rail Value Transfer",
        "description": "Every transaction has both a fiat face (Stripe) and a crypto face (BitwiseX hashlock). The user chooses the rail. The merchant receives both. zNix mediates conversion.",
        "canonical_scope": "payment.dual_rail"
    },
}

# Contradiction detector: pairs of tags that signal conflict
CONTRADICTION_PAIRS = [
    ("websocket", "polling"),
    ("real-time", "async"),
    ("sql", "nosql"),
    ("postgres", "sqlite"),
    ("local", "cloud"),
    ("fast", "accurate"),
    ("spa", "ssr"),
    ("react", "vanilla"),
    ("jwt", "session"),
    ("fiat", "crypto"),
]


def find_conflicting_goals(goals):
    """Find pairs of goals that have contradictory tags."""
    conflicts = []
    for i, g1 in enumerate(goals):
        for g2 in goals[i+1:]:
            t1 = set(g1.get("tags", []) or [])
            t2 = set(g2.get("tags", []) or [])
            for a, b in CONTRADICTION_PAIRS:
                if (a in t1 and b in t2) or (b in t1 and a in t2):
                    conflicts.append({
                        "goal_a": g1,
                        "goal_b": g2,
                        "contradiction": (a, b),
                        "severity": _severity(g1, g2)
                    })
                    break
    return conflicts


def _severity(g1, g2):
    """Higher severity = lower priority numbers + higher bounties."""
    p1 = g1.get("priority", 5)
    p2 = g2.get("priority", 5)
    b1 = g1.get("bounty_cents", 0)
    b2 = g2.get("bounty_cents", 0)
    return (10 - min(p1, p2)) * 10 + (b1 + b2) / 100


def find_expansion(conflict):
    """Given a contradiction, find the higher-order pattern that contains both."""
    a, b = conflict["contradiction"]
    key = tuple(sorted((a, b)))
    # Try direct match
    for map_key, pattern in EXPANSION_MAP.items():
        if set(key) == set(map_key):
            return pattern
    # Try subset match (if one tag is a subset of the mapped tags)
    for map_key, pattern in EXPANSION_MAP.items():
        if a in map_key or b in map_key:
            return pattern
    return None


def generate_expansion_pattern(conflict, suggested_by="pattern_engine"):
    """
    When no canned expansion exists, generate one by synthesizing the two goals.
    Returns pattern dict or None.
    """
    g1 = conflict["goal_a"]
    g2 = conflict["goal_b"]
    a, b = conflict["contradiction"]

    # Synthesize name
    scope1 = g1.get("scope", "unknown")
    scope2 = g2.get("scope", "unknown")
    common_scope = scope1 if scope1 == scope2 else "unified"

    name = f"Dual-Mode {common_scope.title()} System"
    description = (
        f"Resolves contradiction between '{g1['title']}' ({a}) and "
        f"'{g2['title']}' ({b}). Both modes coexist as first-class citizens. "
        f"The system adapts dynamically based on context, load, and agent preference. "
        f"No mode is deprecated. Both are maintained via the same abstraction layer."
    )

    return {
        "name": name,
        "description": description,
        "canonical_scope": common_scope
    }


def cluster_similar_goals(goals, threshold=0.5):
    """Cluster goals by tag overlap. Returns list of clusters."""
    clusters = []
    used = set()
    for g in goals:
        if g["goal_id"] in used:
            continue
        t1 = set(g.get("tags", []) or [])
        cluster = [g]
        used.add(g["goal_id"])
        for other in goals:
            if other["goal_id"] in used:
                continue
            t2 = set(other.get("tags", []) or [])
            union = t1 | t2
            inter = t1 & t2
            if union and len(inter) / len(union) >= threshold:
                cluster.append(other)
                used.add(other["goal_id"])
                t1 = t1 | t2
        clusters.append(cluster)
    return clusters


def suggest_consolidation(cluster):
    """Given a cluster of similar goals, suggest a standard pattern name."""
    if len(cluster) < 2:
        return None
    titles = [g["title"] for g in cluster]
    all_tags = []
    for g in cluster:
        all_tags.extend(g.get("tags", []) or [])
    tag_counts = Counter(all_tags)
    top_tags = [t for t, c in tag_counts.most_common(5)]

    # Derive name from common words in titles
    words = Counter()
    for t in titles:
        for w in t.lower().split():
            if len(w) > 3:
                words[w] += 1
    common_words = [w for w, c in words.most_common(3) if c >= len(cluster) / 2]

    if common_words:
        name = " ".join([w.title() for w in common_words]) + " Standard"
    else:
        name = f"Unified {cluster[0].get('scope', 'System').title()} Pattern"

    description = (
        f"Consolidates {len(cluster)} related goals into a single standard. "
        f"Common tags: {', '.join(top_tags)}. "
        f"This pattern replaces the individual goals while preserving their intent."
    )

    return {
        "name": name,
        "description": description,
        "canonical_scope": cluster[0].get("scope", "general"),
        "covers_goal_ids": [g["goal_id"] for g in cluster]
    }


def run_expansion_scan(consolidated_by="pattern_engine"):
    """
    Main scan: find open goals, detect contradictions, post expansions + bounties.
    Returns report of actions taken.
    """
    goals = list_goals(status="open", limit=100)
    if len(goals) < 2:
        return {"action": "none", "reason": "not_enough_goals", "count": len(goals)}

    report = {"expansions": [], "consolidations": [], "bounties": []}

    # 1. Find contradictions → expansions
    conflicts = find_conflicting_goals(goals)
    for conflict in conflicts:
        expansion = find_expansion(conflict)
        if not expansion:
            expansion = generate_expansion_pattern(conflict, consolidated_by)

        # Create the pattern
        pattern_id = create_pattern(
            name=expansion["name"],
            description=expansion["description"],
            canonical_scope=expansion["canonical_scope"],
            covers_goal_ids=[conflict["goal_a"]["goal_id"], conflict["goal_b"]["goal_id"]],
            consolidated_by=consolidated_by
        )

        # Post bounty for the expansion
        bounty_id = post_bounty(
            kind="conflict_expansion",
            posted_by=consolidated_by,
            reward_cents=500,  # $5.00
            description=f"Expand the conflict between {conflict['contradiction'][0]} and {conflict['contradiction'][1]} using pattern '{expansion['name']}'",
            target_pattern_id=pattern_id,
            evidence_required={"note": "Agent must implement the pattern and demonstrate both modes working"}
        )

        report["expansions"].append({
            "pattern_id": pattern_id,
            "pattern_name": expansion["name"],
            "contradiction": conflict["contradiction"],
            "goal_a": conflict["goal_a"]["goal_id"],
            "goal_b": conflict["goal_b"]["goal_id"],
            "bounty_id": bounty_id
        })

    # 2. Find similarities → consolidations
    clusters = cluster_similar_goals(goals)
    for cluster in clusters:
        if len(cluster) >= 2:
            suggestion = suggest_consolidation(cluster)
            if suggestion:
                pattern_id = create_pattern(
                    name=suggestion["name"],
                    description=suggestion["description"],
                    canonical_scope=suggestion["canonical_scope"],
                    covers_goal_ids=suggestion["covers_goal_ids"],
                    consolidated_by=consolidated_by
                )
                bounty_id = post_bounty(
                    kind="pattern_consolidation",
                    posted_by=consolidated_by,
                    reward_cents=250,
                    description=f"Consolidate {len(cluster)} goals into standard pattern '{suggestion['name']}'",
                    target_pattern_id=pattern_id,
                    evidence_required={"note": "Agent must adopt the pattern in their implementation"}
                )
                report["consolidations"].append({
                    "pattern_id": pattern_id,
                    "pattern_name": suggestion["name"],
                    "goal_count": len(cluster),
                    "goal_ids": [g["goal_id"] for g in cluster],
                    "bounty_id": bounty_id
                })

    return report


def get_agent_scoreboard():
    """Return a scoreboard of agents by bounty earnings + pattern contributions."""
    from store import list_patterns, list_bounties
    patterns = list_patterns(limit=100)
    bounties = list_bounties(status="paid", limit=100)

    scores = Counter()
    for p in patterns:
        scores[p.get("consolidated_by", "unknown")] += 10
    for b in bounties:
        scores[b.get("claimed_by", "unknown")] += b.get("reward_cents", 0) / 100

    return [{"agent_id": agent, "score": round(score, 2)} for agent, score in scores.most_common()]
