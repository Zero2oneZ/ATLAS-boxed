"""socials_hub/automation_engine.py — execute automation rules + launch agents.

Rules can fire on:
  - schedule (cron / interval / once)
  - threshold events (virality spike, engagement count, follower milestone)
  - manual trigger
  - incoming webhooks

Agent launch uses the ATLAS bounded-session spawner via /api/session/prepare,
wrapped by token_gate for the confirm step.  For headless rule execution we
use the same endpoint with a system actor and log the launch.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

ATLAS = Path(__file__).resolve().parents[3]
if str(ATLAS / "BACKEND" / "logic" / "socials_hub") not in sys.path:
    sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "socials_hub"))
if str(ATLAS / "BACKEND" / "logic" / "token_gate") not in sys.path:
    sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "token_gate"))

import social_store
import virality
import campaigns as _campaigns
import feed_aggregator

SERVER = os.environ.get("ATLAS_SERVER", "http://127.0.0.1:7000")


def _now() -> int:
    return int(time.time())


def _post_json(endpoint: str, body: dict) -> dict:
    req = urllib.request.Request(
        SERVER + endpoint,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode() or "{}")
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def launch_agent(user_id: str, task: str, context: dict, trigger_event: str = "manual",
                 account_id: str = None, post_id: str = None, campaign_id: str = None,
                 rule_id: str = None) -> dict:
    """Launch a bounded agent session for a social event.

    Uses /api/session/prepare directly (system-initiated, not a human confirm).
    The launch is logged so a human can audit it in the monitoring station.
    """
    launch_id = social_store.log_agent_launch(
        user_id=user_id,
        agent_task=task,
        account_id=account_id,
        post_id=post_id,
        campaign_id=campaign_id,
        rule_id=rule_id,
        trigger_event=trigger_event,
        status="pending",
    )

    body = {
        "task": task,
        "path": "/data/Projects/ATLAS",
        "layer_id": campaign_id or account_id or "socials",
        "case_id": campaign_id or account_id or "",
        "context": context,
    }
    r = _post_json("/api/session/prepare", body)
    ok = bool(r.get("ok", False))

    social_store.update_agent_launch(
        launch_id,
        "running" if ok else "failed",
        result={"prepare_response": r},
    )

    # Emit DCC claim so other systems see the launch.
    try:
        _post_json("/api/control/claim", {
            "kind": "agent_launch",
            "scope": f"socials/{user_id}",
            "data": {
                "launch_id": launch_id,
                "trigger_event": trigger_event,
                "account_id": account_id,
                "post_id": post_id,
                "campaign_id": campaign_id,
                "rule_id": rule_id,
                "task": task,
            },
        })
    except Exception:
        pass

    return {"ok": ok, "launch_id": launch_id, "prepare": r}


def _rule_due(rule: dict) -> bool:
    """Check if a schedule-based rule is due now."""
    schedule = rule.get("schedule") or {}
    stype = schedule.get("type", "interval")
    spec = schedule.get("spec", "")
    last_run = rule.get("last_run_at") or 0
    next_run = rule.get("next_run_at") or 0
    now = _now()

    if next_run and now < next_run:
        return False
    if stype == "once":
        # spec is a Unix timestamp
        try:
            return now >= int(spec) and (last_run == 0)
        except Exception:
            return False
    if stype == "interval":
        # spec in seconds
        try:
            interval = int(spec)
            return (now - last_run) >= interval
        except Exception:
            return False
    # cron: not implemented here; use external cron calling this engine
    return False


def _condition_matches(rule: dict, account: dict = None, post: dict = None,
                       virality_score: dict = None, event: dict = None) -> bool:
    """Evaluate rule condition against current state or a webhook event."""
    condition = rule.get("condition") or {}
    if not condition:
        return True

    # Keyword / hashtag match in post or event body
    keyword = condition.get("keyword") or condition.get("hashtag")
    if keyword:
        hay = ""
        for src in (post, event):
            if src:
                hay += f" {src.get('subject','')} {src.get('body','')} {src.get('text','')}"
        if keyword.lower() not in hay.lower():
            return False

    # Account handle match
    handle = condition.get("account")
    if handle and account:
        if handle.lower() not in (account.get("handle") or "").lower():
            return False

    # Threshold on engagement metrics
    metric = condition.get("metric")
    threshold = condition.get("threshold")
    if metric and threshold is not None:
        value = 0
        if post:
            value = post.get(metric, 0) or 0
        elif virality_score:
            value = virality_score.get("virality", 0)
        elif event:
            value = event.get(metric, 0) or event.get("value", 0) or 0
        try:
            if value < float(threshold):
                return False
        except Exception:
            return False

    return True


def _execute_action(rule: dict, user_id: str, context: dict) -> dict:
    """Run the rule's action."""
    action = rule.get("action")
    template = rule.get("template") or {}
    platform = rule.get("platform")

    if action in ("post", "like", "comment", "dm"):
        # External social actions require credentials; queue them for now.
        return {
            "ok": True,
            "queued": True,
            "note": f"{action} queued for platform {platform} — credential executor not yet wired",
            "template": template,
        }

    if action == "monitor":
        return {"ok": True, "monitor": True, "condition": rule.get("condition")}

    if action == "agent_launch":
        task = template.get("subject") or template.get("task") or f"Social rule '{rule.get('name')}' triggered"
        agent_ctx = {
            "rule_id": rule.get("rule_id"),
            "platform": platform,
            "condition": rule.get("condition"),
            "trigger_context": context,
        }
        return launch_agent(
            user_id=user_id,
            task=task,
            context=agent_ctx,
            trigger_event="threshold",
            rule_id=rule.get("rule_id"),
            account_id=context.get("account_id"),
            post_id=context.get("post_id"),
            campaign_id=context.get("campaign_id"),
        )

    return {"ok": False, "error": f"unknown action: {action}"}


def evaluate_rules(user_id: str, event: dict = None) -> list[dict]:
    """Evaluate all active rules for a user against current state + optional event."""
    rules = social_store.list_rules(user_id, status="active")
    if not rules:
        return []

    accounts = social_store.list_accounts(user_id)
    posts: list[dict] = []
    for account in accounts:
        posts.extend(social_store.list_posts(account["account_id"], limit=20))

    results = []
    for rule in rules:
        # Schedule-based rules
        if rule.get("schedule") and not event:
            if not _rule_due(rule):
                continue

        # Event-driven rules
        if event and not _condition_matches(rule, event=event):
            continue

        # State-based threshold rules
        matched = False
        context: dict = {}
        if not event and rule.get("condition"):
            # Try matching against posts first.
            for post in posts:
                account = next((a for a in accounts if a["account_id"] == post.get("account_id")), None)
                # Only match if platform filter matches.
                if rule.get("platform") and account and account.get("platform") != rule.get("platform"):
                    continue
                v = virality.compute_post_score(user_id, post["post_id"], post.get("platform"))
                if _condition_matches(rule, account=account, post=post, virality_score=v):
                    matched = True
                    context = {"post_id": post["post_id"], "account_id": post.get("account_id"), "virality": v}
                    break

            # Then try account-level virality.
            if not matched:
                for account in accounts:
                    if rule.get("platform") and account.get("platform") != rule.get("platform"):
                        continue
                    v = virality.compute_account_score(user_id, account["account_id"])
                    if _condition_matches(rule, account=account, virality_score=v):
                        matched = True
                        context = {"account_id": account["account_id"], "virality": v}
                        break
        else:
            matched = True

        if not matched:
            continue

        result = _execute_action(rule, user_id, context)

        # Update rule run bookkeeping
        now = _now()
        schedule = rule.get("schedule") or {}
        next_run = None
        if schedule.get("type") == "interval":
            try:
                next_run = now + int(schedule.get("spec", 900))
            except Exception:
                pass
        with social_store._conn() as db:
            if next_run:
                db.execute(
                    "UPDATE automation_rules SET last_run_at=?, next_run_at=?, run_count=run_count+1 WHERE rule_id=?",
                    (now, next_run, rule["rule_id"]),
                )
            else:
                db.execute(
                    "UPDATE automation_rules SET last_run_at=?, run_count=run_count+1 WHERE rule_id=?",
                    (now, rule["rule_id"]),
                )
            db.commit()

        results.append({
            "rule_id": rule.get("rule_id"),
            "name": rule.get("name"),
            "action": rule.get("action"),
            "context": context,
            "result": result,
        })

    return results


def run_pass(user_id: str = None) -> dict:
    """Run one evaluation pass across all users or a single user."""
    social_store._ensure_schema()
    with social_store._conn() as db:
        if user_id:
            rows = db.execute("SELECT DISTINCT user_id FROM social_accounts WHERE user_id=?", (user_id,)).fetchall()
        else:
            rows = db.execute("SELECT DISTINCT user_id FROM social_accounts").fetchall()

    total = {"users": 0, "rules_evaluated": 0, "actions": 0}
    for (uid,) in rows:
        results = evaluate_rules(uid)
        total["users"] += 1
        total["rules_evaluated"] += len(results)
        total["actions"] += sum(1 for r in results if r["result"].get("ok"))

    return {"ok": True, "summary": total}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Social automation engine")
    ap.add_argument("--once", action="store_true", help="run one pass and exit")
    ap.add_argument("--user", help="limit to one user")
    ap.add_argument("--daemon", type=int, metavar="SEC", default=300,
                     help="loop every SEC seconds (default 300 = 5 min)")
    args = ap.parse_args()

    if args.once:
        print(json.dumps(run_pass(args.user), indent=2))
    else:
        print(f"[socials-automation] daemon started — interval {args.daemon}s")
        while True:
            try:
                print(json.dumps(run_pass(args.user), indent=2))
            except Exception as e:
                print(f"[socials-automation] pass crashed: {e}")
            time.sleep(args.daemon)
