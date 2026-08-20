"""socials_hub/campaigns.py — campaign CRUD + progress + agent trigger helpers.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import sys
from pathlib import Path

ATLAS = Path(__file__).resolve().parents[3]
if str(ATLAS / "BACKEND" / "logic" / "socials_hub") not in sys.path:
    sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "socials_hub"))

import social_store
import virality


def progress(user_id: str, campaign_id: str) -> dict:
    """Return target vs actual for a campaign."""
    campaigns = social_store.list_campaigns(user_id)
    campaign = next((c for c in campaigns if c["campaign_id"] == campaign_id), None)
    if not campaign:
        return {"ok": False, "error": "campaign not found"}

    target_metrics = campaign.get("target_metrics") or {}
    tags = campaign.get("tags") or []

    with social_store._conn() as db:
        db.row_factory = __import__('sqlite3').Row
        rows = db.execute(
            "SELECT * FROM social_posts WHERE account_id IN "
            "(SELECT account_id FROM social_accounts WHERE user_id=? AND status='active')",
            (user_id,),
        ).fetchall()
        posts = [dict(r) for r in rows]

    matching = []
    total_likes = total_comments = total_shares = total_views = 0
    for post in posts:
        hay = f"{post.get('subject','')} {post.get('body','')}".lower()
        if any(t.lower() in hay for t in tags):
            matching.append(post)
            total_likes += post.get("likes", 0) or 0
            total_comments += post.get("comments", 0) or 0
            total_shares += post.get("shares", 0) or 0
            total_views += post.get("views", 0) or 0

    actual = {
        "posts": len(matching),
        "likes": total_likes,
        "comments": total_comments,
        "shares": total_shares,
        "views": total_views,
        "engagement": total_likes + total_comments * 2 + total_shares * 3,
    }

    health = {}
    for key, target in target_metrics.items():
        val = actual.get(key, 0)
        health[key] = {
            "target": target,
            "actual": val,
            "percent": round((val / max(target, 1)) * 100, 1),
        }

    return {
        "ok": True,
        "campaign_id": campaign_id,
        "actual": actual,
        "health": health,
        "matching_posts": [p["post_id"] for p in matching],
    }


def refresh_campaign_score(user_id: str, campaign_id: str) -> dict:
    """Recompute virality + progress for a campaign."""
    score = virality.compute_campaign_score(user_id, campaign_id)
    prog = progress(user_id, campaign_id)
    return {
        "ok": True,
        "score": score,
        "progress": prog,
    }
