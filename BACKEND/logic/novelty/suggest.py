"""novelty/suggest.py — the frontier-model community pass (2026-08-19).

Tom: "a frontier model makes a pass and suggests a change to the community;
the community pushes the merges from the client while the frontier model
points to the droplet."

Flow:
  1. SUGGEST — a model reads the novelty corpus (recent works, low-novelty
     clusters, gaps) and writes a *suggestion*: "these N works converge; a
     merge/collab/flag would serve." The suggestion is posted to the droplet
     as an intent per affected client (presence-gated — only ACTIVE clients).
  2. DECIDE — the client (the human, through the confirm-gate pattern) sees
     the suggestion and answers: merge / dismiss / fork.
  3. MERGE — the merge is pushed FROM the client; the droplet records it.
     The frontier model never touches content — it points, the community moves.

The model runs local by default (qwen3.5). A frontier pass (kimi/claude) is
allowed ONLY on metadata (titles, purposes, scores) — never raw work bodies —
per the privacy rule from the security pass.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.request
from pathlib import Path

import presence  # same package dir

OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("NOVELTY_SUGGEST_MODEL", "qwen3.5:latest")
DB_PATH = Path(os.environ.get("NOVELTY_DB", "/data/Projects/ATLAS/stores/novelty.sqlite"))


def _conn():
    c = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def _recent_works(limit=40):
    with _conn() as db:
        return [dict(r) for r in db.execute(
            "SELECT work_id, owner, kind, purpose, novelty, nearest FROM works ORDER BY created_at DESC LIMIT ?",
            (limit,)).fetchall()]


def _cluster_hints(works):
    """Cheap convergence signal: works sharing a nearest-neighbor cluster."""
    by_near = {}
    for w in works:
        if w.get("nearest"):
            by_near.setdefault(w["nearest"], []).append(w)
    return {k: v for k, v in by_near.items() if len(v) >= 2}


def suggest(device_ids: list[str] | None = None, model: str | None = None) -> dict:
    """Run one community pass. Posts presence-gated intents to affected clients."""
    works = _recent_works()
    if len(works) < 2:
        return {"ok": True, "suggestions": 0, "note": "corpus too small"}

    clusters = _cluster_hints(works)
    digest = [{
        "work_id": w["work_id"], "kind": w["kind"], "purpose": w.get("purpose", ""),
        "novelty": w.get("novelty"), "near": w.get("nearest"),
    } for w in works]

    system = ("You are the novelty steward of a creator platform. Given recent works "
              "(id/kind/purpose/novelty/nearest), suggest at most 3 community actions: "
              "merge (convergent works), collab (complementary), flag (suspected copy — "
              "LOW novelty AND near-identical purpose). Return json: "
              "{\"suggestions\":[{\"kind\":\"merge|collab|flag\",\"work_ids\":[...],\"why\":\"...\"}]}")
    body = {"model": model or MODEL,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": json.dumps({"works": digest, "clusters": {k: [w["work_id"] for w in v] for k, v in clusters.items()}})}],
            "stream": False, "format": "json", "think": False, "options": {"temperature": 0.3}}
    try:
        req = urllib.request.Request(f"{OLLAMA}/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=120) as r:
            resp = json.loads(r.read().decode())
        msg = resp.get("message", {})
        raw = (msg.get("content") or msg.get("thinking") or "").strip()
        if not raw:
            return {"ok": True, "suggestions": 0, "note": "model returned empty"}
        try:
            out = json.loads(raw)
        except Exception:
            out = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])  # salvage
    except Exception as e:
        return {"ok": False, "error": f"model pass failed: {e}"}

    posted = []
    for s in (out.get("suggestions") or [])[:3]:
        wids = s.get("work_ids") or []
        owners = {w["owner"] for w in works if w["work_id"] in wids and w.get("owner")}
        targets = owners or set(device_ids or [])
        for dev in targets:
            r = presence.post_intent(dev, "merge_suggestion",
                                     {"kind": s.get("kind"), "work_ids": wids, "why": s.get("why", "")})
            posted.append(r.get("intent_id"))
    return {"ok": True, "suggestions": len(posted), "clusters_seen": len(clusters)}
