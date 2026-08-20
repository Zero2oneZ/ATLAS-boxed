"""socials_hub/feed_aggregator.py — normalize platform activity into social_feeds.

This is the ingestion throat for the live monitoring station. Platform connectors
emit their native activity shape; this module turns it into the common
social_feeds schema.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ATLAS = Path(__file__).resolve().parents[3]
if str(ATLAS / "BACKEND" / "logic" / "socials_hub") not in sys.path:
    sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "socials_hub"))

import social_store


# Engagement value weights for internal scoring.
ACTION_VALUE = {
    "like": 1,
    "comment": 2,
    "share": 3,
    "retweet": 3,
    "mention": 4,
    "follow": 2,
    "view": 0.1,
    "dm": 5,
}


def _now() -> int:
    return int(time.time())


def ingest(user_id: str, platform: str, raw_items: list[dict], account_id: str = None) -> dict:
    """Ingest a list of raw platform activity items into social_feeds.

    Each raw item may contain:
      platform_post_id, actor_handle, action, subject, body, url,
      media_urls, likes, comments, shares, views, posted_at
    """
    inserted = 0
    now = _now()
    for item in raw_items:
        action = (item.get("action") or "view").lower()
        value = ACTION_VALUE.get(action, 1.0)
        if "likes" in item and action == "like":
            value = float(item.get("likes", 1))
        if "shares" in item and action in ("share", "retweet"):
            value = float(item.get("shares", 1)) * 3
        if "comments" in item and action == "comment":
            value = float(item.get("comments", 1)) * 2

        posted_at = item.get("posted_at") or item.get("created_at") or now
        social_store.insert_feed_item(
            user_id=user_id,
            platform=platform,
            action=action,
            posted_at=int(posted_at),
            account_id=account_id,
            post_id=item.get("post_id"),
            actor_handle=item.get("actor_handle", ""),
            subject=item.get("subject", "")[:200],
            body=item.get("body", "")[:500],
            url=item.get("url", ""),
            media_urls=item.get("media_urls") or [],
            engagement_value=value,
        )
        inserted += 1
    return {"ok": True, "inserted": inserted}


def from_connector(user_id: str, account_id: str, platform: str, posts: list[dict], interactions: list[dict]) -> dict:
    """Convert connector output into feed items.

    posts = [{platform_post_id, subject, body, url, media_urls, likes, comments, shares, views, posted_at}]
    interactions = [{actor_handle, action, platform_post_id, body, url, posted_at}]
    """
    items = []
    for post in posts:
        items.append({
            "action": "post",
            "platform_post_id": post.get("platform_post_id"),
            "actor_handle": post.get("actor_handle", ""),
            "subject": post.get("subject", ""),
            "body": post.get("body", ""),
            "url": post.get("url", ""),
            "media_urls": post.get("media_urls") or [],
            "posted_at": post.get("posted_at"),
        })
        # Synthetic engagement events for metrics we have.
        for metric, action in (("likes", "like"), ("comments", "comment"), ("shares", "share"), ("views", "view")):
            val = post.get(metric)
            if val:
                items.append({
                    "action": action,
                    "platform_post_id": post.get("platform_post_id"),
                    "actor_handle": post.get("actor_handle", ""),
                    "subject": post.get("subject", ""),
                    "body": f"{metric}={val}",
                    "url": post.get("url", ""),
                    "posted_at": post.get("posted_at"),
                    metric: val,
                })
    for i in interactions:
        items.append(i)
    return ingest(user_id, platform, items, account_id=account_id)
