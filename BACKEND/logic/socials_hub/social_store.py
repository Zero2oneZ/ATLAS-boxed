"""socials_hub/social_store.py — Social account linking + metrics cache + automation state.

Every user's social presence across platforms. Mirrors the agnostic design of
settings_store: the platform list is in service_registry, and this module stores
the user's account connections + cached analytics.

Tables:
  - social_accounts      — user's linked accounts per platform
  - social_metrics       — time-series cache of followers, posts, engagement
  - social_posts         — cached recent posts per account
  - automation_rules     — scheduled post/monitor/like rules (node-graph state)

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path

DB_DIR = Path("/data/Projects/ATLAS/stores/nixstring_identity")
DB_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DB_DIR / "socials_hub.sqlite"


def _conn():
    return sqlite3.connect(str(DB_PATH))


def _migrate_v2(db):
    """Add live connector columns if missing (safe for existing DBs)."""
    cols = {r[1] for r in db.execute("PRAGMA table_info(social_accounts)").fetchall()}
    new_cols = {
        "live_access_token_ref": "TEXT",
        "cookie_jar_ref": "TEXT",
        "platform_user_id": "TEXT",
        "is_bot": "INTEGER DEFAULT 0",
        "bot_config": "TEXT",
        "web_url": "TEXT",
        "us_id": "TEXT",
    }
    for col, dtype in new_cols.items():
        if col not in cols:
            db.execute(f"ALTER TABLE social_accounts ADD COLUMN {col} {dtype}")
    db.commit()




def _migrate_v4(db):
    """Clan messaging (2026-08-18) — channels + DMs. Membership rides
    user_relations (kind='clan_member'); messages live here."""
    db.execute("""CREATE TABLE IF NOT EXISTS clan_messages (
        message_id   TEXT PRIMARY KEY,
        clan_id      TEXT,
        user_id      TEXT NOT NULL,
        channel      TEXT DEFAULT 'general',
        body         TEXT NOT NULL,
        recipient_id TEXT,                -- set for DMs (clan_id NULL then)
        created_at   INTEGER
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_cm_clan ON clan_messages(clan_id, channel, created_at)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_cm_dm ON clan_messages(recipient_id, created_at)")
    db.commit()

def _migrate_v3(db):
    """Users directory + relations (2026-08-18) — the social graph layer.

    The directory is a PROJECTION of the identity server (:7827) users table,
    synced via /api/socials/users/sync on register/profile change. Identity
    stays the auth source of truth; the directory is the social face.
    """
    db.execute("""CREATE TABLE IF NOT EXISTS users_directory (
        user_id      TEXT PRIMARY KEY,
        username     TEXT UNIQUE,
        display_name TEXT,
        bio          TEXT,
        avatar_url   TEXT,
        virality     INTEGER DEFAULT 0,
        last_seen    INTEGER,
        synced_at    INTEGER
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS user_relations (
        id          TEXT PRIMARY KEY,
        follower_id TEXT NOT NULL,
        followee_id TEXT NOT NULL,
        kind        TEXT DEFAULT 'follow',   -- follow | clan_member | block
        clan_id     TEXT,
        created_at  INTEGER,
        UNIQUE(follower_id, followee_id, kind, clan_id)
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_rel_follower ON user_relations(follower_id)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_rel_followee ON user_relations(followee_id)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_rel_clan ON user_relations(clan_id)")
    db.commit()


def _ensure_schema():
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS social_accounts (
            account_id   TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            platform     TEXT NOT NULL,      -- twitch | discord | tiktok | youtube | instagram | telegram | facebook | twitter | twilio | snapchat | nixstring
            handle       TEXT NOT NULL,      -- @username
            profile_url  TEXT,
            avatar_url   TEXT,
            follower_count INTEGER DEFAULT 0,
            following_count INTEGER DEFAULT 0,
            post_count   INTEGER DEFAULT 0,
            last_post_id TEXT,
            last_post_subject TEXT,
            last_post_at INTEGER,
            engagement_rate REAL DEFAULT 0,  -- 0-1
            exposure_score REAL DEFAULT 0,   -- computed composite
            status       TEXT DEFAULT 'active', -- active | error | paused
            connected_at INTEGER,
            fetched_at   INTEGER             -- when metrics were last refreshed
        );
        CREATE INDEX IF NOT EXISTS idx_sa_user ON social_accounts(user_id);
        CREATE INDEX IF NOT EXISTS idx_sa_platform ON social_accounts(platform);

        CREATE TABLE IF NOT EXISTS social_metrics (
            metric_id    TEXT PRIMARY KEY,
            account_id   TEXT NOT NULL,
            metric_name  TEXT NOT NULL,       -- followers | posts | engagement | impressions
            metric_value REAL DEFAULT 0,
            recorded_at  INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_sm_account ON social_metrics(account_id);

        CREATE TABLE IF NOT EXISTS social_posts (
            post_id      TEXT PRIMARY KEY,
            account_id   TEXT NOT NULL,
            platform_post_id TEXT,           -- native platform ID
            subject      TEXT,               -- title / caption / topic
            body         TEXT,
            media_urls   TEXT,               -- JSON array
            likes        INTEGER DEFAULT 0,
            comments     INTEGER DEFAULT 0,
            shares       INTEGER DEFAULT 0,
            views        INTEGER DEFAULT 0,
            posted_at    INTEGER,
            fetched_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_sp_account ON social_posts(account_id);
        """
        )
        _migrate_v2(db)
        _migrate_v3(db)
        _migrate_v4(db)
        _migrate_v5(db)
        _migrate_v6(db)
        _migrate_v7(db)
        db.executescript(
            """
        CREATE TABLE IF NOT EXISTS automation_rules (
            rule_id      TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            name         TEXT NOT NULL,
            platform     TEXT,               -- NULL = multi-platform
            action       TEXT NOT NULL,      -- post | monitor | like | comment | dm | agent_launch
            schedule_json TEXT,              -- {type: cron|interval|once, spec: "..."}
            template_json TEXT,              -- {subject, body, media_urls}
            condition_json TEXT,             -- {hashtag, account, keyword, threshold, metric}
            status       TEXT DEFAULT 'draft', -- draft | active | paused | completed
            last_run_at  INTEGER,
            next_run_at  INTEGER,
            run_count    INTEGER DEFAULT 0,
            created_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_ar_user ON automation_rules(user_id);

        -- Virality score: computed composite per account/post/campaign.
        CREATE TABLE IF NOT EXISTS virality_scores (
            score_id     TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            account_id   TEXT,
            post_id      TEXT,
            campaign_id  TEXT,
            platform     TEXT,
            virality     REAL DEFAULT 0,    -- 0-100 composite
            reach_rate   REAL DEFAULT 0,
            engagement_rate REAL DEFAULT 0,
            velocity_1h  REAL DEFAULT 0,
            velocity_24h REAL DEFAULT 0,
            cross_platform_signal REAL DEFAULT 0,
            internal_signal REAL DEFAULT 0,
            computed_at  INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_vs_user ON virality_scores(user_id);
        CREATE INDEX IF NOT EXISTS idx_vs_account ON virality_scores(account_id);
        CREATE INDEX IF NOT EXISTS idx_vs_post ON virality_scores(post_id);
        CREATE INDEX IF NOT EXISTS idx_vs_computed ON virality_scores(computed_at);

        -- Live feed items: raw social activity normalized.
        CREATE TABLE IF NOT EXISTS social_feeds (
            feed_id      TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            account_id   TEXT,
            platform     TEXT,
            post_id      TEXT,
            actor_handle TEXT,
            action       TEXT,              -- like | comment | share | mention | follow | view
            subject      TEXT,
            body         TEXT,
            url          TEXT,
            media_urls   TEXT,              -- JSON array
            engagement_value REAL DEFAULT 1,
            posted_at    INTEGER,
            fetched_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_sf_user ON social_feeds(user_id);
        CREATE INDEX IF NOT EXISTS idx_sf_account ON social_feeds(account_id);
        CREATE INDEX IF NOT EXISTS idx_sf_post ON social_feeds(post_id);
        CREATE INDEX IF NOT EXISTS idx_sf_posted ON social_feeds(posted_at);

        -- Campaigns: coordinated posting/monitoring with targets.
        CREATE TABLE IF NOT EXISTS campaigns (
            campaign_id  TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            name         TEXT NOT NULL,
            goal         TEXT,              -- awareness | signups | sales | team_build | virality
            platforms    TEXT,              -- JSON array
            tags         TEXT,              -- JSON array of hashtags/keywords
            target_metrics TEXT,            -- JSON {followers: N, impressions: N, engagement: N}
            start_at     INTEGER,
            end_at       INTEGER,
            status       TEXT DEFAULT 'draft', -- draft | active | paused | completed
            score_id     TEXT,
            created_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_campaigns_user ON campaigns(user_id);
        CREATE INDEX IF NOT EXISTS idx_campaigns_status ON campaigns(status);

        -- Agent launches triggered by social events/rules.
        CREATE TABLE IF NOT EXISTS agent_launches (
            launch_id    TEXT PRIMARY KEY,
            user_id      TEXT NOT NULL,
            account_id   TEXT,
            post_id      TEXT,
            campaign_id  TEXT,
            rule_id      TEXT,
            trigger_event TEXT,             -- virality_spike | threshold | schedule | webhook | manual
            agent_task   TEXT,
            agent_id     TEXT,
            status       TEXT DEFAULT 'pending', -- pending | running | completed | failed
            result_json  TEXT,
            launched_at  INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_al_user ON agent_launches(user_id);
        CREATE INDEX IF NOT EXISTS idx_al_event ON agent_launches(trigger_event);
        """)
        db.commit()


# ── Social Accounts ─────────────────────────────────────────────────────────

def add_account(user_id: str, platform: str, handle: str, **kwargs) -> str:
    _ensure_schema()
    # Column count fixed 2026-08-03: 18 placeholders for 18 columns.
    account_id = f"sa-{platform}-{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    defaults = dict(
        profile_url="", avatar_url="", follower_count=0, following_count=0,
        post_count=0, last_post_id="", last_post_subject="", last_post_at=None,
        engagement_rate=0, exposure_score=0, status="active", fetched_at=None,
        live_access_token_ref=None, cookie_jar_ref=None, platform_user_id="",
        is_bot=0, bot_config=None, web_url="", us_id=None,
    )
    defaults.update(kwargs)
    with _conn() as db:
        db.execute("""
            INSERT INTO social_accounts
            (account_id, user_id, platform, handle, profile_url, avatar_url, follower_count,
             following_count, post_count, last_post_id, last_post_subject, last_post_at,
             engagement_rate, exposure_score, status, connected_at, fetched_at,
             live_access_token_ref, cookie_jar_ref, platform_user_id, is_bot, bot_config, web_url, us_id)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (account_id, user_id, platform, handle,
              defaults["profile_url"], defaults["avatar_url"], defaults["follower_count"],
              defaults["following_count"], defaults["post_count"], defaults["last_post_id"],
              defaults["last_post_subject"], defaults["last_post_at"],
              defaults["engagement_rate"], defaults["exposure_score"], defaults["status"],
              now, defaults["fetched_at"],
              defaults["live_access_token_ref"], defaults["cookie_jar_ref"],
              defaults["platform_user_id"], defaults["is_bot"], defaults["bot_config"],
              defaults["web_url"], defaults["us_id"]))
        db.commit()
    return account_id


def list_accounts(user_id: str, platform: str | None = None) -> list[dict]:
    _ensure_schema()
    clauses, params = ["user_id=?"], [user_id]
    if platform:
        clauses.append("platform=?")
        params.append(platform)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM social_accounts WHERE {' AND '.join(clauses)} AND status='active' ORDER BY platform, handle",
            params
        ).fetchall()
        return [dict(r) for r in rows]


def update_metrics(account_id: str, **kwargs) -> dict:
    _ensure_schema()
    allowed = ["follower_count", "following_count", "post_count", "last_post_id",
               "last_post_subject", "last_post_at", "engagement_rate", "exposure_score", "fetched_at"]
    updates = {k: v for k, v in kwargs.items() if k in allowed}
    if not updates:
        return {"ok": False, "error": "no valid fields"}
    updates["fetched_at"] = int(time.time())
    sets = ", ".join(f"{k}=?" for k in updates)
    vals = list(updates.values()) + [account_id]
    with _conn() as db:
        db.execute(f"UPDATE social_accounts SET {sets} WHERE account_id=?", vals)
        db.commit()
    return {"ok": True, "updated": list(updates.keys())}


def remove_account(account_id: str, user_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        r = db.execute("SELECT user_id FROM social_accounts WHERE account_id=?", (account_id,)).fetchone()
        if not r or r[0] != user_id:
            return {"ok": False, "error": "not authorized"}
        db.execute("DELETE FROM social_accounts WHERE account_id=?", (account_id,))
        db.execute("DELETE FROM social_posts WHERE account_id=?", (account_id,))
        db.commit()
    return {"ok": True}


def update_account_metrics(account_id: str, user_id: str, metrics: dict) -> dict:
    _ensure_schema()
    with _conn() as db:
        r = db.execute("SELECT user_id FROM social_accounts WHERE account_id=?", (account_id,)).fetchone()
        if not r or r[0] != user_id:
            return {"ok": False, "error": "not authorized"}
        # Build dynamic update
        fields = []
        values = []
        for col in ("follower_count", "post_count", "engagement_rate"):
            if col in metrics and metrics[col] is not None:
                fields.append(f"{col} = ?")
                values.append(metrics[col])
        if not fields:
            return {"ok": False, "error": "no metrics provided"}
        fields.append("updated_at = ?")
        values.append(int(time.time()))
        values.append(account_id)
        sql = f"UPDATE social_accounts SET {', '.join(fields)} WHERE account_id = ?"
        db.execute(sql, tuple(values))
        db.commit()
    return {"ok": True}


# ── Social Posts Cache ─────────────────────────────────────────────────────

def cache_post(account_id: str, platform_post_id: str, subject: str = "", body: str = "",
                 media_urls: list = None, likes: int = 0, comments: int = 0,
                 shares: int = 0, views: int = 0, posted_at: int = None) -> str:
    _ensure_schema()
    post_id = f"sp-{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO social_posts (post_id, account_id, platform_post_id, subject, body, media_urls,
                                      likes, comments, shares, views, posted_at, fetched_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """, (post_id, account_id, platform_post_id, subject, body,
              json.dumps(media_urls or []), likes, comments, shares, views,
              posted_at or now, now))
        db.commit()
    return post_id


def list_posts(account_id: str, limit: int = 10) -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT * FROM social_posts WHERE account_id=? ORDER BY posted_at DESC LIMIT ?",
            (account_id, limit)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("media_urls") and isinstance(d["media_urls"], str):
                try:
                    d["media_urls"] = json.loads(d["media_urls"])
                except Exception:
                    d["media_urls"] = []
            out.append(d)
        return out


# ── Automation Rules ──────────────────────────────────────────────────────

def create_rule(user_id: str, name: str, action: str, platform: str = None,
                schedule: dict = None, template: dict = None, condition: dict = None) -> str:
    _ensure_schema()
    rule_id = f"rule-{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO automation_rules (rule_id, user_id, name, platform, action, schedule_json,
                                          template_json, condition_json, status, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
        """, (rule_id, user_id, name, platform, action,
              json.dumps(schedule or {}), json.dumps(template or {}),
              json.dumps(condition or {}), "draft", now))
        db.commit()
    return rule_id


def list_rules(user_id: str, status: str | None = None) -> list[dict]:
    _ensure_schema()
    clauses, params = ["user_id=?"], [user_id]
    if status:
        clauses.append("status=?")
        params.append(status)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM automation_rules WHERE {' AND '.join(clauses)} ORDER BY created_at DESC",
            params
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for k in ("schedule_json", "template_json", "condition_json"):
                if d.get(k) and isinstance(d[k], str):
                    try:
                        d[k.replace("_json", "")] = json.loads(d[k])
                    except Exception:
                        pass
                    del d[k]
            out.append(d)
        return out


def update_rule_status(rule_id: str, user_id: str, status: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        r = db.execute("SELECT user_id FROM automation_rules WHERE rule_id=?", (rule_id,)).fetchone()
        if not r or r[0] != user_id:
            return {"ok": False, "error": "not authorized"}
        db.execute("UPDATE automation_rules SET status=? WHERE rule_id=?", (status, rule_id))
        db.commit()
    return {"ok": True}


# ── Dashboard ─────────────────────────────────────────────────────────────

def get_social_dashboard(user_id: str) -> dict:
    """Aggregate stats for the socials tab."""
    _ensure_schema()
    accounts = list_accounts(user_id)
    total_followers = sum(a.get("follower_count", 0) or 0 for a in accounts)
    total_posts = sum(a.get("post_count", 0) or 0 for a in accounts)
    avg_engagement = sum(a.get("engagement_rate", 0) or 0 for a in accounts) / max(len(accounts), 1)
    total_exposure = sum(a.get("exposure_score", 0) or 0 for a in accounts)
    rules = list_rules(user_id)
    feed = list_feed(user_id, limit=20)
    virality = list_virality(user_id, limit=12)
    campaigns = list_campaigns(user_id)
    launches = list_agent_launches(user_id, limit=10)
    return {
        "ok": True,
        "user_id": user_id,
        "accounts_connected": len(accounts),
        "total_followers": total_followers,
        "total_posts": total_posts,
        "avg_engagement_rate": round(avg_engagement, 4),
        "total_exposure_score": round(total_exposure, 2),
        "automation_rules": len(rules),
        "accounts": accounts,
        "rules": rules,
        "feed": feed,
        "virality": virality,
        "campaigns": campaigns,
        "agent_launches": launches,
    }


# ── Virality Scores ───────────────────────────────────────────────────────

def upsert_virality(user_id: str, platform: str, virality: float,
                    account_id: str = None, post_id: str = None,
                    campaign_id: str = None, components: dict = None) -> str:
    _ensure_schema()
    score_id = f"vs-{uuid.uuid4().hex[:10]}"
    comp = components or {}
    now = int(time.time())
    with _conn() as db:
        # Delete prior score for same scope so only latest remains.
        clauses, params = ["user_id=?"], [user_id]
        if account_id:
            clauses.append("account_id=?"); params.append(account_id)
        if post_id:
            clauses.append("post_id=?"); params.append(post_id)
        if campaign_id:
            clauses.append("campaign_id=?"); params.append(campaign_id)
        if not (account_id or post_id or campaign_id):
            return score_id
        db.execute(f"DELETE FROM virality_scores WHERE {' AND '.join(clauses)}", params)
        db.execute("""
            INSERT INTO virality_scores (score_id, user_id, account_id, post_id, campaign_id, platform,
                                         virality, reach_rate, engagement_rate, velocity_1h, velocity_24h,
                                         cross_platform_signal, internal_signal, computed_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (score_id, user_id, account_id, post_id, campaign_id, platform,
              round(virality, 2),
              round(comp.get("reach_rate", 0), 4),
              round(comp.get("engagement_rate", 0), 4),
              round(comp.get("velocity_1h", 0), 4),
              round(comp.get("velocity_24h", 0), 4),
              round(comp.get("cross_platform_signal", 0), 4),
              round(comp.get("internal_signal", 0), 4),
              now))
        db.commit()
    return score_id


def list_virality(user_id: str, account_id: str = None, limit: int = 20) -> list[dict]:
    _ensure_schema()
    clauses, params = ["user_id=?"], [user_id]
    if account_id:
        clauses.append("account_id=?"); params.append(account_id)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM virality_scores WHERE {' AND '.join(clauses)} ORDER BY virality DESC, computed_at DESC LIMIT ?",
            params + [limit]
        ).fetchall()
        return [dict(r) for r in rows]


# ── Social Notifications (AI Power Mouse Floater) ───────────────────────────

def upsert_notification(user_id: str, platform: str, title: str, body: str,
                        url: str = "", tab_id: str = "", account_id: str = None,
                        source: str = "browser_tab") -> str:
    """Insert a new notification; dedupe by (user_id, tab_id, url, body hash) per hour."""
    _ensure_schema()
    now = int(time.time())
    body_hash = hashlib.sha256(f"{platform}:{url}:{body}".encode()).hexdigest()[:16]
    notification_id = f"sn-{platform}-{body_hash}-{now}"
    with _conn() as db:
        # One unread notification per (url, body) per hour keeps the floater from
        # spamming the same item on every scrape pass.
        hour_ago = now - 3600
        existing = db.execute(
            "SELECT notification_id FROM social_notifications WHERE user_id=? AND url=? AND body=? AND read=0 AND created_at>?",
            (user_id, url, body, hour_ago)
        ).fetchone()
        if existing:
            return existing[0]
        db.execute("""
            INSERT INTO social_notifications
            (notification_id, user_id, platform, account_id, title, body, url, tab_id, source, read, created_at, fetched_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """, (notification_id, user_id, platform, account_id, title, body, url, tab_id, source, 0, now, now))
        db.commit()
    return notification_id


def list_social_notifications(user_id: str, unread_only: bool = False, limit: int = 50) -> list[dict]:
    _ensure_schema()
    clauses, params = ["user_id=?"], [user_id]
    if unread_only:
        clauses.append("read=0")
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM social_notifications WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?",
            params + [limit]
        ).fetchall()
        return [dict(r) for r in rows]


def mark_social_notification_read(notification_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        db.execute("UPDATE social_notifications SET read=1 WHERE notification_id=?", (notification_id,))
        db.commit()
    return {"ok": True}


# ── Live Feed ───────────────────────────────────────────────────────────────

def insert_feed_item(user_id: str, platform: str, action: str, posted_at: int,
                     account_id: str = None, post_id: str = None,
                     actor_handle: str = "", subject: str = "", body: str = "",
                     url: str = "", media_urls: list = None,
                     engagement_value: float = 1.0) -> str:
    _ensure_schema()
    feed_id = f"sf-{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO social_feeds (feed_id, user_id, account_id, platform, post_id, actor_handle,
                                      action, subject, body, url, media_urls, engagement_value,
                                      posted_at, fetched_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (feed_id, user_id, account_id, platform, post_id, actor_handle,
              action, subject, body[:500], url, json.dumps(media_urls or []),
              engagement_value, posted_at or now, now))
        db.commit()
    return feed_id


def list_feed(user_id: str, account_id: str = None, limit: int = 50) -> list[dict]:
    _ensure_schema()
    clauses, params = ["user_id=?"], [user_id]
    if account_id:
        clauses.append("account_id=?"); params.append(account_id)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM social_feeds WHERE {' AND '.join(clauses)} ORDER BY posted_at DESC LIMIT ?",
            params + [limit]
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("media_urls") and isinstance(d["media_urls"], str):
                try:
                    d["media_urls"] = json.loads(d["media_urls"])
                except Exception:
                    d["media_urls"] = []
            out.append(d)
        return out


# ── Campaigns ───────────────────────────────────────────────────────────────

def create_campaign(user_id: str, name: str, goal: str = "awareness",
                    platforms: list = None, tags: list = None,
                    target_metrics: dict = None, start_at: int = None,
                    end_at: int = None) -> str:
    _ensure_schema()
    campaign_id = f"camp-{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO campaigns (campaign_id, user_id, name, goal, platforms, tags, target_metrics,
                                   start_at, end_at, status, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, (campaign_id, user_id, name, goal,
              json.dumps(platforms or []), json.dumps(tags or []),
              json.dumps(target_metrics or {}), start_at, end_at, "draft", now))
        db.commit()
    return campaign_id


def list_campaigns(user_id: str, status: str | None = None) -> list[dict]:
    _ensure_schema()
    clauses, params = ["user_id=?"], [user_id]
    if status:
        clauses.append("status=?"); params.append(status)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM campaigns WHERE {' AND '.join(clauses)} ORDER BY created_at DESC",
            params
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for k in ("platforms", "tags", "target_metrics"):
                if d.get(k) and isinstance(d[k], str):
                    try:
                        d[k] = json.loads(d[k])
                    except Exception:
                        d[k] = []
            out.append(d)
        return out


def update_campaign_status(campaign_id: str, user_id: str, status: str,
                           score_id: str = None) -> dict:
    _ensure_schema()
    with _conn() as db:
        r = db.execute("SELECT user_id FROM campaigns WHERE campaign_id=?", (campaign_id,)).fetchone()
        if not r or r[0] != user_id:
            return {"ok": False, "error": "not authorized"}
        if score_id:
            db.execute("UPDATE campaigns SET status=?, score_id=? WHERE campaign_id=?",
                       (status, score_id, campaign_id))
        else:
            db.execute("UPDATE campaigns SET status=? WHERE campaign_id=?", (status, campaign_id))
        db.commit()
    return {"ok": True}


# ── Agent Launches ──────────────────────────────────────────────────────────

def log_agent_launch(user_id: str, agent_task: str, account_id: str = None,
                     post_id: str = None, campaign_id: str = None,
                     rule_id: str = None, trigger_event: str = "manual",
                     agent_id: str = None, status: str = "pending",
                     result: dict = None) -> str:
    _ensure_schema()
    launch_id = f"al-{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO agent_launches (launch_id, user_id, account_id, post_id, campaign_id, rule_id,
                                        trigger_event, agent_task, agent_id, status, result_json, launched_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """, (launch_id, user_id, account_id, post_id, campaign_id, rule_id,
              trigger_event, agent_task, agent_id, status,
              json.dumps(result or {}), now))
        db.commit()
    return launch_id


def update_agent_launch(launch_id: str, status: str, result: dict = None) -> dict:
    _ensure_schema()
    with _conn() as db:
        sets = ["status=?"]; vals = [status]
        if result is not None:
            sets.append("result_json=?"); vals.append(json.dumps(result))
        vals.append(launch_id)
        db.execute(f"UPDATE agent_launches SET {', '.join(sets)} WHERE launch_id=?", vals)
        db.commit()
    return {"ok": True}


def list_agent_launches(user_id: str, limit: int = 20) -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT * FROM agent_launches WHERE user_id=? ORDER BY launched_at DESC LIMIT ?",
            (user_id, limit)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("result_json") and isinstance(d["result_json"], str):
                try:
                    d["result"] = json.loads(d["result_json"])
                except Exception:
                    d["result"] = {}
                del d["result_json"]
            out.append(d)
        return out


# ── Users Directory + Relations (2026-08-18) ────────────────────────────────
# The social graph layer: a projection of identity (:7827) users, synced on
# register/profile change via /api/socials/users/sync.

def upsert_user(user_id: str, username: str | None = None, display_name: str | None = None,
                bio: str | None = None, avatar_url: str | None = None) -> dict:
    _ensure_schema()
    now = int(time.time())
    with _conn() as db:
        db.execute("""INSERT INTO users_directory (user_id, username, display_name, bio, avatar_url, last_seen, synced_at)
                      VALUES (?,?,?,?,?,?,?)
                      ON CONFLICT(user_id) DO UPDATE SET
                        username=COALESCE(excluded.username, username),
                        display_name=COALESCE(excluded.display_name, display_name),
                        bio=COALESCE(excluded.bio, bio),
                        avatar_url=COALESCE(excluded.avatar_url, avatar_url),
                        last_seen=excluded.last_seen, synced_at=excluded.synced_at""",
                   (user_id, username, display_name, bio, avatar_url, now, now))
        db.commit()
    return {"ok": True, "user_id": user_id}


def get_user(user_id: str) -> dict | None:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM users_directory WHERE user_id=?", (user_id,)).fetchone()
        return dict(r) if r else None


def list_users(q: str | None = None, limit: int = 50) -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        if q:
            like = f"%{q}%"
            rows = db.execute(
                "SELECT * FROM users_directory WHERE username LIKE ? OR display_name LIKE ? "
                "ORDER BY virality DESC, last_seen DESC LIMIT ?", (like, like, limit)).fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM users_directory ORDER BY virality DESC, last_seen DESC LIMIT ?",
                (limit,)).fetchall()
        return [dict(r) for r in rows]


def add_relation(follower_id: str, followee_id: str, kind: str = "follow",
                 clan_id: str | None = None) -> dict:
    _ensure_schema()
    rid = f"rel-{uuid.uuid4().hex[:10]}"
    with _conn() as db:
        db.execute("""INSERT INTO user_relations (id, follower_id, followee_id, kind, clan_id, created_at)
                      VALUES (?,?,?,?,?,?)
                      ON CONFLICT(follower_id, followee_id, kind, clan_id) DO NOTHING""",
                   (rid, follower_id, followee_id, kind, clan_id, int(time.time())))
        db.commit()
    return {"ok": True, "id": rid}


def remove_relation(follower_id: str, followee_id: str, kind: str = "follow",
                    clan_id: str | None = None) -> dict:
    _ensure_schema()
    with _conn() as db:
        db.execute("""DELETE FROM user_relations
                      WHERE follower_id=? AND followee_id=? AND kind=?
                      AND (clan_id IS ? OR clan_id=?)""",
                   (follower_id, followee_id, kind, clan_id, clan_id))
        db.commit()
    return {"ok": True}


def list_relations(user_id: str, direction: str = "following") -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        if direction == "followers":
            rows = db.execute(
                "SELECT r.*, u.username, u.display_name, u.avatar_url FROM user_relations r "
                "LEFT JOIN users_directory u ON u.user_id = r.follower_id "
                "WHERE r.followee_id=? ORDER BY r.created_at DESC", (user_id,)).fetchall()
        else:
            rows = db.execute(
                "SELECT r.*, u.username, u.display_name, u.avatar_url FROM user_relations r "
                "LEFT JOIN users_directory u ON u.user_id = r.followee_id "
                "WHERE r.follower_id=? ORDER BY r.created_at DESC", (user_id,)).fetchall()
        return [dict(r) for r in rows]


# ── Clan messaging (2026-08-18) ─────────────────────────────────────────────

def post_message(user_id, body, clan_id=None, channel="general", recipient_id=None):
    _ensure_schema()
    body = (body or "").strip()
    if not body:
        return {"ok": False, "error": "body required"}
    if not clan_id and not recipient_id:
        return {"ok": False, "error": "clan_id or recipient_id required"}
    mid = "msg-" + uuid.uuid4().hex[:10]
    with _conn() as db:
        db.execute("""INSERT INTO clan_messages (message_id, clan_id, user_id, channel, body, recipient_id, created_at)
                      VALUES (?,?,?,?,?,?,?)""",
                   (mid, clan_id, user_id, channel or "general", body, recipient_id, int(time.time())))
        db.commit()
    return {"ok": True, "message_id": mid}


def list_messages(clan_id, channel="general", limit=60):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""SELECT m.*, u.username, u.display_name, u.avatar_url FROM clan_messages m
                             LEFT JOIN users_directory u ON u.user_id = m.user_id
                             WHERE m.clan_id=? AND m.channel=? ORDER BY m.created_at DESC LIMIT ?""",
                          (clan_id, channel or "general", limit)).fetchall()
        return [dict(r) for r in rows][::-1]


def list_dm(me, other, limit=60):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""SELECT m.*, u.username, u.display_name, u.avatar_url FROM clan_messages m
                             LEFT JOIN users_directory u ON u.user_id = m.user_id
                             WHERE (m.user_id=? AND m.recipient_id=?) OR (m.user_id=? AND m.recipient_id=?)
                             ORDER BY m.created_at DESC LIMIT ?""",
                          (me, other, other, me, limit)).fetchall()
        return [dict(r) for r in rows][::-1]


def list_dm_threads(me):
    """One row per DM counterpart, latest first."""
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""SELECT m.*, u.username, u.display_name, u.avatar_url FROM clan_messages m
                             LEFT JOIN users_directory u
                               ON u.user_id = CASE WHEN m.user_id=? THEN m.recipient_id ELSE m.user_id END
                             WHERE m.recipient_id IS NOT NULL AND (m.user_id=? OR m.recipient_id=?)
                             ORDER BY m.created_at DESC""", (me, me, me)).fetchall()
        seen, out = set(), []
        for r in rows:
            d = dict(r)
            other = d["recipient_id"] if d["user_id"] == me else d["user_id"]
            if other in seen:
                continue
            seen.add(other)
            d["with"] = other
            out.append(d)
        return out


# ── Creator Hub Schema Extensions (2026-08-19) ────────────────────────────────

def _migrate_v5(db):
    """Creator Hub — subscription tiers, tips, stories, livestreams, notifications, comments.
    Also extend social_posts with tier_id and scope for content gating."""
    # Extend social_posts with gating columns
    cols = {r[1] for r in db.execute("PRAGMA table_info(social_posts)").fetchall()}
    for col, dtype in (("tier_id", "TEXT"), ("scope", "INTEGER DEFAULT 2")):
        if col not in cols:
            db.execute(f"ALTER TABLE social_posts ADD COLUMN {col} {dtype}")

    db.execute("""CREATE TABLE IF NOT EXISTS subscription_tiers (
        tier_id      TEXT PRIMARY KEY,
        creator_id   TEXT NOT NULL,
        name         TEXT NOT NULL,
        price        REAL DEFAULT 0,
        currency     TEXT DEFAULT 'USD',
        perks_json   TEXT,
        scope        INTEGER DEFAULT 1,  -- 0=private,1=shared,2=public
        created_at   INTEGER
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_tiers_creator ON subscription_tiers(creator_id)")

    db.execute("""CREATE TABLE IF NOT EXISTS subscriptions (
        sub_id       TEXT PRIMARY KEY,
        subscriber_id TEXT NOT NULL,
        creator_id   TEXT NOT NULL,
        tier_id      TEXT NOT NULL,
        status       TEXT DEFAULT 'active',  -- active | cancelled | expired
        expires_at   INTEGER,
        created_at   INTEGER,
        UNIQUE(subscriber_id, creator_id, tier_id)
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_subs_user ON subscriptions(subscriber_id)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_subs_creator ON subscriptions(creator_id)")

    db.execute("""CREATE TABLE IF NOT EXISTS tips (
        tip_id       TEXT PRIMARY KEY,
        from_user    TEXT NOT NULL,
        to_user      TEXT NOT NULL,
        amount       REAL DEFAULT 0,
        currency     TEXT DEFAULT 'USD',
        post_id      TEXT,
        message      TEXT,
        status       TEXT DEFAULT 'pending',  -- pending | completed | refunded
        created_at   INTEGER
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_tips_to ON tips(to_user, created_at)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_tips_from ON tips(from_user, created_at)")

    db.execute("""CREATE TABLE IF NOT EXISTS stories (
        story_id     TEXT PRIMARY KEY,
        user_id      TEXT NOT NULL,
        media_urls   TEXT,
        caption      TEXT,
        created_at   INTEGER,
        expires_at   INTEGER,
        views_count  INTEGER DEFAULT 0
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_stories_user ON stories(user_id, created_at)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_stories_expires ON stories(expires_at)")

    db.execute("""CREATE TABLE IF NOT EXISTS livestreams (
        stream_id    TEXT PRIMARY KEY,
        user_id      TEXT NOT NULL,
        title        TEXT,
        stream_key   TEXT,
        status       TEXT DEFAULT 'offline',  -- offline | live | ended
        started_at   INTEGER,
        ended_at     INTEGER,
        viewer_count INTEGER DEFAULT 0,
        tier_required TEXT,  -- tier_id or NULL = free
        created_at   INTEGER
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_streams_user ON livestreams(user_id, created_at)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_streams_status ON livestreams(status)")

    db.execute("""CREATE TABLE IF NOT EXISTS notifications (
        notif_id     TEXT PRIMARY KEY,
        user_id      TEXT NOT NULL,
        kind         TEXT NOT NULL,  -- follow | like | comment | tip | subscription | mention | live
        body         TEXT,
        related_id   TEXT,
        is_read      INTEGER DEFAULT 0,
        created_at   INTEGER
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id, created_at)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_notif_unread ON notifications(user_id, is_read)")

    db.execute("""CREATE TABLE IF NOT EXISTS comments (
        comment_id   TEXT PRIMARY KEY,
        post_id      TEXT NOT NULL,
        user_id      TEXT NOT NULL,
        body         TEXT NOT NULL,
        parent_id    TEXT,
        likes        INTEGER DEFAULT 0,
        created_at   INTEGER
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_comments_post ON comments(post_id, created_at)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_comments_user ON comments(user_id, created_at)")
    db.commit()


# ── Subscription Tiers ──────────────────────────────────────────────────────

def create_tier(creator_id: str, name: str, price: float = 0, currency: str = "USD",
                perks: dict = None, scope: int = 1) -> str:
    _ensure_schema()
    tier_id = f"tier-{uuid.uuid4().hex[:10]}"
    with _conn() as db:
        db.execute("""
            INSERT INTO subscription_tiers (tier_id, creator_id, name, price, currency, perks_json, scope, created_at)
            VALUES (?,?,?,?,?,?,?,?)
        """, (tier_id, creator_id, name, price, currency, json.dumps(perks or {}), scope, int(time.time())))
        db.commit()
    return tier_id


def list_tiers(creator_id: str) -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT * FROM subscription_tiers WHERE creator_id=? ORDER BY price ASC",
            (creator_id,)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("perks_json") and isinstance(d["perks_json"], str):
                try:
                    d["perks"] = json.loads(d["perks_json"])
                except Exception:
                    d["perks"] = {}
                del d["perks_json"]
            out.append(d)
        return out


def delete_tier(tier_id: str, creator_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        r = db.execute("SELECT creator_id FROM subscription_tiers WHERE tier_id=?", (tier_id,)).fetchone()
        if not r or r[0] != creator_id:
            return {"ok": False, "error": "not authorized"}
        db.execute("DELETE FROM subscription_tiers WHERE tier_id=?", (tier_id,))
        db.commit()
    return {"ok": True}


# ── Subscriptions ───────────────────────────────────────────────────────────

def subscribe(subscriber_id: str, creator_id: str, tier_id: str, expires_at: int = None) -> dict:
    _ensure_schema()
    sub_id = f"sub-{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO subscriptions (sub_id, subscriber_id, creator_id, tier_id, status, expires_at, created_at)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(subscriber_id, creator_id, tier_id) DO UPDATE SET
                status=excluded.status,
                expires_at=excluded.expires_at,
                created_at=excluded.created_at
        """, (sub_id, subscriber_id, creator_id, tier_id, "active", expires_at, now))
        db.commit()
    return {"ok": True, "sub_id": sub_id}


def list_subscriptions(user_id: str, direction: str = "following") -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        if direction == "followers":
            rows = db.execute("""
                SELECT s.*, t.name as tier_name, t.price, u.username, u.display_name, u.avatar_url
                FROM subscriptions s
                LEFT JOIN subscription_tiers t ON t.tier_id = s.tier_id
                LEFT JOIN users_directory u ON u.user_id = s.subscriber_id
                WHERE s.creator_id=? ORDER BY s.created_at DESC
            """, (user_id,)).fetchall()
        else:
            rows = db.execute("""
                SELECT s.*, t.name as tier_name, t.price, u.username, u.display_name, u.avatar_url
                FROM subscriptions s
                LEFT JOIN subscription_tiers t ON t.tier_id = s.tier_id
                LEFT JOIN users_directory u ON u.user_id = s.creator_id
                WHERE s.subscriber_id=? ORDER BY s.created_at DESC
            """, (user_id,)).fetchall()
        return [dict(r) for r in rows]


def check_subscription(subscriber_id: str, creator_id: str, tier_id: str = None) -> dict:
    """Return whether subscriber_id has an active subscription to creator_id.
    If tier_id is given, check for that specific tier."""
    _ensure_schema()
    now = int(time.time())
    with _conn() as db:
        sql = """
            SELECT COUNT(*) FROM subscriptions
            WHERE subscriber_id=? AND creator_id=? AND status='active'
            AND (expires_at IS NULL OR expires_at > ?)
        """
        params = [subscriber_id, creator_id, now]
        if tier_id:
            sql += " AND tier_id=?"
            params.append(tier_id)
        row = db.execute(sql, params).fetchone()
        return {"active": bool(row[0]) if row else False}


# ── Tips ────────────────────────────────────────────────────────────────────

def send_tip(from_user: str, to_user: str, amount: float, currency: str = "USD",
             post_id: str = None, message: str = None) -> str:
    _ensure_schema()
    tip_id = f"tip-{uuid.uuid4().hex[:10]}"
    with _conn() as db:
        db.execute("""
            INSERT INTO tips (tip_id, from_user, to_user, amount, currency, post_id, message, status, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
        """, (tip_id, from_user, to_user, amount, currency, post_id, message, "pending", int(time.time())))
        db.commit()
    return tip_id


def list_tips(user_id: str, direction: str = "received") -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        if direction == "sent":
            rows = db.execute(
                "SELECT * FROM tips WHERE from_user=? ORDER BY created_at DESC",
                (user_id,)
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM tips WHERE to_user=? ORDER BY created_at DESC",
                (user_id,)
            ).fetchall()
        return [dict(r) for r in rows]


def tip_stats(user_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        received = db.execute("SELECT COALESCE(SUM(amount),0) FROM tips WHERE to_user=? AND status='completed'",
                              (user_id,)).fetchone()[0]
        sent = db.execute("SELECT COALESCE(SUM(amount),0) FROM tips WHERE from_user=? AND status='completed'",
                           (user_id,)).fetchone()[0]
        count_received = db.execute("SELECT COUNT(*) FROM tips WHERE to_user=?", (user_id,)).fetchone()[0]
        count_sent = db.execute("SELECT COUNT(*) FROM tips WHERE from_user=?", (user_id,)).fetchone()[0]
    return {"received": received, "sent": sent, "count_received": count_received, "count_sent": count_sent}


# ── Stories ─────────────────────────────────────────────────────────────────

def create_story(user_id: str, media_urls: list = None, caption: str = "") -> str:
    _ensure_schema()
    story_id = f"story-{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO stories (story_id, user_id, media_urls, caption, created_at, expires_at, views_count)
            VALUES (?,?,?,?,?,?,?)
        """, (story_id, user_id, json.dumps(media_urls or []), caption, now, now + 86400, 0))
        db.commit()
    return story_id


def list_stories(user_ids: list = None, limit: int = 100) -> list[dict]:
    _ensure_schema()
    now = int(time.time())
    with _conn() as db:
        db.row_factory = sqlite3.Row
        if user_ids:
            placeholders = ",".join("?" for _ in user_ids)
            rows = db.execute(
                f"SELECT * FROM stories WHERE user_id IN ({placeholders}) AND expires_at > ? ORDER BY created_at DESC LIMIT ?",
                user_ids + [now, limit]
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM stories WHERE expires_at > ? ORDER BY created_at DESC LIMIT ?",
                (now, limit)
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("media_urls") and isinstance(d["media_urls"], str):
                try:
                    d["media_urls"] = json.loads(d["media_urls"])
                except Exception:
                    d["media_urls"] = []
            out.append(d)
        return out


def increment_story_views(story_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        db.execute("UPDATE stories SET views_count = views_count + 1 WHERE story_id=?", (story_id,))
        db.commit()
    return {"ok": True}


# ── Livestreams ─────────────────────────────────────────────────────────────

def create_livestream(user_id: str, title: str = "", stream_key: str = None,
                      tier_required: str = None) -> str:
    _ensure_schema()
    stream_id = f"stream-{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO livestreams (stream_id, user_id, title, stream_key, status, started_at, ended_at, viewer_count, tier_required, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
        """, (stream_id, user_id, title, stream_key or f"sk-{uuid.uuid4().hex[:16]}", "offline", None, None, 0, tier_required, now))
        db.commit()
    return stream_id


def update_livestream_status(stream_id: str, user_id: str, status: str) -> dict:
    _ensure_schema()
    now = int(time.time())
    with _conn() as db:
        r = db.execute("SELECT user_id FROM livestreams WHERE stream_id=?", (stream_id,)).fetchone()
        if not r or r[0] != user_id:
            return {"ok": False, "error": "not authorized"}
        if status == "live":
            db.execute("UPDATE livestreams SET status=?, started_at=? WHERE stream_id=?", (status, now, stream_id))
        elif status == "ended":
            db.execute("UPDATE livestreams SET status=?, ended_at=? WHERE stream_id=?", (status, now, stream_id))
        else:
            db.execute("UPDATE livestreams SET status=? WHERE stream_id=?", (status, stream_id))
        db.commit()
    return {"ok": True}


def list_livestreams(user_id: str = None, status: str = None, limit: int = 20) -> list[dict]:
    _ensure_schema()
    clauses, params = [], []
    if user_id:
        clauses.append("user_id=?"); params.append(user_id)
    if status:
        clauses.append("status=?"); params.append(status)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM livestreams {where} ORDER BY created_at DESC LIMIT ?",
            params + [limit]
        ).fetchall()
        return [dict(r) for r in rows]


# ── Notifications ───────────────────────────────────────────────────────────

def create_notification(user_id: str, kind: str, body: str = "", related_id: str = None) -> str:
    _ensure_schema()
    notif_id = f"notif-{uuid.uuid4().hex[:10]}"
    with _conn() as db:
        db.execute("""
            INSERT INTO notifications (notif_id, user_id, kind, body, related_id, is_read, created_at)
            VALUES (?,?,?,?,?,?,?)
        """, (notif_id, user_id, kind, body, related_id, 0, int(time.time())))
        db.commit()
    return notif_id


def list_notifications(user_id: str, unread_only: bool = False, limit: int = 50) -> list[dict]:
    _ensure_schema()
    clauses, params = ["user_id=?"], [user_id]
    if unread_only:
        clauses.append("is_read=0")
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM notifications WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?",
            params + [limit]
        ).fetchall()
        return [dict(r) for r in rows]


def mark_notification_read(notif_id: str, user_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        db.execute("UPDATE notifications SET is_read=1 WHERE notif_id=? AND user_id=?", (notif_id, user_id))
        db.commit()
    return {"ok": True}


def unread_count(user_id: str) -> int:
    _ensure_schema()
    with _conn() as db:
        row = db.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0", (user_id,)).fetchone()
        return row[0] if row else 0


# ── Comments ────────────────────────────────────────────────────────────────

def post_comment(post_id: str, user_id: str, body: str, parent_id: str = None) -> str:
    _ensure_schema()
    comment_id = f"cmt-{uuid.uuid4().hex[:10]}"
    with _conn() as db:
        db.execute("""
            INSERT INTO comments (comment_id, post_id, user_id, body, parent_id, likes, created_at)
            VALUES (?,?,?,?,?,?,?)
        """, (comment_id, post_id, user_id, body, parent_id, 0, int(time.time())))
        db.commit()
    return comment_id


def list_comments(post_id: str, limit: int = 100) -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""
            SELECT c.*, u.username, u.display_name, u.avatar_url FROM comments c
            LEFT JOIN users_directory u ON u.user_id = c.user_id
            WHERE c.post_id=? ORDER BY c.created_at DESC LIMIT ?
        """, (post_id, limit)).fetchall()
        return [dict(r) for r in rows]


def like_comment(comment_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        db.execute("UPDATE comments SET likes = likes + 1 WHERE comment_id=?", (comment_id,))
        db.commit()
    return {"ok": True}


# ── Scope-Gated Creator Feed ────────────────────────────────────────────────

def get_creator_feed(viewer_id: str, creator_id: str = None, limit: int = 50) -> list[dict]:
    """Return posts visible to viewer_id. Public posts are always shown.
    Tier-locked posts require an active subscription to the post's tier."""
    _ensure_schema()
    now = int(time.time())
    with _conn() as db:
        db.row_factory = sqlite3.Row
        # Build query that returns public posts OR posts where viewer is subscribed to the tier
        if creator_id:
            # Specific creator's profile feed
            rows = db.execute("""
                SELECT p.*, u.username, u.display_name, u.avatar_url FROM social_posts p
                LEFT JOIN users_directory u ON u.user_id = (SELECT user_id FROM social_accounts WHERE account_id=p.account_id LIMIT 1)
                WHERE (p.scope=2 OR p.scope IS NULL)
                   OR (p.scope < 2 AND p.tier_id IN (
                       SELECT tier_id FROM subscriptions
                       WHERE subscriber_id=? AND creator_id=? AND status='active' AND (expires_at IS NULL OR expires_at > ?)
                   ))
                ORDER BY p.posted_at DESC LIMIT ?
            """, (viewer_id, creator_id, now, limit)).fetchall()
        else:
            # Global feed — show posts from anyone viewer follows, gated appropriately
            rows = db.execute("""
                SELECT p.*, u.username, u.display_name, u.avatar_url FROM social_posts p
                LEFT JOIN users_directory u ON u.user_id = (SELECT user_id FROM social_accounts WHERE account_id=p.account_id LIMIT 1)
                WHERE (p.scope=2 OR p.scope IS NULL)
                   OR (p.scope < 2 AND p.tier_id IN (
                       SELECT tier_id FROM subscriptions
                       WHERE subscriber_id=? AND status='active' AND (expires_at IS NULL OR expires_at > ?)
                   ))
                ORDER BY p.posted_at DESC LIMIT ?
            """, (viewer_id, now, limit)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("media_urls") and isinstance(d["media_urls"], str):
                try:
                    d["media_urls"] = json.loads(d["media_urls"])
                except Exception:
                    d["media_urls"] = []
            out.append(d)
        return out


def get_creator_dashboard(creator_id: str) -> dict:
    """Earnings + subscriber stats for a creator."""
    _ensure_schema()
    stats = tip_stats(creator_id)
    with _conn() as db:
        subs = db.execute(
            "SELECT COUNT(DISTINCT subscriber_id) FROM subscriptions WHERE creator_id=? AND status='active'",
            (creator_id,)
        ).fetchone()[0]
        tiers = db.execute(
            "SELECT COUNT(*) FROM subscription_tiers WHERE creator_id=?",
            (creator_id,)
        ).fetchone()[0]
        posts = db.execute(
            "SELECT COUNT(*) FROM social_posts WHERE account_id IN (SELECT account_id FROM social_accounts WHERE user_id=?)",
            (creator_id,)
        ).fetchone()[0]
    return {
        "ok": True,
        "creator_id": creator_id,
        "subscribers": subs,
        "tiers": tiers,
        "posts": posts,
        "tips_received": stats["received"],
        "tips_count": stats["count_received"],
    }


# ── Notification Floater Schema Extension (2026-08-19) ────────────────────────

def _migrate_v7(db):
    """Social notification floater — actionable items from locked browser tabs.

    Each row is one notification the user has not acted on yet. `tab_id` lets
    the AI Power Mouse summon the originating browser tab; `source` distinguishes
    shell-scraped items from socials_hub-derived ones.
    """
    db.execute("""CREATE TABLE IF NOT EXISTS social_notifications (
        notification_id TEXT PRIMARY KEY,
        user_id         TEXT NOT NULL,
        platform        TEXT,
        account_id      TEXT,
        title           TEXT,
        body            TEXT,
        url             TEXT,
        tab_id          TEXT,
        source          TEXT DEFAULT 'browser_tab',
        read            INTEGER DEFAULT 0,
        created_at      INTEGER,
        fetched_at      INTEGER
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_sn_user ON social_notifications(user_id, read, created_at)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_sn_tab ON social_notifications(tab_id)")
    db.commit()


# ── NFT Membership Schema Extensions (2026-08-19) ─────────────────────────────

def _migrate_v6(db):
    """NFT Membership Builder — contracts, tiers, memberships, cam_time, gates."""
    db.execute("""CREATE TABLE IF NOT EXISTS nft_membership_contracts (
        contract_id   TEXT PRIMARY KEY,
        creator_id    TEXT NOT NULL,
        name          TEXT NOT NULL,
        symbol        TEXT NOT NULL,
        chain         TEXT DEFAULT 'sui',
        move_code     TEXT,
        deployed_address TEXT,
        status        TEXT DEFAULT 'draft',
        created_at    INTEGER
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_nmc_creator ON nft_membership_contracts(creator_id)")

    db.execute("""CREATE TABLE IF NOT EXISTS nft_membership_tiers (
        tier_id       TEXT PRIMARY KEY,
        contract_id   TEXT NOT NULL,
        tier_level    INTEGER DEFAULT 0,
        name          TEXT NOT NULL,
        price         REAL DEFAULT 0,
        currency      TEXT DEFAULT 'USD',
        duration_days INTEGER DEFAULT 30,
        cam_time_earn_rate REAL DEFAULT 0,
        cam_time_burn_rate REAL DEFAULT 0,
        access_flags  TEXT,
        created_at    INTEGER
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_nmt_contract ON nft_membership_tiers(contract_id)")

    db.execute("""CREATE TABLE IF NOT EXISTS nft_memberships (
        token_id      TEXT PRIMARY KEY,
        contract_id   TEXT NOT NULL,
        owner_id      TEXT NOT NULL,
        tier_level    INTEGER DEFAULT 0,
        minted_at     INTEGER,
        expires_at    INTEGER,
        cam_time_balance REAL DEFAULT 0,
        status        TEXT DEFAULT 'active',
        created_at    INTEGER
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_nm_owner ON nft_memberships(owner_id)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_nm_contract ON nft_memberships(contract_id)")

    db.execute("""CREATE TABLE IF NOT EXISTS cam_time_sessions (
        session_id    TEXT PRIMARY KEY,
        user_id       TEXT NOT NULL,
        kind          TEXT NOT NULL,
        amount_minutes REAL DEFAULT 0,
        related_stream_id TEXT,
        related_post_id TEXT,
        created_at    INTEGER
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_cts_user ON cam_time_sessions(user_id, created_at)")

    db.execute("""CREATE TABLE IF NOT EXISTS access_gate_checks (
        gate_id       TEXT PRIMARY KEY,
        user_id       TEXT NOT NULL,
        resource_type TEXT NOT NULL,
        resource_id   TEXT,
        required_tier INTEGER DEFAULT 0,
        required_cam_time REAL DEFAULT 0,
        result        TEXT,
        checked_at    INTEGER
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_agc_user ON access_gate_checks(user_id, resource_type)")
    db.commit()


# ── NFT Membership Contracts ──────────────────────────────────────────────────

def create_nft_contract(creator_id: str, name: str, symbol: str, chain: str = "sui",
                        move_code: str = None) -> str:
    _ensure_schema()
    contract_id = f"nmc-{uuid.uuid4().hex[:10]}"
    with _conn() as db:
        db.execute("""
            INSERT INTO nft_membership_contracts (contract_id, creator_id, name, symbol, chain, move_code, status, created_at)
            VALUES (?,?,?,?,?,?,?,?)
        """, (contract_id, creator_id, name, symbol, chain, move_code, "draft", int(time.time())))
        db.commit()
    return contract_id


def list_nft_contracts(creator_id: str = None) -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        if creator_id:
            rows = db.execute("SELECT * FROM nft_membership_contracts WHERE creator_id=? ORDER BY created_at DESC", (creator_id,)).fetchall()
        else:
            rows = db.execute("SELECT * FROM nft_membership_contracts ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def get_nft_contract(contract_id: str) -> dict | None:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM nft_membership_contracts WHERE contract_id=?", (contract_id,)).fetchone()
        return dict(r) if r else None


def update_nft_contract(contract_id: str, creator_id: str, **kwargs) -> dict:
    _ensure_schema()
    allowed = ["name", "symbol", "chain", "move_code", "deployed_address", "status"]
    updates = {k: v for k, v in kwargs.items() if k in allowed}
    if not updates:
        return {"ok": False, "error": "no valid fields"}
    with _conn() as db:
        r = db.execute("SELECT creator_id FROM nft_membership_contracts WHERE contract_id=?", (contract_id,)).fetchone()
        if not r or r[0] != creator_id:
            return {"ok": False, "error": "not authorized"}
        sets = ", ".join(f"{k}=?" for k in updates)
        db.execute(f"UPDATE nft_membership_contracts SET {sets} WHERE contract_id=?", list(updates.values()) + [contract_id])
        db.commit()
    return {"ok": True}


def delete_nft_contract(contract_id: str, creator_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        r = db.execute("SELECT creator_id FROM nft_membership_contracts WHERE contract_id=?", (contract_id,)).fetchone()
        if not r or r[0] != creator_id:
            return {"ok": False, "error": "not authorized"}
        db.execute("DELETE FROM nft_membership_tiers WHERE contract_id=?", (contract_id,))
        db.execute("DELETE FROM nft_membership_contracts WHERE contract_id=?", (contract_id,))
        db.commit()
    return {"ok": True}


# ── NFT Membership Tiers ────────────────────────────────────────────────────

def create_nft_tier(contract_id: str, creator_id: str, tier_level: int, name: str,
                    price: float = 0, currency: str = "USD", duration_days: int = 30,
                    cam_time_earn_rate: float = 0, cam_time_burn_rate: float = 0,
                    access_flags: list = None) -> str:
    _ensure_schema()
    # Verify contract ownership
    with _conn() as db:
        r = db.execute("SELECT creator_id FROM nft_membership_contracts WHERE contract_id=?", (contract_id,)).fetchone()
        if not r or r[0] != creator_id:
            return {"ok": False, "error": "not authorized"}
    tier_id = f"nmt-{uuid.uuid4().hex[:10]}"
    with _conn() as db:
        db.execute("""
            INSERT INTO nft_membership_tiers (tier_id, contract_id, tier_level, name, price, currency,
                duration_days, cam_time_earn_rate, cam_time_burn_rate, access_flags, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, (tier_id, contract_id, tier_level, name, price, currency, duration_days,
              cam_time_earn_rate, cam_time_burn_rate, json.dumps(access_flags or []), int(time.time())))
        db.commit()
    return tier_id


def list_nft_tiers(contract_id: str) -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT * FROM nft_membership_tiers WHERE contract_id=? ORDER BY tier_level ASC", (contract_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("access_flags") and isinstance(d["access_flags"], str):
                try:
                    d["access_flags"] = json.loads(d["access_flags"])
                except Exception:
                    d["access_flags"] = []
            out.append(d)
        return out


def delete_nft_tier(tier_id: str, creator_id: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        # Resolve contract owner
        r = db.execute("""
            SELECT c.creator_id FROM nft_membership_tiers t
            JOIN nft_membership_contracts c ON c.contract_id = t.contract_id
            WHERE t.tier_id=?
        """, (tier_id,)).fetchone()
        if not r or r[0] != creator_id:
            return {"ok": False, "error": "not authorized"}
        db.execute("DELETE FROM nft_membership_tiers WHERE tier_id=?", (tier_id,))
        db.commit()
    return {"ok": True}


# ── NFT Memberships (Token Ownership) ───────────────────────────────────────

def mint_nft_membership(contract_id: str, owner_id: str, tier_level: int,
                        duration_days: int = 30) -> str:
    _ensure_schema()
    token_id = f"nm-{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    expires = now + (duration_days * 86400)
    with _conn() as db:
        db.execute("""
            INSERT INTO nft_memberships (token_id, contract_id, owner_id, tier_level, minted_at, expires_at, cam_time_balance, status, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
        """, (token_id, contract_id, owner_id, tier_level, now, expires, 0, "active", now))
        db.commit()
    return token_id


def list_nft_memberships(owner_id: str = None, contract_id: str = None) -> list[dict]:
    _ensure_schema()
    clauses, params = [], []
    if owner_id:
        clauses.append("owner_id=?"); params.append(owner_id)
    if contract_id:
        clauses.append("contract_id=?"); params.append(contract_id)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM nft_memberships {where} ORDER BY created_at DESC", params).fetchall()
        return [dict(r) for r in rows]


def get_nft_membership(token_id: str) -> dict | None:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM nft_memberships WHERE token_id=?", (token_id,)).fetchone()
        return dict(r) if r else None


def update_membership_status(token_id: str, status: str) -> dict:
    _ensure_schema()
    with _conn() as db:
        db.execute("UPDATE nft_memberships SET status=? WHERE token_id=?", (status, token_id))
        db.commit()
    return {"ok": True}


def extend_membership(token_id: str, additional_days: int) -> dict:
    _ensure_schema()
    with _conn() as db:
        r = db.execute("SELECT expires_at, status FROM nft_memberships WHERE token_id=?", (token_id,)).fetchone()
        if not r:
            return {"ok": False, "error": "not found"}
        new_exp = r[0] + (additional_days * 86400)
        new_status = "active" if r[1] == "expired" else r[1]
        db.execute("UPDATE nft_memberships SET expires_at=?, status=? WHERE token_id=?",
                   (new_exp, new_status, token_id))
        db.commit()
    return {"ok": True}


# ── Cam Time (Earn / Burn) ──────────────────────────────────────────────────

def earn_cam_time(user_id: str, minutes: float, stream_id: str = None) -> str:
    """Record earned cam time. Also bumps the user's active membership balance."""
    _ensure_schema()
    session_id = f"cts-{uuid.uuid4().hex[:10]}"
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            INSERT INTO cam_time_sessions (session_id, user_id, kind, amount_minutes, related_stream_id, created_at)
            VALUES (?,?,?,?,?,?)
        """, (session_id, user_id, "earn", minutes, stream_id, now))
        # Credit the most recently active membership
        db.execute("""
            UPDATE nft_memberships SET cam_time_balance = cam_time_balance + ?
            WHERE owner_id=? AND status='active' AND expires_at > ?
            ORDER BY tier_level DESC LIMIT 1
        """, (minutes, user_id, now))
        db.commit()
    return session_id


def burn_cam_time(user_id: str, minutes: float, session_id_ref: str = None) -> dict:
    """Burn cam time for a cam2cam session. Returns success + remaining."""
    _ensure_schema()
    now = int(time.time())
    with _conn() as db:
        row = db.execute("""
            SELECT token_id, cam_time_balance FROM nft_memberships
            WHERE owner_id=? AND status='active' AND expires_at > ?
            ORDER BY tier_level DESC LIMIT 1
        """, (user_id, now)).fetchone()
        if not row:
            return {"ok": False, "error": "no active membership", "remaining": 0}
        token_id, balance = row
        if balance < minutes:
            return {"ok": False, "error": "insufficient cam_time", "remaining": balance}
        new_bal = balance - minutes
        db.execute("UPDATE nft_memberships SET cam_time_balance=? WHERE token_id=?", (new_bal, token_id))
        sess = f"cts-{uuid.uuid4().hex[:10]}"
        db.execute("""
            INSERT INTO cam_time_sessions (session_id, user_id, kind, amount_minutes, related_stream_id, created_at)
            VALUES (?,?,?,?,?,?)
        """, (sess, user_id, "burn", minutes, session_id_ref, now))
        db.commit()
    return {"ok": True, "remaining": new_bal, "session_id": sess}


def get_cam_time_balance(user_id: str) -> float:
    _ensure_schema()
    now = int(time.time())
    with _conn() as db:
        row = db.execute("""
            SELECT COALESCE(SUM(cam_time_balance),0) FROM nft_memberships
            WHERE owner_id=? AND status='active' AND expires_at > ?
        """, (user_id, now)).fetchone()
        return row[0] if row else 0


def list_cam_time_sessions(user_id: str, limit: int = 50) -> list[dict]:
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT * FROM cam_time_sessions WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit)
        ).fetchall()
        return [dict(r) for r in rows]


# ── Access Gate Evaluator ────────────────────────────────────────────────────

def evaluate_gate(user_id: str, resource_type: str, resource_id: str = None,
                  required_tier: int = 0, required_cam_time: float = 0) -> dict:
    """Evaluate whether user_id can access a resource. Caches result."""
    _ensure_schema()
    now = int(time.time())
    gate_id = f"ag-{uuid.uuid4().hex[:10]}"
    result = "denied"
    reason = "no_membership"
    with _conn() as db:
        # Find best active membership
        row = db.execute("""
            SELECT token_id, tier_level, cam_time_balance, status, expires_at
            FROM nft_memberships
            WHERE owner_id=? AND status='active' AND expires_at > ?
            ORDER BY tier_level DESC LIMIT 1
        """, (user_id, now)).fetchone()
        if not row:
            reason = "no_active_membership"
        else:
            token_id, tier_level, cam_balance, status, expires = row
            if tier_level < required_tier:
                reason = "insufficient_tier"
            elif resource_type == "cam2cam" and cam_balance < required_cam_time:
                reason = "insufficient_cam_time"
            else:
                result = "granted"
                reason = "ok"
        db.execute("""
            INSERT INTO access_gate_checks (gate_id, user_id, resource_type, resource_id, required_tier, required_cam_time, result, checked_at)
            VALUES (?,?,?,?,?,?,?,?)
        """, (gate_id, user_id, resource_type, resource_id, required_tier, required_cam_time, result, now))
        db.commit()
    return {"ok": True, "granted": result == "granted", "reason": reason, "gate_id": gate_id}


def get_gate_history(user_id: str, resource_type: str = None, limit: int = 20) -> list[dict]:
    _ensure_schema()
    clauses, params = ["user_id=?"], [user_id]
    if resource_type:
        clauses.append("resource_type=?"); params.append(resource_type)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM access_gate_checks WHERE {' AND '.join(clauses)} ORDER BY checked_at DESC LIMIT ?",
            params + [limit]
        ).fetchall()
        return [dict(r) for r in rows]


# ── Move Code Generator ─────────────────────────────────────────────────────

def generate_move_contract(contract_id: str, creator_id: str) -> str:
    """Generate deployable Move code from contract config + tiers."""
    contract = get_nft_contract(contract_id)
    if not contract:
        return ""
    if contract.get("creator_id") != creator_id:
        return ""
    tiers = list_nft_tiers(contract_id)
    name = contract.get("name", "MembershipNFT")
    symbol = contract.get("symbol", "MEM")
    tier_defs = ""
    for t in tiers:
        tier_defs += f"    const TIER_{t['name'].upper()}: u8 = {t['tier_level']};\n"
    code = f"""/// Generated by Creator Hub NFT Builder
/// Contract: {name} ({symbol})
/// Creator: {creator_id}
/// Generated: {int(time.time())}

module creator_hub::{name.lower().replace(" ", "_")} {{
    use std::string::{{String, utf8}};
    use sui::event;
    use sui::object::{{Self, UID}};
    use sui::transfer;
    use sui::tx_context::{{Self, TxContext}};
    use sui::clock::Clock;

    // ── Tier constants ──
{tier_defs}
    const TIER_FREE: u8 = 0;

    // ── Status ──
    const STATUS_ACTIVE: u8 = 1;
    const STATUS_EXPIRED: u8 = 2;

    // ── Structs ──
    public struct {name.replace(" ", "")}Cap has key {{ id: UID, creator: address }}

    public struct MembershipNFT has key, store {{
        id: UID,
        tier_level: u8,
        expires_at: u64,
        cam_time_balance: u64,
        status: u8,
        creator: address,
        minted_at: u64,
    }}

    // ── Events ──
    public struct MembershipMinted has copy, drop {{ nft_id: object::ID, owner: address, tier_level: u8 }}
    public struct CamTimeEarned has copy, drop {{ nft_id: object::ID, minutes: u64, new_balance: u64 }}
    public struct CamTimeBurned has copy, drop {{ nft_id: object::ID, minutes: u64, new_balance: u64 }}

    public fun mint(cap: &{name.replace(" ", "")}Cap, recipient: address, tier_level: u8, duration_days: u64, clock: &Clock, ctx: &mut TxContext) {{
        let now = clock.timestamp_ms();
        let nft = MembershipNFT {{
            id: object::new(ctx),
            tier_level,
            expires_at: now + (duration_days * 86400 * 1000),
            cam_time_balance: 0,
            status: STATUS_ACTIVE,
            creator: cap.creator,
            minted_at: now,
        }};
        event::emit(MembershipMinted {{ nft_id: object::id(&nft), owner: recipient, tier_level }});
        transfer::public_transfer(nft, recipient);
    }}

    public fun earn(nft: &mut MembershipNFT, minutes: u64) {{
        nft.cam_time_balance = nft.cam_time_balance + minutes;
        event::emit(CamTimeEarned {{ nft_id: object::id(nft), minutes, new_balance: nft.cam_time_balance }});
    }}

    public fun burn(nft: &mut MembershipNFT, minutes: u64): bool {{
        if (nft.cam_time_balance < minutes) {{ return false }};
        nft.cam_time_balance = nft.cam_time_balance - minutes;
        event::emit(CamTimeBurned {{ nft_id: object::id(nft), minutes, new_balance: nft.cam_time_balance }});
        true
    }}

    public fun check(nft: &MembershipNFT, required_tier: u8, clock: &Clock): bool {{
        nft.status == STATUS_ACTIVE && clock.timestamp_ms() <= nft.expires_at && nft.tier_level >= required_tier
    }}
}}
"""
    return code
