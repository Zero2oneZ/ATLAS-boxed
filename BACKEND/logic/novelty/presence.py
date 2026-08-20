"""novelty/presence.py — the ACTIVE-client gate (2026-08-19).

Tom: "the droplet is basically DDoS-ing the client unless the client is ACTIVE
on that device — we deny service. The network pings the client and awaits the
update; confirmation of changes happens while logged in."

Model: the droplet NEVER pushes into a client. It posts an *intent* (a signed
notice that an update exists). The client, when ACTIVE, pulls. A client that
hasn't heartbeat within the window is asleep — its queue waits, nothing is
delivered, nothing is lost.

Presence proof rides the genesis ratchet: the heartbeat is an HMAC over the
client's current chain link, so "active" means "the live, continuity-proven
device" — not merely a process with a copied token.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
import time
from pathlib import Path

DB_PATH = Path(os.environ.get("PRESENCE_DB", "/data/Projects/ATLAS/stores/presence.sqlite"))
ACTIVE_WINDOW_S = int(os.environ.get("PRESENCE_ACTIVE_WINDOW", "90"))  # heartbeat freshness


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def init():
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS heartbeats (
            device_id TEXT PRIMARY KEY,
            link_hash TEXT NOT NULL,     -- the client's current chain tip
            ts REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS intents (
            intent_id TEXT PRIMARY KEY,
            device_id TEXT NOT NULL,
            kind TEXT NOT NULL,          -- update | merge_suggestion | artifact_ping
            payload TEXT NOT NULL,       -- json
            status TEXT DEFAULT 'pending' CHECK(status IN ('pending','delivered','expired')),
            created_at REAL,
            delivered_at REAL
        );
        CREATE INDEX IF NOT EXISTS idx_intents_device ON intents(device_id, status);
        """)
        db.commit()


def heartbeat(device_id: str, link_hash: str, proof: str, chain_store=None) -> dict:
    """Client says 'I am active' — carries its chain tip. If a chain_store is
    given, the proof (HMAC over the tip) is verified, so presence = the live
    continuity-proven device."""
    if chain_store is not None:
        v = chain_store.verify_proof(link_hash, device_id.encode(), nonce="presence",
                                     hmac_hex=proof, direction="client->presence", ts=None)
        if not v.get("ok"):
            return {"ok": False, "error": "presence proof failed"}
    init()
    with _conn() as db:
        db.execute(
            "INSERT INTO heartbeats (device_id, link_hash, ts) VALUES (?,?,?) "
            "ON CONFLICT(device_id) DO UPDATE SET link_hash=excluded.link_hash, ts=excluded.ts",
            (device_id, link_hash, time.time()))
        db.commit()
    return {"ok": True, "active_window_s": ACTIVE_WINDOW_S}


def is_active(device_id: str) -> bool:
    init()
    with _conn() as db:
        r = db.execute("SELECT ts FROM heartbeats WHERE device_id=?", (device_id,)).fetchone()
    return bool(r and (time.time() - r["ts"]) <= ACTIVE_WINDOW_S)


def post_intent(device_id: str, kind: str, payload: dict) -> dict:
    """The droplet (or frontier model, via the droplet) posts an intent. Never
    delivered to a sleeping device — it waits for the next ACTIVE pull."""
    import json, uuid
    init()
    iid = "in-" + uuid.uuid4().hex[:10]
    with _conn() as db:
        db.execute(
            "INSERT INTO intents (intent_id, device_id, kind, payload, created_at) VALUES (?,?,?,?,?)",
            (iid, device_id, kind, json.dumps(payload), time.time()))
        db.commit()
    return {"ok": True, "intent_id": iid, "deliverable_when": "client_active"}


def pull(device_id: str) -> dict:
    """The ACTIVE client pulls its pending intents. Inactive → denied, nothing
    disclosed (not even whether intents exist)."""
    init()
    if not is_active(device_id):
        return {"ok": False, "error": "inactive — heartbeat first", "denied": True}
    with _conn() as db:
        rows = db.execute(
            "SELECT * FROM intents WHERE device_id=? AND status='pending' ORDER BY created_at",
            (device_id,)).fetchall()
        ids = [r["intent_id"] for r in rows]
        if ids:
            db.execute(
                f"UPDATE intents SET status='delivered', delivered_at=? WHERE intent_id IN ({','.join('?'*len(ids))})",
                (time.time(), *ids))
            db.commit()
    import json
    return {"ok": True, "intents": [
        {"intent_id": r["intent_id"], "kind": r["kind"], "payload": json.loads(r["payload"])}
        for r in rows]}
