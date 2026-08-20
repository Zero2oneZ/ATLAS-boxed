"""model_zoo/hardware.py — GPU detection + VRAM estimation + compatibility scoring.

Never raises — failures return empty / unknown safely.
"""
from __future__ import annotations

import json, os, re, subprocess

ATLAS = os.environ.get("ATLAS", "/data/Projects/ATLAS")
OLLAMA_MODELS_JSONL = f"{ATLAS}/ollama/models.jsonl"


def detect_gpus() -> list[dict]:
    """→ [{name, total_gb, free_gb, util_pct}] — live snapshot."""
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.free,utilization.gpu",
             "--format=csv,noheader,nounits"],
            text=True, timeout=5
        )
        gpus = []
        for ln in out.strip().splitlines():
            parts = [p.strip() for p in ln.split(",")]
            if len(parts) >= 3:
                gpus.append({
                    "name": parts[0],
                    "total_gb": round(float(parts[1]) / 1024, 1),
                    "free_gb": round(float(parts[2]) / 1024, 1),
                    "util_pct": int(float(parts[3])) if len(parts) > 3 else 0,
                })
        return gpus
    except Exception:
        return []


def _known_vram(model_id: str) -> float | None:
    """Lookup exact VRAM from ollama/models.jsonl if present."""
    try:
        with open(OLLAMA_MODELS_JSONL, "r", encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                rec = json.loads(ln)
                if rec.get("model") == model_id and not rec.get("cloud"):
                    v = rec.get("vram_gb")
                    if v:
                        return float(v)
    except Exception:
        pass
    return None


def _parse_size_from_name(model_id: str) -> float | None:
    """Try to infer parameter count from model id string, e.g. qwen3.5:27b -> 27."""
    # Pattern: digits followed by optional 'b' at end of tag
    m = re.search(r"(\d+)(?:\.\d+)?[bB]$", model_id.split(":")[-1])
    if m:
        return float(m.group(1))
    # Pattern: embed / tiny / small naming
    low = model_id.lower()
    if "0.5b" in low:
        return 0.5
    if "0.8b" in low or "1b" in low:
        return 1.0
    if "1.5b" in low:
        return 1.5
    if "2b" in low:
        return 2.0
    if "3b" in low:
        return 3.0
    if "7b" in low:
        return 7.0
    if "8b" in low:
        return 8.0
    if "9b" in low:
        return 9.0
    if "12b" in low:
        return 12.0
    if "14b" in low:
        return 14.0
    if "15b" in low:
        return 15.0
    if "20b" in low:
        return 20.0
    if "27b" in low:
        return 27.0
    if "30b" in low:
        return 30.0
    if "32b" in low:
        return 32.0
    if "34b" in low:
        return 34.0
    if "40b" in low:
        return 40.0
    if "70b" in low:
        return 70.0
    if "120b" in low:
        return 120.0
    if "235b" in low:
        return 235.0
    if "397b" in low:
        return 397.0
    return None


def estimate_vram(model_id: str, param_b: float | None = None, quant: str = "Q4_K_M") -> float:
    """Return estimated VRAM in GB. Never raises."""
    known = _known_vram(model_id)
    if known is not None:
        return known
    # Infer from name if param_b not provided
    pb = param_b or _parse_size_from_name(model_id)
    if pb is None:
        return 4.0  # default guess
    # Heuristic: Q4_K_M ≈ 0.6 GB per billion params (conservative)
    # Q8_0 ≈ 1.0 GB per B, fp16 ≈ 2.0 GB per B
    q_mult = {"Q4_K_M": 0.6, "Q4_0": 0.5, "Q5_K_M": 0.7, "Q6_K": 0.8,
              "Q8_0": 1.0, "fp16": 2.0, "fp32": 4.0}.get(quant, 0.6)
    return round(pb * q_mult, 1)


def compatibility(model: dict, gpus: list[dict] | None = None) -> dict:
    """Given a catalog row + live GPUs, return compatibility verdict.

    model dict must have at least 'model_id', 'vram_gb' (or we estimate),
    'size_gb', 'source'.

    Returns: {"status":"ok|warn|no", "reason":str, "need_gb":float, "free_gb":float,
                "gpu_name":str, "headroom_gb":float}
    """
    gpus = gpus or detect_gpus()
    if not gpus:
        return {"status": "unknown", "reason": "no GPU detected", "need_gb": 0,
                "free_gb": 0, "gpu_name": "?", "headroom_gb": 0}

    need = model.get("vram_gb", 0)
    if not need:
        need = estimate_vram(model.get("model_id", ""))

    # Pick the GPU with the most free VRAM (simple load-balancing heuristic)
    best = max(gpus, key=lambda g: g["free_gb"])
    free = best["free_gb"]
    total = best["total_gb"]
    headroom = free - need

    # Governor headroom policy (from gpu-guard.py / governor.json)
    HEADROOM_GB = 3.0

    if headroom >= HEADROOM_GB:
        status = "ok"
        reason = f"fits on {best['name']} ({free}GB free, needs ~{need}GB)"
    elif headroom >= 0:
        status = "warn"
        reason = f"tight fit on {best['name']} ({free}GB free, needs ~{need}GB)"
    else:
        status = "no"
        reason = f"oversized for {best['name']} ({free}GB free, needs ~{need}GB)"

    return {
        "status": status,
        "reason": reason,
        "need_gb": need,
        "free_gb": free,
        "gpu_name": best["name"],
        "headroom_gb": round(headroom, 1),
    }


def hardware_snapshot() -> dict:
    """Full system GPU snapshot for the UI header panel."""
    gpus = detect_gpus()
    return {
        "gpus": gpus,
        "gpu_count": len(gpus),
        "total_vram_gb": round(sum(g["total_gb"] for g in gpus), 1),
        "free_vram_gb": round(sum(g["free_gb"] for g in gpus), 1),
        "ok": bool(gpus),
    }
