"""vote_cache.py — Vote queue + rate-limited distributor for Lyv Realty voter.

One vote per endpoint per hour. Votes are queued, cached, and distributed
on a rolling cooldown clock. The distributor thread wakes every second to
check if any endpoint's cooldown has expired and sends the next queued vote.

Tables (in stores/lyv.sqlite):
  lyv_vote_queue     — pending/sent/done/failed votes
  lyv_vote_cooldowns — per-endpoint rate-limit clock
"""
from __future__ import annotations

import datetime
import json
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores"
DB_PATH = DB_DIR / "lyv.sqlite"
VOTE_SCRIPT = ATLAS / "bin" / "lyv_vote"

COOLDOWN_SECONDS = 3600  # 1 hour per endpoint


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now_ts() -> float:
    return datetime.datetime.now(datetime.timezone.utc).timestamp()


def _conn() -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH))
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    c.row_factory = sqlite3.Row
    return c


def init_schema():
    """Idempotent schema creation."""
    with _conn() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS lyv_vote_queue (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                endpoint_id TEXT    NOT NULL,
                created_at  TEXT    NOT NULL,
                status      TEXT    NOT NULL DEFAULT 'queued',
                sent_at     TEXT,
                result      TEXT
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS lyv_vote_cooldowns (
                endpoint_id  TEXT PRIMARY KEY,
                last_vote_at TEXT,
                next_vote_at TEXT
            )
        """)


# ── Queue operations ──────────────────────────────────────────────


def enqueue(endpoint_id: str) -> dict:
    """Add a vote to the queue for the given endpoint. Returns the queued row."""
    with _conn() as db:
        cur = db.execute(
            "INSERT INTO lyv_vote_queue (endpoint_id, created_at, status) VALUES (?, ?, 'queued')",
            (endpoint_id, _now()),
        )
        db.commit()
        row = db.execute("SELECT * FROM lyv_vote_queue WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def get_queue_status(endpoint_id: str | None = None) -> dict:
    """Return queue stats: counts by status, per-endpoint cooldowns, next ready time."""
    with _conn() as db:
        if endpoint_id:
            queued = db.execute(
                "SELECT COUNT(*) as c FROM lyv_vote_queue WHERE endpoint_id = ? AND status = 'queued'",
                (endpoint_id,),
            ).fetchone()["c"]
            total = db.execute(
                "SELECT COUNT(*) as c FROM lyv_vote_queue WHERE endpoint_id = ?",
                (endpoint_id,),
            ).fetchone()["c"]
            cooldown = db.execute(
                "SELECT * FROM lyv_vote_cooldowns WHERE endpoint_id = ?",
                (endpoint_id,),
            ).fetchone()
        else:
            queued = db.execute(
                "SELECT COUNT(*) as c FROM lyv_vote_queue WHERE status = 'queued'"
            ).fetchone()["c"]
            total = db.execute("SELECT COUNT(*) as c FROM lyv_vote_queue").fetchone()["c"]
            cooldown = None

    now_ts = _now_ts()
    cooldowns = []
    with _conn() as db:
        for row in db.execute("SELECT * FROM lyv_vote_cooldowns ORDER BY endpoint_id"):
            cd = dict(row)
            next_at = cd.get("next_vote_at")
            if next_at:
                try:
                    next_ts = datetime.datetime.fromisoformat(next_at).timestamp()
                    cd["seconds_remaining"] = max(0, int(next_ts - now_ts))
                except Exception:
                    cd["seconds_remaining"] = 0
            else:
                cd["seconds_remaining"] = 0
            cd["can_vote"] = cd["seconds_remaining"] == 0
            cooldowns.append(cd)

    return {
        "queued": queued,
        "total": total,
        "cooldowns": cooldowns,
        "cooldown_seconds": COOLDOWN_SECONDS,
        "now": _now(),
    }


def get_next_ready() -> dict | None:
    """Return the next queued vote whose endpoint cooldown has expired, or None."""
    now_ts = _now_ts()
    with _conn() as db:
        # Find queued votes
        queued = db.execute(
            "SELECT * FROM lyv_vote_queue WHERE status = 'queued' ORDER BY id ASC"
        ).fetchall()

        for vote in queued:
            eid = vote["endpoint_id"]
            cd = db.execute(
                "SELECT * FROM lyv_vote_cooldowns WHERE endpoint_id = ?", (eid,)
            ).fetchone()

            if cd is None:
                # No cooldown record — this endpoint has never voted, it's ready
                return dict(vote)

            next_at = cd["next_vote_at"]
            if next_at:
                try:
                    next_ts = datetime.datetime.fromisoformat(next_at).timestamp()
                    if now_ts >= next_ts:
                        return dict(vote)
                except Exception:
                    return dict(vote)
            else:
                return dict(vote)

    return None


def mark_sent(vote_id: int, endpoint_id: str) -> dict:
    """Mark a vote as sent and update the cooldown clock."""
    now = _now()
    next_vote = (
        datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=COOLDOWN_SECONDS)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")

    with _conn() as db:
        db.execute(
            "UPDATE lyv_vote_queue SET status = 'sent', sent_at = ? WHERE id = ?",
            (now, vote_id),
        )
        db.execute(
            """INSERT INTO lyv_vote_cooldowns (endpoint_id, last_vote_at, next_vote_at)
               VALUES (?, ?, ?)
               ON CONFLICT(endpoint_id) DO UPDATE SET last_vote_at=excluded.last_vote_at, next_vote_at=excluded.next_vote_at""",
            (endpoint_id, now, next_vote),
        )
        db.commit()

    return {"ok": True, "vote_id": vote_id, "endpoint_id": endpoint_id, "next_vote_at": next_vote}


def mark_done(vote_id: int, result: str = "") -> dict:
    """Mark a sent vote as done (successful submission)."""
    with _conn() as db:
        db.execute(
            "UPDATE lyv_vote_queue SET status = 'done', result = ? WHERE id = ?",
            (result, vote_id),
        )
        db.commit()
    return {"ok": True, "vote_id": vote_id, "status": "done"}


def mark_failed(vote_id: int, error: str = "") -> dict:
    """Mark a sent vote as failed."""
    with _conn() as db:
        db.execute(
            "UPDATE lyv_vote_queue SET status = 'failed', result = ? WHERE id = ?",
            (error, vote_id),
        )
        db.commit()
    return {"ok": True, "vote_id": vote_id, "status": "failed"}


# ── Background distributor ─────────────────────────────────────────


_distributor_thread: threading.Thread | None = None
_distributor_running = False


def _run_distributor():
    """Background thread: every second, check for ready votes and submit them."""
    global _distributor_running
    _distributor_running = True
    print("[vote_cache] distributor started — 1 vote/hour/endpoint")

    while _distributor_running:
        try:
            vote = get_next_ready()
            if vote:
                vid = vote["id"]
                eid = vote["endpoint_id"]
                print(f"[vote_cache] sending vote #{vid} for endpoint {eid}")

                mark_sent(vid, eid)

                # Run the vote script
                try:
                    result = subprocess.run(
                        [str(VOTE_SCRIPT), "--submit"],
                        capture_output=True,
                        text=True,
                        timeout=60,
                    )
                    output = result.stdout.strip()[-200:] if result.stdout else ""
                    if result.returncode == 0:
                        mark_done(vid, output)
                        print(f"[vote_cache] vote #{vid} done: {output[:80]}")
                    else:
                        mark_failed(vid, f"exit={result.returncode}: {output[:120]}")
                        print(f"[vote_cache] vote #{vid} failed: exit={result.returncode}")
                except subprocess.TimeoutExpired:
                    mark_failed(vid, "timeout after 60s")
                    print(f"[vote_cache] vote #{vid} timeout")
                except Exception as e:
                    mark_failed(vid, str(e)[:200])
                    print(f"[vote_cache] vote #{vid} error: {e}")

        except Exception as e:
            print(f"[vote_cache] distributor error: {e}")

        time.sleep(1)  # tick every second

    print("[vote_cache] distributor stopped")


def start_distributor():
    """Start the background vote distributor thread."""
    global _distributor_thread, _distributor_running
    if _distributor_thread and _distributor_thread.is_alive():
        return  # already running
    _distributor_thread = threading.Thread(target=_run_distributor, daemon=True)
    _distributor_thread.start()


def stop_distributor():
    """Stop the background distributor."""
    global _distributor_running
    _distributor_running = False


# ── Init ───────────────────────────────────────────────────────────

init_schema()
