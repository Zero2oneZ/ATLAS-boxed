"""socials_hub/virality.py — compute virality scores for accounts, posts, campaigns.

Virality is a composite 0-100 score blending reach, engagement, velocity,
cross-platform presence, and internal nixstring activity.  All inputs come from
social_store tables so the engine stays local and fast.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

ATLAS = Path(__file__).resolve().parents[3]

sys_path_hack = [str(ATLAS / "BACKEND" / "logic" / "socials_hub")]
for p in sys_path_hack:
    if p not in __import__('sys').path:
        __import__('sys').path.insert(0, p)

import social_store


# Component weights — tuned to reward momentum + cross-platform signal.
WEIGHTS = {
    "reach_rate": 0.15,
    "engagement_rate": 0.30,
    "velocity_1h": 0.20,
    "velocity_24h": 0.15,
    "cross_platform_signal": 0.10,
    "internal_signal": 0.10,
}


def _now() -> int:
    return int(time.time())


def _metric_series(account_id: str, metric_name: str, hours: int = 24) -> list[tuple[float, int]]:
    """Return (value, recorded_at) tuples for the last N hours."""
    cutoff = _now() - hours * 3600
    with social_store._conn() as db:
        rows = db.execute(
            "SELECT metric_value, recorded_at FROM social_metrics "
            "WHERE account_id=? AND metric_name=? AND recorded_at>? "
            "ORDER BY recorded_at ASC",
            (account_id, metric_name, cutoff),
        ).fetchall()
    return rows


def _velocity(account_id: str, metric_name: str, window_hours: int) -> float:
    """Normalized velocity: (latest - oldest) / max(oldest, 1)."""
    series = _metric_series(account_id, metric_name, window_hours)
    if len(series) < 2:
        return 0.0
    oldest = max(series[0][0], 1.0)
    latest = series[-1][0]
    return (latest - oldest) / oldest


def _platform_count(user_id: str) -> int:
    with social_store._conn() as db:
        row = db.execute(
            "SELECT COUNT(DISTINCT platform) FROM social_accounts WHERE user_id=? AND status='active'",
            (user_id,),
        ).fetchone()
    return row[0] if row else 0


def _feed_stats(user_id: str, hours: int = 24) -> dict:
    """Aggregate internal feed activity per account in the last N hours."""
    cutoff = _now() - hours * 3600
    with social_store._conn() as db:
        rows = db.execute(
            "SELECT account_id, action, COUNT(*) as cnt FROM social_feeds "
            "WHERE user_id=? AND fetched_at>? GROUP BY account_id, action",
            (user_id, cutoff),
        ).fetchall()
    out: dict[str, dict[str, int]] = {}
    for account_id, action, cnt in rows:
        out.setdefault(account_id, {})[action] = cnt
    return out


def compute_account_score(user_id: str, account_id: str) -> dict:
    """Compute a full virality score for one linked account."""
    accounts = social_store.list_accounts(user_id)
    account = next((a for a in accounts if a["account_id"] == account_id), None)
    if not account:
        return {"ok": False, "error": "account not found"}

    platform = account["platform"]
    follower_count = max(account.get("follower_count", 0) or 0, 1)
    post_count = max(account.get("post_count", 0) or 0, 1)
    engagement_rate = account.get("engagement_rate", 0) or 0

    reach_rate = min(post_count / max(follower_count, 1), 1.0) * 100

    vel_1h = _velocity(account_id, "follower_count", 1)
    vel_24h = _velocity(account_id, "follower_count", 24)

    platforms = _platform_count(user_id)
    cross_platform_signal = min(platforms / 5.0, 1.0) * 100

    feed_stats = _feed_stats(user_id, 24).get(account_id, {})
    internal_signal = min(
        (feed_stats.get("share", 0) * 3 +
         feed_stats.get("comment", 0) * 2 +
         feed_stats.get("like", 0) * 1 +
         feed_stats.get("mention", 0) * 4) / 20.0,
        1.0,
    ) * 100

    engagement_rate_scaled = min(engagement_rate * 10, 100)  # 10% = 100 pts

    components = {
        "reach_rate": reach_rate,
        "engagement_rate": engagement_rate_scaled,
        "velocity_1h": min(vel_1h * 100, 100),
        "velocity_24h": min(vel_24h * 100, 100),
        "cross_platform_signal": cross_platform_signal,
        "internal_signal": internal_signal,
    }

    score = sum(components[k] * WEIGHTS[k] for k in components)
    score_id = social_store.upsert_virality(
        user_id=user_id,
        platform=platform,
        virality=score,
        account_id=account_id,
        components=components,
    )

    return {
        "ok": True,
        "score_id": score_id,
        "account_id": account_id,
        "platform": platform,
        "virality": round(score, 2),
        "components": components,
    }


def compute_user_scores(user_id: str) -> list[dict]:
    """Compute virality for all of a user's active accounts."""
    accounts = social_store.list_accounts(user_id)
    results = []
    for account in accounts:
        r = compute_account_score(user_id, account["account_id"])
        if r.get("ok"):
            results.append(r)
    return results


def compute_post_score(user_id: str, post_id: str, platform: str = None) -> dict:
    """Compute virality for a single post from feed + cached post data."""
    with social_store._conn() as db:
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT * FROM social_posts WHERE post_id=?", (post_id,)
        ).fetchone()
    if not row:
        return {"ok": False, "error": "post not found"}
    post = dict(row)
    account_id = post["account_id"]

    views = max(post.get("views", 0) or 1, 1)
    likes = post.get("likes", 0) or 0
    comments = post.get("comments", 0) or 0
    shares = post.get("shares", 0) or 0

    engagement_rate = min(((likes + comments * 2 + shares * 3) / views) * 10, 100)
    reach_rate = min(views / max(100, 1), 1.0) * 100

    # Velocity from feed activity on this post.
    cutoff = _now() - 24 * 3600
    with social_store._conn() as db:
        feed_counts = db.execute(
            "SELECT action, COUNT(*) FROM social_feeds WHERE post_id=? AND fetched_at>? GROUP BY action",
            (post_id, cutoff),
        ).fetchall()
    feed_map = {a: c for a, c in feed_counts}
    internal_signal = min(
        (feed_map.get("share", 0) * 5 +
         feed_map.get("comment", 0) * 3 +
         feed_map.get("like", 0) * 1) / 15.0,
        1.0,
    ) * 100

    components = {
        "reach_rate": reach_rate,
        "engagement_rate": engagement_rate,
        "velocity_1h": 0.0,
        "velocity_24h": internal_signal,  # proxy
        "cross_platform_signal": min(_platform_count(user_id) / 5.0, 1.0) * 100,
        "internal_signal": internal_signal,
    }
    score = sum(components[k] * WEIGHTS[k] for k in components)

    score_id = social_store.upsert_virality(
        user_id=user_id,
        platform=platform or post.get("platform", ""),
        virality=score,
        post_id=post_id,
        account_id=account_id,
        components=components,
    )

    return {
        "ok": True,
        "score_id": score_id,
        "post_id": post_id,
        "account_id": account_id,
        "virality": round(score, 2),
        "components": components,
    }


def compute_campaign_score(user_id: str, campaign_id: str) -> dict:
    """Aggregate virality across campaign posts + accounts."""
    campaigns = social_store.list_campaigns(user_id)
    campaign = next((c for c in campaigns if c["campaign_id"] == campaign_id), None)
    if not campaign:
        return {"ok": False, "error": "campaign not found"}

    platforms = campaign.get("platforms") or []
    tags = campaign.get("tags") or []

    with social_store._conn() as db:
        db.row_factory = sqlite3.Row
        # Find posts whose subject/body match any campaign tag.
        rows = db.execute(
            "SELECT * FROM social_posts WHERE account_id IN "
            "(SELECT account_id FROM social_accounts WHERE user_id=? AND status='active')",
            (user_id,),
        ).fetchall()
        posts = [dict(r) for r in rows]

    matching = []
    for post in posts:
        hay = f"{post.get('subject','')} {post.get('body','')}".lower()
        if any(t.lower() in hay for t in tags):
            matching.append(post)

    if not matching:
        # No matching posts yet — still create a low campaign score.
        score_id = social_store.upsert_virality(
            user_id=user_id, platform=",".join(platforms) or "multi",
            virality=0.0, campaign_id=campaign_id,
            components={k: 0.0 for k in WEIGHTS},
        )
        return {"ok": True, "score_id": score_id, "campaign_id": campaign_id, "virality": 0.0}

    scores = []
    for post in matching:
        r = compute_post_score(user_id, post["post_id"], post.get("platform"))
        if r.get("ok"):
            scores.append(r["virality"])

    avg_score = sum(scores) / len(scores)
    # Boost for number of posts participating.
    participation_bonus = min(len(matching) / 5.0, 1.0) * 10
    final = min(avg_score + participation_bonus, 100)

    components = {
        "reach_rate": 0.0,
        "engagement_rate": final,
        "velocity_1h": 0.0,
        "velocity_24h": 0.0,
        "cross_platform_signal": min(_platform_count(user_id) / 5.0, 1.0) * 100,
        "internal_signal": final,
    }

    score_id = social_store.upsert_virality(
        user_id=user_id, platform=",".join(platforms) or "multi",
        virality=final, campaign_id=campaign_id,
        components=components,
    )
    social_store.update_campaign_status(campaign_id, user_id, "active", score_id=score_id)

    return {
        "ok": True,
        "score_id": score_id,
        "campaign_id": campaign_id,
        "virality": round(final, 2),
        "posts_matched": len(matching),
        "components": components,
    }
