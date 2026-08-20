"""compute_router/router.py — dispatch loop + circuit breakers.

Route inference/render/comfy jobs to the best worker based on:
  1. Capability match (GPU VRAM, model cached, pipeline supported)
  2. Trust score ≥ threshold
  3. Score = (trust * vram_free) / latency_class_multiplier
"""
from __future__ import annotations

import json, os, time
from typing import Optional

from .registry import Registry

# Circuit-breaker thresholds
FAILURE_RATE_THRESHOLD = 0.20   # 20% in last 10 jobs → drain
STALE_HEARTBEAT_SEC = 90
MAX_CONCURRENT_JOBS = 2         # per GPU; overriden by worker caps
TRUST_PENALTY = -10
TRUST_REWARD = 1

_LATENCY_MULTIPLIER = {
    "local": 1,
    "regional": 2,
    "remote": 5,
}


class Router:
    """Pick workers for jobs."""

    def __init__(self, registry: Optional[Registry] = None):
        self.reg = registry or Registry()

    # ── matching ──

    @staticmethod
    def _matches(caps: dict, job: dict) -> bool:
        """Check if a worker can handle a job."""
        gpus = caps.get("gpus", [])
        total_vram = sum(g.get("vram_free_mb", 0) for g in gpus)
        if total_vram < job.get("vram_estimate_mb", 0):
            return False
        if job.get("pipeline") and job["pipeline"] not in caps.get("pipelines", []):
            return False
        if job.get("model_id") and job["model_id"] not in caps.get("models_cached", []):
            # allow if worker can pull — not a hard gate for v1
            pass
        return True

    @staticmethod
    def _score(caps: dict, trust: int) -> float:
        """Higher is better."""
        gpus = caps.get("gpus", [])
        total_vram = sum(g.get("vram_free_mb", 0) for g in gpus)
        lat_class = caps.get("latency_class", "regional")
        lat_mul = _LATENCY_MULTIPLIER.get(lat_class, 2)
        return (trust * max(total_vram, 1)) / lat_mul

    def candidates(self, job: dict) -> list[dict]:
        """Return workers sorted by score descending."""
        out = []
        for w in self.reg.list_active():
            caps = w.get("caps", {})
            if not self._matches(caps, job):
                continue
            # circuit breaker: failure rate
            fr = self.reg.recent_failure_rate(w["node_id"])
            if fr >= FAILURE_RATE_THRESHOLD:
                self.reg.drain(w["node_id"])
                continue
            # circuit breaker: stale heartbeat already filtered in list_active
            score = self._score(caps, w.get("trust_score", 100))
            out.append({**w, "_score": score, "_failure_rate": fr})
        out.sort(key=lambda x: x["_score"], reverse=True)
        return out

    def route(self, job: dict) -> Optional[str]:
        """Pick the best node_id for a job. Returns None if no worker available."""
        cands = self.candidates(job)
        if not cands:
            return None
        winner = cands[0]
        self.reg.record_job(winner["node_id"], job.get("job_id", "unknown"),
                            vram_mb=job.get("vram_estimate_mb", 0))
        return winner["node_id"]

    # ── result handling ──

    def complete(self, node_id: str, job_id: str, ok: bool):
        """Call when a job finishes. Updates trust + job history."""
        self.reg.finish_job(node_id, job_id, ok)
        if ok:
            self.reg.reward(node_id, TRUST_REWARD)
        else:
            self.reg.penalize(node_id, TRUST_PENALTY)
            # auto-drain if failure rate crosses threshold after this failure
            fr = self.reg.recent_failure_rate(node_id)
            if fr >= FAILURE_RATE_THRESHOLD:
                self.reg.drain(node_id)

    # ── sweep stale workers ──

    def sweep(self) -> list[str]:
        """Mark workers with stale heartbeats as offline. Returns affected node_ids."""
        cutoff = int(time.time()) - STALE_HEARTBEAT_SEC
        # list_active already filters by 120s, but we want explicit offline marking
        affected = []
        for w in self.reg.list_active():
            if w["last_heartbeat"] < cutoff:
                self.reg.offline(w["node_id"])
                affected.append(w["node_id"])
        return affected
