#!/data/Projects/ATLAS/.venv/bin/python3
"""socials_hub_server/server.py — Socials dashboard API.

Port :7828

Public surface:
  GET  /health
  GET  /api/socials/accounts              → list social accounts
  POST /api/socials/accounts              → add social account
  DELETE /api/socials/accounts/{id}     → remove account
  POST /api/socials/accounts/{id}/metrics → update metrics
  GET  /api/socials/posts/{account_id}  → cached posts
  GET  /api/socials/rules                 → automation rules
  POST /api/socials/rules                 → create rule
  PATCH /api/socials/rules/{id}         → update rule status
  GET  /api/socials/dashboard             → aggregate dashboard

Monitoring station v2 additions:
  GET  /api/socials/feed                  → unified live feed
  POST /api/socials/feed/ingest           → ingest raw platform activity
  GET  /api/socials/virality              → virality leaderboard
  POST /api/socials/virality/compute      → recompute scores
  GET  /api/socials/campaigns             → campaign list
  POST /api/socials/campaigns             → create campaign
  GET  /api/socials/campaigns/{id}      → campaign detail
  POST /api/socials/campaigns/{id}/trigger → manual trigger
  GET  /api/socials/agent_launches        → agent launch log
  POST /api/socials/webhook/{platform}  → platform webhook ingress
  POST /api/socials/refresh               → force metrics refresh
  POST /api/socials/automation/run        → run automation pass

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
ATLAS = ROOT.parents[2]

sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "socials_hub"))
import social_store
import virality
import feed_aggregator
import campaigns as _campaigns
import automation_engine
from connectors.registry import list_platforms
from oauth_callback import build_auth_url, handle_callback, execute_post

DEFAULT_PORT = 7828
VERSION = "0.3.0"


def _json(handler, data, status=200):
    body = json.dumps(data, indent=2, default=str).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    handler.wfile.write(body)


def _read_json(handler):
    length = int(handler.headers.get("Content-Length", "0"))
    if not length:
        return {}
    try:
        return json.loads(handler.rfile.read(length).decode("utf-8"))
    except Exception:
        return {}


def _user_from_qs(qs):
    return qs.get("user_id", ["anonymous"])[0]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[socials] {self.address_string()} - {fmt % args}")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        user_id = _user_from_qs(qs)

        if path in ("/", "/health"):
            _json(self, {"ok": True, "version": VERSION, "port": DEFAULT_PORT, "service": "socials_hub"})
            return

        if path == "/api/socials/accounts":
            platform = qs.get("platform", [None])[0]
            accounts = social_store.list_accounts(user_id, platform=platform)
            _json(self, {"ok": True, "accounts": accounts})
            return

        if path.startswith("/api/socials/posts/"):
            account_id = path.split("/")[-1]
            limit = int(qs.get("limit", ["10"])[0])
            posts = social_store.list_posts(account_id, limit=limit)
            _json(self, {"ok": True, "posts": posts})
            return

        if path == "/api/socials/rules":
            status = qs.get("status", [None])[0]
            rules = social_store.list_rules(user_id, status=status)
            _json(self, {"ok": True, "rules": rules})
            return

        if path == "/api/socials/refresh":
            # Trigger a background refresh pass (fire-and-forget)
            import subprocess
            subprocess.Popen([sys.executable, str(ATLAS / "BACKEND" / "logic" / "socials_hub" / "refresh_job.py"), "--once"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _json(self, {"ok": True, "triggered": True})
            return

        if path == "/api/socials/dashboard":
            dash = social_store.get_social_dashboard(user_id)
            _json(self, dash)
            return

        # ── Users directory + relations (2026-08-18) ──
        if path == "/api/socials/users":
            q = qs.get("q", [None])[0]
            limit = int(qs.get("limit", ["50"])[0])
            _json(self, {"ok": True, "users": social_store.list_users(q, limit)})
            return

        if path.startswith("/api/socials/users/"):
            uid = path.split("/")[-1]
            u = social_store.get_user(uid)
            _json(self, {"ok": bool(u), "user": u} if u else {"ok": False, "error": "not found"}, 200 if u else 404)
            return

        if path == "/api/socials/relations":
            direction = qs.get("direction", ["following"])[0]
            _json(self, {"ok": True, "relations": social_store.list_relations(user_id, direction)})
            return

        # ── Clan messaging (2026-08-18) ──
        if path == "/api/clans/messages":
            clan_id = qs.get("clan_id", [""])[0]
            channel = qs.get("channel", ["general"])[0]
            limit = int(qs.get("limit", ["60"])[0])
            _json(self, {"ok": True, "messages": social_store.list_messages(clan_id, channel, limit)})
            return

        if path == "/api/clans/dms":
            other = qs.get("with", [None])[0]
            if other:
                _json(self, {"ok": True, "messages": social_store.list_dm(user_id, other)})
            else:
                _json(self, {"ok": True, "threads": social_store.list_dm_threads(user_id)})
            return

        if path == "/api/socials/platforms":
            _json(self, {"ok": True, "platforms": list_platforms()})
            return

        if path == "/api/socials/oauth/url":
            platform = qs.get("platform", [None])[0]
            redirect = qs.get("redirect_uri", ["http://127.0.0.1:7805/socials_dashboard.html"])[0]
            if not platform:
                _json(self, {"ok": False, "error": "platform required"}, 400)
                return
            _json(self, build_auth_url(user_id, platform, redirect))
            return

        # ── Monitoring station v2 ────────────────────────────────────────────
        if path == "/api/socials/feed":
            account_id = qs.get("account_id", [None])[0]
            limit = int(qs.get("limit", ["50"])[0])
            feed = social_store.list_feed(user_id, account_id=account_id, limit=limit)
            _json(self, {"ok": True, "feed": feed})
            return

        if path == "/api/socials/virality":
            account_id = qs.get("account_id", [None])[0]
            limit = int(qs.get("limit", ["20"])[0])
            scores = social_store.list_virality(user_id, account_id=account_id, limit=limit)
            _json(self, {"ok": True, "virality": scores})
            return

        if path == "/api/socials/campaigns":
            status = qs.get("status", [None])[0]
            camps = social_store.list_campaigns(user_id, status=status)
            _json(self, {"ok": True, "campaigns": camps})
            return

        if path.startswith("/api/socials/campaigns/"):
            parts = path.split("/")
            if len(parts) == 5:
                campaign_id = parts[-1]
                camps = social_store.list_campaigns(user_id)
                campaign = next((c for c in camps if c["campaign_id"] == campaign_id), None)
                if not campaign:
                    _json(self, {"ok": False, "error": "campaign not found"}, 404)
                    return
                prog = _campaigns.progress(user_id, campaign_id)
                score = social_store.list_virality(user_id, campaign_id=campaign_id, limit=1)
                _json(self, {"ok": True, "campaign": campaign, "progress": prog, "score": score[0] if score else None})
                return

        if path == "/api/socials/agent_launches":
            limit = int(qs.get("limit", ["20"])[0])
            launches = social_store.list_agent_launches(user_id, limit=limit)
            _json(self, {"ok": True, "agent_launches": launches})
            return

        # ── AI Power Mouse notification floater (2026-08-19) ─────────────────
        if path == "/api/socials/notifications":
            unread_only = qs.get("unread", [""])[0].lower() in ("1", "true", "yes")
            limit = int(qs.get("limit", ["50"])[0])
            notifications = social_store.list_social_notifications(user_id, unread_only=unread_only, limit=limit)
            _json(self, {"ok": True, "notifications": notifications})
            return

        # ── Creator Hub (2026-08-19) ─────────────────────────────────────────
        if path == "/api/creator/feed":
            creator_id = qs.get("creator_id", [None])[0]
            limit = int(qs.get("limit", ["50"])[0])
            feed = social_store.get_creator_feed(user_id, creator_id=creator_id, limit=limit)
            _json(self, {"ok": True, "feed": feed})
            return

        if path == "/api/creator/tiers":
            creator_id = qs.get("creator_id", [user_id])[0]
            _json(self, {"ok": True, "tiers": social_store.list_tiers(creator_id)})
            return

        if path == "/api/creator/subscriptions":
            direction = qs.get("direction", ["following"])[0]
            _json(self, {"ok": True, "subscriptions": social_store.list_subscriptions(user_id, direction)})
            return

        if path == "/api/creator/stories":
            user_ids = qs.get("user_ids", [None])[0]
            uids = user_ids.split(",") if user_ids else None
            limit = int(qs.get("limit", ["100"])[0])
            _json(self, {"ok": True, "stories": social_store.list_stories(user_ids=uids, limit=limit)})
            return

        if path == "/api/creator/livestreams":
            creator_id = qs.get("creator_id", [None])[0]
            status = qs.get("status", [None])[0]
            limit = int(qs.get("limit", ["20"])[0])
            _json(self, {"ok": True, "livestreams": social_store.list_livestreams(user_id=creator_id, status=status, limit=limit)})
            return

        if path == "/api/creator/notifications":
            unread_only = qs.get("unread_only", ["false"])[0].lower() == "true"
            limit = int(qs.get("limit", ["50"])[0])
            _json(self, {"ok": True, "notifications": social_store.list_notifications(user_id, unread_only=unread_only, limit=limit), "unread_count": social_store.unread_count(user_id)})
            return

        if path == "/api/creator/comments":
            post_id = qs.get("post_id", [None])[0]
            if not post_id:
                _json(self, {"ok": False, "error": "post_id required"}, 400)
                return
            limit = int(qs.get("limit", ["100"])[0])
            _json(self, {"ok": True, "comments": social_store.list_comments(post_id, limit=limit)})
            return

        if path == "/api/creator/dashboard":
            _json(self, social_store.get_creator_dashboard(user_id))
            return

        # ── NFT Membership Builder (2026-08-19) ────────────────────────────
        if path == "/api/nft/contracts":
            creator_id = qs.get("creator_id", [user_id])[0]
            _json(self, {"ok": True, "contracts": social_store.list_nft_contracts(creator_id)})
            return

        if path.startswith("/api/nft/contracts/") and not path.endswith("/move"):
            parts = path.split("/")
            if len(parts) == 6:
                contract_id = parts[-1]
                c = social_store.get_nft_contract(contract_id)
                _json(self, {"ok": bool(c), "contract": c} if c else {"ok": False, "error": "not found"}, 200 if c else 404)
                return

        if path.startswith("/api/nft/contracts/") and path.endswith("/move"):
            contract_id = path.split("/")[-2]
            code = social_store.generate_move_contract(contract_id, user_id)
            if not code:
                _json(self, {"ok": False, "error": "not found or not authorized"}, 404)
                return
            _json(self, {"ok": True, "contract_id": contract_id, "move_code": code})
            return

        if path == "/api/nft/tiers":
            contract_id = qs.get("contract_id", [None])[0]
            if not contract_id:
                _json(self, {"ok": False, "error": "contract_id required"}, 400)
                return
            _json(self, {"ok": True, "tiers": social_store.list_nft_tiers(contract_id)})
            return

        if path == "/api/nft/memberships":
            owner_id = qs.get("owner_id", [user_id])[0]
            contract_id = qs.get("contract_id", [None])[0]
            _json(self, {"ok": True, "memberships": social_store.list_nft_memberships(owner_id=owner_id, contract_id=contract_id)})
            return

        if path == "/api/nft/cam_time/balance":
            target = qs.get("user_id", [user_id])[0]
            bal = social_store.get_cam_time_balance(target)
            _json(self, {"ok": True, "user_id": target, "cam_time_balance": bal})
            return

        if path == "/api/nft/cam_time/sessions":
            target = qs.get("user_id", [user_id])[0]
            limit = int(qs.get("limit", ["50"])[0])
            _json(self, {"ok": True, "sessions": social_store.list_cam_time_sessions(target, limit)})
            return

        if path == "/api/nft/gate/history":
            target = qs.get("user_id", [user_id])[0]
            resource_type = qs.get("resource_type", [None])[0]
            limit = int(qs.get("limit", ["20"])[0])
            _json(self, {"ok": True, "history": social_store.get_gate_history(target, resource_type, limit)})
            return

        _json(self, {"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        body = _read_json(self)
        user_id = body.get("user_id") or _user_from_qs(qs) or "anonymous"

        # ── Users directory + relations writes (2026-08-18) ──
        if path == "/api/socials/users/sync":
            # Called by the identity server on register/profile change.
            uid = body.get("user_id")
            if not uid:
                _json(self, {"ok": False, "error": "user_id required"}, 400)
                return
            _json(self, social_store.upsert_user(
                uid, username=body.get("username"), display_name=body.get("display_name"),
                bio=body.get("bio"), avatar_url=body.get("avatar_url")))
            return

        if path == "/api/socials/relations":
            action = body.get("action", "add")
            fid, tid = body.get("follower_id"), body.get("followee_id")
            if not fid or not tid:
                _json(self, {"ok": False, "error": "follower_id and followee_id required"}, 400)
                return
            if action == "remove":
                _json(self, social_store.remove_relation(fid, tid, body.get("kind", "follow"), body.get("clan_id")))
            else:
                _json(self, social_store.add_relation(fid, tid, body.get("kind", "follow"), body.get("clan_id")))
            return

        # ── Clan messaging write (2026-08-18) ──
        if path == "/api/clans/messages":
            _json(self, social_store.post_message(
                user_id, body.get("body"), clan_id=body.get("clan_id"),
                channel=body.get("channel", "general"), recipient_id=body.get("recipient_id")))
            return

        if path == "/api/socials/accounts":
            platform = body.get("platform")
            handle = body.get("handle")
            if not platform or not handle:
                _json(self, {"ok": False, "error": "platform and handle required"}, 400)
                return
            extras = {k: v for k, v in body.items() if k not in ("user_id", "platform", "handle")}
            aid = social_store.add_account(user_id, platform, handle, **extras)
            _json(self, {"ok": True, "account_id": aid})
            return

        if path.startswith("/api/socials/accounts/") and path.endswith("/metrics"):
            account_id = path.split("/")[-2]
            r = social_store.update_metrics(account_id, **body)
            _json(self, r)
            return

        if path == "/api/socials/rules":
            name = body.get("name")
            action = body.get("action")
            if not name or not action:
                _json(self, {"ok": False, "error": "name and action required"}, 400)
                return
            rid = social_store.create_rule(user_id, name, action,
                                             platform=body.get("platform"),
                                             schedule=body.get("schedule"),
                                             template=body.get("template"),
                                             condition=body.get("condition"))
            _json(self, {"ok": True, "rule_id": rid})
            return

        if path == "/api/socials/oauth/callback":
            platform = body.get("platform")
            code = body.get("code")
            redirect = body.get("redirect_uri", "http://127.0.0.1:7805/socials_dashboard.html")
            state = body.get("state", "")
            if not platform or not code:
                _json(self, {"ok": False, "error": "platform and code required"}, 400)
                return
            _json(self, handle_callback(user_id, platform, code, redirect, state))
            return

        if path == "/api/socials/execute":
            platform = body.get("platform")
            if not platform:
                _json(self, {"ok": False, "error": "platform required"}, 400)
                return
            # body already supplied user_id/platform positionally — splatting it
            # raw crashed with duplicate kwargs (2026-08-18, found via blast panel).
            _json(self, execute_post(user_id, platform, **{k: v for k, v in body.items() if k not in ("user_id", "platform")}))
            return

        # ── Monitoring station v2 ────────────────────────────────────────────
        if path == "/api/socials/feed/ingest":
            platform = body.get("platform")
            account_id = body.get("account_id")
            items = body.get("items", [])
            if not platform or not isinstance(items, list):
                _json(self, {"ok": False, "error": "platform and items[] required"}, 400)
                return
            r = feed_aggregator.ingest(user_id, platform, items, account_id=account_id)
            _json(self, r)
            return

        if path == "/api/socials/virality/compute":
            account_id = body.get("account_id")
            campaign_id = body.get("campaign_id")
            if campaign_id:
                r = virality.compute_campaign_score(user_id, campaign_id)
            elif account_id:
                r = virality.compute_account_score(user_id, account_id)
            else:
                results = virality.compute_user_scores(user_id)
                r = {"ok": True, "results": results}
            _json(self, r)
            return

        if path == "/api/socials/campaigns":
            name = body.get("name")
            if not name:
                _json(self, {"ok": False, "error": "name required"}, 400)
                return
            cid = social_store.create_campaign(
                user_id=user_id,
                name=name,
                goal=body.get("goal", "awareness"),
                platforms=body.get("platforms"),
                tags=body.get("tags"),
                target_metrics=body.get("target_metrics"),
                start_at=body.get("start_at"),
                end_at=body.get("end_at"),
            )
            _json(self, {"ok": True, "campaign_id": cid})
            return

        if path.startswith("/api/socials/campaigns/") and path.endswith("/trigger"):
            campaign_id = path.split("/")[-2]
            score = virality.compute_campaign_score(user_id, campaign_id)
            launches = automation_engine.evaluate_rules(user_id, event={
                "campaign_id": campaign_id,
                "trigger": "manual",
                "virality": score.get("virality", 0),
            })
            _json(self, {"ok": True, "score": score, "launches": launches})
            return

        if path == "/api/socials/webhook/" in path:
            platform = path.split("/")[-1]
            r = feed_aggregator.ingest(user_id, platform, body.get("items", []), account_id=body.get("account_id"))
            # Evaluate rules that may fire on this event.
            launches = automation_engine.evaluate_rules(user_id, event={"platform": platform, **body})
            _json(self, {"ok": True, "ingest": r, "launches": launches})
            return

        if path == "/api/socials/automation/run":
            r = automation_engine.run_pass(user_id)
            _json(self, r)
            return

        # ── AI Power Mouse notification floater writes (2026-08-19) ──────────
        if path == "/api/socials/notifications":
            items = body.get("items", [])
            if isinstance(items, list) and items:
                ids = []
                for it in items:
                    nid = social_store.upsert_notification(
                        user_id,
                        platform=it.get("platform", "unknown"),
                        title=it.get("title", ""),
                        body=it.get("body", ""),
                        url=it.get("url", ""),
                        tab_id=it.get("tab_id", ""),
                        account_id=it.get("account_id"),
                        source=it.get("source", "browser_tab"),
                    )
                    ids.append(nid)
                _json(self, {"ok": True, "upserted": len(ids), "ids": ids})
                return
            # single upsert
            nid = social_store.upsert_notification(
                user_id,
                platform=body.get("platform", "unknown"),
                title=body.get("title", ""),
                body=body.get("body", ""),
                url=body.get("url", ""),
                tab_id=body.get("tab_id", ""),
                account_id=body.get("account_id"),
                source=body.get("source", "browser_tab"),
            )
            _json(self, {"ok": True, "notification_id": nid})
            return

        if path == "/api/socials/agent/launch":
            r = automation_engine.launch_agent(
                user_id=user_id,
                task=body.get("task", "Social monitoring agent"),
                context=body.get("context", {}),
                trigger_event=body.get("trigger_event", "manual"),
                account_id=body.get("account_id"),
                post_id=body.get("post_id"),
                campaign_id=body.get("campaign_id"),
            )
            _json(self, r)
            return

        # ── Creator Hub writes (2026-08-19) ────────────────────────────────────
        if path == "/api/creator/tiers":
            name = body.get("name")
            if not name:
                _json(self, {"ok": False, "error": "name required"}, 400)
                return
            tid = social_store.create_tier(
                creator_id=user_id,
                name=name,
                price=body.get("price", 0),
                currency=body.get("currency", "USD"),
                perks=body.get("perks"),
                scope=body.get("scope", 1),
            )
            _json(self, {"ok": True, "tier_id": tid})
            return

        if path == "/api/creator/subscriptions":
            creator_id = body.get("creator_id")
            tier_id = body.get("tier_id")
            if not creator_id or not tier_id:
                _json(self, {"ok": False, "error": "creator_id and tier_id required"}, 400)
                return
            r = social_store.subscribe(user_id, creator_id, tier_id, expires_at=body.get("expires_at"))
            # Emit notification to creator
            social_store.create_notification(creator_id, "subscription", f"New subscriber: {user_id}", related_id=user_id)
            _json(self, r)
            return

        if path == "/api/creator/tips":
            to_user = body.get("to_user")
            amount = body.get("amount")
            if not to_user or amount is None:
                _json(self, {"ok": False, "error": "to_user and amount required"}, 400)
                return
            tid = social_store.send_tip(
                from_user=user_id, to_user=to_user,
                amount=float(amount), currency=body.get("currency", "USD"),
                post_id=body.get("post_id"), message=body.get("message"),
            )
            social_store.create_notification(to_user, "tip", f"You received a ${amount} tip", related_id=tid)
            _json(self, {"ok": True, "tip_id": tid})
            return

        if path == "/api/creator/stories":
            sid = social_store.create_story(
                user_id=user_id,
                media_urls=body.get("media_urls", []),
                caption=body.get("caption", ""),
            )
            _json(self, {"ok": True, "story_id": sid})
            return

        if path == "/api/creator/livestreams":
            sid = social_store.create_livestream(
                user_id=user_id,
                title=body.get("title", ""),
                stream_key=body.get("stream_key"),
                tier_required=body.get("tier_required"),
            )
            _json(self, {"ok": True, "stream_id": sid})
            return

        if path == "/api/creator/notifications":
            notif_id = body.get("notif_id")
            if notif_id:
                _json(self, social_store.mark_notification_read(notif_id, user_id))
                return
            # Fallback: mark all as read
            # (No bulk endpoint in store; iterate or add later. For now just mark one.)
            _json(self, {"ok": False, "error": "notif_id required"}, 400)
            return

        if path == "/api/creator/comments":
            post_id = body.get("post_id")
            cbody = body.get("body", "").strip()
            if not post_id or not cbody:
                _json(self, {"ok": False, "error": "post_id and body required"}, 400)
                return
            cid = social_store.post_comment(post_id, user_id, cbody, parent_id=body.get("parent_id"))
            _json(self, {"ok": True, "comment_id": cid})
            return

        # ── NFT Membership Builder writes (2026-08-19) ─────────────────────
        if path == "/api/nft/contracts":
            name = body.get("name")
            symbol = body.get("symbol")
            if not name or not symbol:
                _json(self, {"ok": False, "error": "name and symbol required"}, 400)
                return
            cid = social_store.create_nft_contract(
                creator_id=user_id, name=name, symbol=symbol,
                chain=body.get("chain", "sui"), move_code=body.get("move_code")
            )
            _json(self, {"ok": True, "contract_id": cid})
            return

        if path == "/api/nft/tiers":
            contract_id = body.get("contract_id")
            tier_level = body.get("tier_level")
            name = body.get("name")
            if not contract_id or tier_level is None or not name:
                _json(self, {"ok": False, "error": "contract_id, tier_level, and name required"}, 400)
                return
            tid = social_store.create_nft_tier(
                contract_id=contract_id, creator_id=user_id, tier_level=int(tier_level), name=name,
                price=body.get("price", 0), currency=body.get("currency", "USD"),
                duration_days=body.get("duration_days", 30),
                cam_time_earn_rate=body.get("cam_time_earn_rate", 0),
                cam_time_burn_rate=body.get("cam_time_burn_rate", 0),
                access_flags=body.get("access_flags")
            )
            _json(self, {"ok": True, "tier_id": tid})
            return

        if path == "/api/nft/mint":
            contract_id = body.get("contract_id")
            owner_id = body.get("owner_id", user_id)
            tier_level = body.get("tier_level")
            if not contract_id or tier_level is None:
                _json(self, {"ok": False, "error": "contract_id and tier_level required"}, 400)
                return
            tid = social_store.mint_nft_membership(
                contract_id=contract_id, owner_id=owner_id,
                tier_level=int(tier_level), duration_days=body.get("duration_days", 30)
            )
            _json(self, {"ok": True, "token_id": tid})
            return

        if path == "/api/nft/check":
            target = body.get("user_id", user_id)
            resource_type = body.get("resource_type")
            if not resource_type:
                _json(self, {"ok": False, "error": "resource_type required"}, 400)
                return
            r = social_store.evaluate_gate(
                user_id=target, resource_type=resource_type,
                resource_id=body.get("resource_id"),
                required_tier=body.get("required_tier", 0),
                required_cam_time=body.get("required_cam_time", 0)
            )
            _json(self, r)
            return

        if path == "/api/nft/cam_time/earn":
            target = body.get("user_id", user_id)
            minutes = body.get("minutes")
            if minutes is None:
                _json(self, {"ok": False, "error": "minutes required"}, 400)
                return
            sid = social_store.earn_cam_time(target, float(minutes), stream_id=body.get("stream_id"))
            _json(self, {"ok": True, "session_id": sid})
            return

        if path == "/api/nft/cam_time/burn":
            target = body.get("user_id", user_id)
            minutes = body.get("minutes")
            if minutes is None:
                _json(self, {"ok": False, "error": "minutes required"}, 400)
                return
            r = social_store.burn_cam_time(target, float(minutes), session_id_ref=body.get("session_id_ref"))
            _json(self, r)
            return

        _json(self, {"error": "not found"}, 404)

    def do_PATCH(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        body = _read_json(self)
        user_id = body.get("user_id") or _user_from_qs(qs) or "anonymous"

        if path.startswith("/api/socials/accounts/"):
            account_id = path.split("/")[-1]
            r = social_store.update_account_metrics(account_id, user_id, {
                "follower_count": body.get("follower_count"),
                "post_count": body.get("post_count"),
                "engagement_rate": body.get("engagement_rate"),
            })
            _json(self, r)
            return

        if path.startswith("/api/socials/rules/"):
            rule_id = path.split("/")[-1]
            status = body.get("status")
            if not status:
                _json(self, {"ok": False, "error": "status required"}, 400)
                return
            r = social_store.update_rule_status(rule_id, user_id, status)
            _json(self, r)
            return

        if path.startswith("/api/socials/campaigns/"):
            rule_id = path.split("/")[-1]
            status = body.get("status")
            score_id = body.get("score_id")
            if not status:
                _json(self, {"ok": False, "error": "status required"}, 400)
                return
            r = social_store.update_campaign_status(rule_id, user_id, status, score_id=score_id)
            _json(self, r)
            return

        # ── AI Power Mouse notification floater PATCH (2026-08-19) ──────────
        if path.startswith("/api/socials/notifications/") and path.endswith("/read"):
            notification_id = path.split("/")[-2]
            r = social_store.mark_social_notification_read(notification_id)
            _json(self, r)
            return

        # ── Creator Hub PATCH (2026-08-19) ─────────────────────────────────────
        if path.startswith("/api/creator/livestreams/") and path.endswith("/status"):
            stream_id = path.split("/")[-2]
            status = body.get("status")
            if not status:
                _json(self, {"ok": False, "error": "status required"}, 400)
                return
            _json(self, social_store.update_livestream_status(stream_id, user_id, status))
            return

        if path.startswith("/api/creator/notifications/") and path.endswith("/read"):
            notif_id = path.split("/")[-2]
            _json(self, social_store.mark_notification_read(notif_id, user_id))
            return

        # ── NFT Membership PATCH (2026-08-19) ──────────────────────────────────
        if path.startswith("/api/nft/memberships/") and path.endswith("/extend"):
            token_id = path.split("/")[-2]
            days = body.get("days")
            if days is None:
                _json(self, {"ok": False, "error": "days required"}, 400)
                return
            _json(self, social_store.extend_membership(token_id, int(days)))
            return

        if path.startswith("/api/nft/memberships/") and path.endswith("/status"):
            token_id = path.split("/")[-2]
            status = body.get("status")
            if not status:
                _json(self, {"ok": False, "error": "status required"}, 400)
                return
            _json(self, social_store.update_membership_status(token_id, status))
            return

        _json(self, {"error": "not found"}, 404)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        user_id = _user_from_qs(qs)

        if path.startswith("/api/socials/accounts/"):
            account_id = path.split("/")[-1]
            r = social_store.remove_account(account_id, user_id)
            _json(self, r)
            return

        if path.startswith("/api/socials/campaigns/"):
            campaign_id = path.split("/")[-1]
            with social_store._conn() as db:
                row = db.execute("SELECT user_id FROM campaigns WHERE campaign_id=?", (campaign_id,)).fetchone()
                if not row or row[0] != user_id:
                    _json(self, {"ok": False, "error": "not authorized"}, 403)
                    return
                db.execute("DELETE FROM campaigns WHERE campaign_id=?", (campaign_id,))
                db.commit()
            _json(self, {"ok": True, "deleted": campaign_id})
            return

        # ── Creator Hub DELETE (2026-08-19) ────────────────────────────────────
        if path.startswith("/api/creator/tiers/"):
            tier_id = path.split("/")[-1]
            _json(self, social_store.delete_tier(tier_id, user_id))
            return

        # ── NFT Membership DELETE (2026-08-19) ─────────────────────────────
        if path.startswith("/api/nft/contracts/"):
            contract_id = path.split("/")[-1]
            _json(self, social_store.delete_nft_contract(contract_id, user_id))
            return

        if path.startswith("/api/nft/tiers/"):
            tier_id = path.split("/")[-1]
            _json(self, social_store.delete_nft_tier(tier_id, user_id))
            return

        _json(self, {"error": "not found"}, 404)


def serve(port=DEFAULT_PORT):
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"[socials] serving on http://127.0.0.1:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[socials] shutting down")
        server.shutdown()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Socials hub HTTP server")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    serve(args.port)
