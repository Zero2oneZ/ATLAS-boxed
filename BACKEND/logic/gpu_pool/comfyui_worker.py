"""
gpu_pool/comfyui_worker.py — Local ComfyUI job executor.

Polls the GPU pool API for queued comfyui/blender jobs, dispatches to the
local ComfyUI server (:8188), polls for completion, writes outputs to
MEDIA/generated/, and marks jobs complete.

Design:
  - Runs as a daemon (or --once for single pass)
  - Claims one job at a time via POST /api/jobs/claim
  - For comfyui: POST workflow to /prompt, poll /history for progress
  - For blender: subprocess call to blender_dispatch (if available)
  - Output files moved to MEDIA/generated/{job_id}/
  - Job marked complete with output_url

Env:
  COMFYUI_URL  default http://127.0.0.1:8188
  POOL_API     default http://127.0.0.1:7830
  NODE_ID      default local-comfyui-1
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

COMFYUI_URL = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188")
POOL_API = os.environ.get("POOL_API", "http://127.0.0.1:7830")
NODE_ID = os.environ.get("NODE_ID", "local-comfyui-1")
# Foreign mode (2026-08-18): when the pool is remote, results return as base64
# (we can't write the pool's disk). NODE_KEY authenticates the node.
NODE_KEY = os.environ.get("NODE_KEY", "")
_POOL_REMOTE = not POOL_API.startswith("http://127.0.0.1") and not POOL_API.startswith("http://localhost")

ATLAS = Path(__file__).resolve().parents[3]
OUTPUT_DIR = ATLAS / "MEDIA" / "generated"


def _log(msg: str):
    print(f"[comfyui-worker] {msg}")


def _api(method: str, path: str, body: dict | None = None) -> dict:
    url = POOL_API + path
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, method=method,
                                  headers={"Content-Type": "application/json"} if body else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        return {"ok": False, "error": str(e)}


def comfyui_submit(workflow: dict) -> str:
    """Submit a workflow to ComfyUI /prompt. Returns prompt_id."""
    data = json.dumps({"prompt": workflow}).encode()
    req = urllib.request.Request(f"{COMFYUI_URL}/prompt", data=data,
                                  headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        resp = json.loads(r.read().decode())
    return resp.get("prompt_id")


def comfyui_wait(prompt_id: str, timeout_sec: int = 600) -> dict:
    """Poll /history until prompt_id appears or timeout. Returns outputs dict."""
    start = time.time()
    while time.time() - start < timeout_sec:
        try:
            req = urllib.request.Request(f"{COMFYUI_URL}/history", method="GET")
            with urllib.request.urlopen(req, timeout=10) as r:
                history = json.loads(r.read().decode())
            if prompt_id in history:
                return history[prompt_id]
        except Exception:
            pass
        time.sleep(2)
    return {"error": "timeout"}


def comfyui_execute(job: dict) -> dict:
    """Execute a comfyui job. Returns {ok, output_dir, files[]}."""
    payload = job.get("payload", "{}")
    try:
        workflow = json.loads(payload) if isinstance(payload, str) else payload
    except Exception as e:
        return {"ok": False, "error": f"Invalid workflow JSON: {e}"}

    if not workflow:
        return {"ok": False, "error": "Empty workflow"}

    # NIxFlix dag files (WORKFLOWS/nixflix/dag/*.json) carry __comment/__stage/
    # __kind/__pass_chips metadata keys. ComfyUI /prompt validates every top-level
    # key as a node and 400s on them — strip before submit.
    workflow = {k: v for k, v in workflow.items() if not k.startswith("__")}

    prompt_id = comfyui_submit(workflow)
    if not prompt_id:
        return {"ok": False, "error": "ComfyUI /prompt returned no prompt_id"}

    _log(f"Job {job['job_id']}: submitted to ComfyUI, prompt_id={prompt_id}")
    history = comfyui_wait(prompt_id)
    if "error" in history:
        return {"ok": False, "error": history["error"]}

    # Collect output files
    outputs = history.get("outputs", {})
    out_files = []
    job_out = OUTPUT_DIR / job["job_id"]
    job_out.mkdir(parents=True, exist_ok=True)

    for node_id, node_output in outputs.items():
        for key, files in node_output.items():
            if isinstance(files, list):
                for f in files:
                    if isinstance(f, dict) and "filename" in f:
                        src = Path(COMFYUI_URL.replace("http://", "").split(":")[0])  # naive
                        # ComfyUI outputs are in comfyui/outputs/ relative to its working dir
                        # We use a heuristic: try common output paths
                        possible_paths = [
                            # ComfyUI's default output dir is output/ (singular) —
                            # the plural heuristics below predated a real run and
                            # missed every file (2026-08-15 first real generation).
                            Path("/home/tom/models/LTX2.3-Studio/comfyui/output") / f.get("subfolder", "") / f["filename"],
                            Path("/data/Projects/MediaLab/comfyui/output") / f.get("subfolder", "") / f["filename"],
                            Path("/data/Projects/MediaLab/comfyui/outputs") / f["subfolder"] / f["filename"] if f.get("subfolder") else Path("/data/Projects/MediaLab/comfyui/outputs") / f["filename"],
                            Path("/home/tom/models/LTX2.3-Studio/comfyui/outputs") / f["subfolder"] / f["filename"] if f.get("subfolder") else Path("/home/tom/models/LTX2.3-Studio/comfyui/outputs") / f["filename"],
                        ]
                        for src_path in possible_paths:
                            if src_path.exists():
                                dst = job_out / f["filename"]
                                shutil.copy2(src_path, dst)
                                out_files.append(str(dst.relative_to(ATLAS)))
                                break

    if not out_files:
        return {"ok": False, "error": "No output files found after completion"}

    return {"ok": True, "output_dir": str(job_out.relative_to(ATLAS)), "files": out_files}


def blender_execute(job: dict) -> dict:
    """Execute a blender job via blender_dispatch if available."""
    payload = job.get("payload", "{}")
    try:
        scene = json.loads(payload) if isinstance(payload, str) else payload
    except Exception as e:
        return {"ok": False, "error": f"Invalid scene JSON: {e}"}

    dispatch = ATLAS / "bin" / "blender_dispatch"
    if not dispatch.exists():
        return {"ok": False, "error": "blender_dispatch not found in bin/"}

    # blender_dispatch expects specific args — this is a stub
    return {"ok": False, "error": "Blender dispatch not yet wired to job payload"}


def process_job(job: dict) -> dict:
    job_type = job.get("job_type", "comfyui")
    if job_type == "comfyui":
        return comfyui_execute(job)
    elif job_type == "blender":
        return blender_execute(job)
    else:
        return {"ok": False, "error": f"Unknown job_type: {job_type}"}


def worker_loop(once: bool = False):
    # Register / heartbeat this node (carries the node key when set — required
    # once the pool has keys; foreign hosts must key in).
    _reg = {"name": NODE_ID, "host": COMFYUI_URL.split("//")[-1].split(":")[0],
            "port": int(COMFYUI_URL.rsplit(":", 1)[-1]), "gpu_type": "RTX 3090 Ti", "vram_gb": 24}
    if NODE_KEY:
        _reg["api_key"] = NODE_KEY
    _api("POST", "/api/nodes/register", _reg)

    while True:
        _api("POST", f"/api/nodes/{NODE_ID}/heartbeat", {"api_key": NODE_KEY} if NODE_KEY else None)

        # Claim a job
        claim = _api("POST", "/api/jobs/claim", {"node_id": NODE_ID, "api_key": NODE_KEY} if NODE_KEY else {"node_id": NODE_ID})
        if not claim.get("ok") or not claim.get("claimed"):
            if once:
                _log("No jobs queued — exiting (once mode)")
                break
            time.sleep(5)
            continue

        job = claim["claimed"]
        jid = job["job_id"]
        _log(f"Claimed job {jid} ({job.get('job_type')})")

        result = process_job(job)

        if result.get("ok"):
            if _POOL_REMOTE:
                # we can't write the pool's disk — return the files as base64
                import base64 as _b64
                files_b64 = []
                for rel in result["files"]:
                    fp = Path(rel)
                    if not fp.is_absolute():
                        fp = ATLAS / rel
                    try:
                        files_b64.append({"filename": fp.name,
                                          "data": _b64.b64encode(fp.read_bytes()).decode()})
                    except OSError:
                        pass
                _api("POST", f"/api/jobs/{jid}/complete", {
                    "result": {"prompt_id": result.get("prompt_id")},
                    "files_b64": files_b64,
                })
            else:
                _api("POST", f"/api/jobs/{jid}/complete", {
                    "result": {
                        "files": result["files"],
                        "output_dir": result["output_dir"],
                        "prompt_id": result.get("prompt_id"),
                    },
                    "output_url": result["files"][0] if result["files"] else None,
                })
            _log(f"Job {jid} complete — {len(result['files'])} output(s)")
        else:
            _api("POST", f"/api/jobs/{jid}/complete", {"error": result.get("error", "unknown")})
            _log(f"Job {jid} failed: {result.get('error')}")

        if once:
            break

        time.sleep(2)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="ComfyUI GPU pool worker")
    ap.add_argument("--once", action="store_true", help="Process one job and exit")
    ap.add_argument("--node-id", default=NODE_ID, help="Worker node ID")
    args = ap.parse_args()
    NODE_ID = args.node_id
    worker_loop(once=args.once)
