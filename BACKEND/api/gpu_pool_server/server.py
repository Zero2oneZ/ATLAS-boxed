#!/data/Projects/ATLAS/.venv/bin/python3
"""gpu_pool_server/server.py — GPU inference pool API + Model Zoo.

Port :7830

API surface:
  GET  /health
  POST /api/nodes/register          → register a GPU worker
  GET  /api/nodes                   → list nodes
  POST /api/nodes/{id}/heartbeat    → heartbeat
  POST /api/nodes/{id}/status       → set node status
  POST /api/jobs/submit             → submit inference job
  POST /api/jobs/claim              → worker claims oldest queued job
  POST /api/jobs/{id}/complete      → worker posts result
  GET  /api/jobs/{id}               → get job status + result
  GET  /api/jobs                    → list jobs

  # Model Zoo (added 2026-08-03)
  GET  /api/models                  → list catalog with hardware overlay
  GET  /api/models/search           → search HF + Ollama
  POST /api/models/pull             → queue download
  POST /api/models/rescan           → full local rescan
  DELETE /api/models/{id}           → remove local model
  GET  /api/models/hardware         → live GPU snapshot
  GET  /api/models/downloads        → download queue
  GET  /api/models/categories       → category counts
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

sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "gpu_pool"))
sys.path.insert(0, str(ATLAS / "BACKEND" / "logic" / "model_zoo"))
import pool_store
import store as model_store
import hardware as model_hardware
import sources as model_sources

DEFAULT_PORT = 7830
VERSION = "0.2.0"


def _json(handler, data, status=200):
    body = json.dumps(data, indent=2, default=str).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    handler.wfile.write(body)


def _read_body(handler) -> bytes:
    length = int(handler.headers.get("Content-Length", "0"))
    return handler.rfile.read(length) if length > 0 else b""


def _parse_body(handler) -> dict:
    body = _read_body(handler)
    if not body:
        return {}
    try:
        return json.loads(body.decode("utf-8"))
    except Exception:
        return {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[gpu_pool] {self.address_string()} - {fmt % args}")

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

        if path == "/health":
            _json(self, {"ok": True, "version": VERSION, "port": DEFAULT_PORT, "service": "gpu_pool"})
            return

        if path == "/api/nodes":
            rows = pool_store.list_nodes(status=qs.get("status", [None])[0])
            _json(self, {"ok": True, "nodes": rows})
            return

        if path.startswith("/api/jobs/") and len(path.split("/")) == 4:
            jid = path.split("/")[-1]
            job = pool_store.get_job(jid)
            if not job:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            _json(self, {"ok": True, "job": job})
            return

        if path == "/api/jobs":
            rows = pool_store.list_jobs(status=qs.get("status", [None])[0],
                                        limit=int(qs.get("limit", ["50"])[0]),
                                        offset=int(qs.get("offset", ["0"])[0]))
            _json(self, {"ok": True, "jobs": rows})
            return

        # ── Model Zoo GET routes ──
        if path == "/api/models":
            rows = model_store.search(
                query=qs.get("query", [None])[0],
                source=qs.get("source", [None])[0],
                category=qs.get("category", [None])[0],
                installed_only=qs.get("installed", ["0"])[0] == "1",
                limit=int(qs.get("limit", ["100"])[0]),
                offset=int(qs.get("offset", ["0"])[0]),
            )
            gpus = model_hardware.detect_gpus()
            for r in rows:
                r["compatibility"] = model_hardware.compatibility(r, gpus)
            _json(self, {"ok": True, "models": rows, "gpu_count": len(gpus)})
            return

        if path == "/api/models/search":
            query = qs.get("query", [""])[0]
            source = qs.get("source", ["all"])[0]
            results = []
            if source in ("all", "huggingface"):
                results.extend(model_sources.search_huggingface(query, limit=20))
            if source in ("all", "ollama"):
                results.extend(model_sources.search_ollama_library(query, limit=20))
            # Overlay compatibility on remote results too (so user sees if they can run it)
            gpus = model_hardware.detect_gpus()
            for r in results:
                r["compatibility"] = model_hardware.compatibility(r, gpus)
            _json(self, {"ok": True, "results": results, "query": query, "source": source})
            return

        if path == "/api/models/hardware":
            _json(self, {"ok": True, **model_hardware.hardware_snapshot()})
            return

        if path == "/api/models/downloads":
            rows = model_store.list_downloads(
                status=qs.get("status", [None])[0],
                limit=int(qs.get("limit", ["50"])[0]),
            )
            _json(self, {"ok": True, "downloads": rows})
            return

        if path == "/api/models/categories":
            _json(self, {"ok": True, "categories": model_store.list_categories()})
            return

        _json(self, {"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        data = _parse_body(self)

        if path == "/api/nodes/register":
            # Foreign-node trust (2026-08-18): once any key exists, registration
            # requires one. Keys issue from localhost only (the owner's hand).
            host = data.get("host", "127.0.0.1")
            foreign = host not in ("127.0.0.1", "localhost", "::1")
            if pool_store.keys_exist() and foreign:
                if not pool_store.validate_node_key(data.get("api_key")):
                    _json(self, {"ok": False, "error": "a valid node api_key is required for foreign registration"}, 403)
                    return
            nid = pool_store.register_node(
                data.get("name"), host,
                port=data.get("port", 11434), gpu_type=data.get("gpu_type", ""),
                vram_gb=data.get("vram_gb", 0),
                vram_total_mb=data.get("vram_total_mb"),
                vram_free_mb=data.get("vram_free_mb"),
                api_key=data.get("api_key"), is_foreign=foreign,
                device_hash=data.get("device_hash"),
                genesis_hash=data.get("genesis_hash"),
                trust_score=data.get("trust_score", 100),
            )
            _json(self, {"ok": True, "node_id": nid, "foreign": foreign})
            return

        if path == "/api/nodes/keys":
            # issue a node key — owner-side only: refuse non-local callers
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                _json(self, {"ok": False, "error": "localhost only"}, 403)
                return
            _json(self, pool_store.issue_node_key(data.get("label", "")))
            return

        if path.startswith("/api/nodes/") and path.endswith("/heartbeat"):
            nid = path.split("/")[-2]
            pool_store.heartbeat_node(nid, last_chain_hash=data.get("last_chain_hash"), vram_free_mb=data.get("vram_free_mb"))
            _json(self, {"ok": True})
            return

        if path.startswith("/api/nodes/") and path.endswith("/handshake"):
            nid = path.split("/")[-2]
            challenge = data.get("challenge")
            response = data.get("response")
            if not challenge or not response:
                _json(self, {"ok": False, "error": "challenge and response required"}, 400)
                return
            node = pool_store.get_node(nid)
            if not node:
                _json(self, {"ok": False, "error": "node not found"}, 404)
                return
            gh = node.get("genesis_hash") or ""
            expected = hashlib.sha256((challenge + gh).encode()).hexdigest()
            if response != expected:
                _json(self, {"ok": False, "error": "handshake failed"}, 403)
                return
            _json(self, {"ok": True, "trust_score": node.get("trust_score", 100)})
            return

        if path.startswith("/api/nodes/") and path.endswith("/status"):
            nid = path.split("/")[-2]
            pool_store.set_node_status(nid, data.get("status", "active"))
            _json(self, {"ok": True})
            return

        if path == "/api/jobs/submit":
            jid = pool_store.submit_job(data.get("model_id"), data.get("prompt"),
                                        system_prompt=data.get("system_prompt", ""),
                                        max_tokens=data.get("max_tokens", 512),
                                        temperature=data.get("temperature", 0.7))
            _json(self, {"ok": True, "job_id": jid, "status": "queued"})
            return

        if path == "/api/jobs/render":
            job_type = data.get("job_type", "comfyui")
            payload = data.get("payload", {})
            model_id = data.get("model_id", "")
            if job_type not in ("comfyui", "blender"):
                _json(self, {"ok": False, "error": "job_type must be comfyui or blender"}, 400)
                return
            jid = pool_store.submit_render_job(job_type, payload, model_id=model_id)
            _json(self, {"ok": True, "job_id": jid, "status": "queued", "job_type": job_type})
            return

        if path == "/api/jobs/claim":
            node_id = data.get("node_id")
            if not node_id:
                _json(self, {"ok": False, "error": "node_id required"}, 400)
                return
            job = pool_store.claim_job(node_id)
            if not job:
                _json(self, {"ok": True, "claimed": None})
                return
            # job-type isolation: foreign nodes only ever see comfyui render jobs
            if job.get("job_type") != "comfyui":
                _nid = None
                try:
                    import sqlite3 as _sq
                    _db = _sq.connect(pool_store.DB_PATH)
                    _r = _db.execute("SELECT is_foreign FROM pool_nodes WHERE node_id=?", (node_id,)).fetchone()
                    _nid = _r[0] if _r else 0
                except Exception:
                    _nid = 0
                if _nid:
                    _json(self, {"ok": True, "claimed": None, "note": "foreign nodes claim comfyui jobs only"})
                    return
            _json(self, {"ok": True, "claimed": job})
            return

        if path.startswith("/api/jobs/") and path.endswith("/complete"):
            jid = path.split("/")[-2]
            # foreign workers can't write our disk — they return files as base64
            files_b64 = data.get("files_b64") or []
            written = []
            if files_b64:
                import base64 as _b64
                out_dir = os.path.join(ATLAS, "MEDIA", "generated", jid)
                os.makedirs(out_dir, exist_ok=True)
                for f in files_b64:
                    fname = os.path.basename(f.get("filename") or "out.bin")
                    try:
                        with open(os.path.join(out_dir, fname), "wb") as fh:
                            fh.write(_b64.b64decode(f.get("data") or ""))
                        written.append(f"MEDIA/generated/{jid}/{fname}")
                    except Exception:
                        pass
            result = data.get("result") or {}
            if written:
                result = {**result, "files": written, "output_dir": f"MEDIA/generated/{jid}"}
            result = json.dumps(result) if result else None
            error = data.get("error")
            pool_store.complete_job(jid, result_json=result, error=error)
            _json(self, {"ok": True, "files_written": len(written)})
            return

        # ── Model Zoo POST routes ──
        if path == "/api/models/pull":
            model_id = data.get("model_id", "")
            source = data.get("source", "ollama")
            if not model_id:
                _json(self, {"ok": False, "error": "model_id required"}, 400)
                return
            if source == "ollama":
                r = model_sources.pull_ollama(model_id)
                _json(self, r)
                return
            if source == "huggingface":
                repo = data.get("repo", "")
                filename = data.get("filename", "")
                if not repo:
                    _json(self, {"ok": False, "error": "repo required for huggingface pull"}, 400)
                    return
                r = model_sources.pull_hf_gguf(repo, filename or None)
                _json(self, r)
                return
            _json(self, {"ok": False, "error": f"unknown source: {source}"}, 400)
            return

        if path == "/api/models/rescan":
            r = model_sources.full_rescan()
            # Also sync atoms/models.json shelf with any new ollama models
            try:
                import urllib.request
                with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=4) as resp:
                    d = json.loads(resp.read().decode("utf-8"))
                ms_path = f"{ATLAS}/atoms/models.json"
                try:
                    ms = json.load(open(ms_path))
                except Exception:
                    ms = {"active": "llama3.2:latest", "models": []}
                have = {m["id"] for m in ms["models"]}
                for m in d.get("models", []):
                    if m["name"] not in have:
                        ms["models"].append({"id": m["name"], "provider": "ollama", "label": m["name"].split(":")[0]})
                json.dump(ms, open(ms_path, "w"), indent=1)
            except Exception:
                pass
            _json(self, {"ok": True, **r})
            return

        _json(self, {"error": "not found"}, 404)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/models/"):
            model_id = path.split("/")[-1]
            row = model_store.get(model_id)
            if not row:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            r = model_sources.remove_local(model_id, row.get("source", ""))
            if r.get("ok"):
                model_store.delete(model_id)
            _json(self, r)
            return

        _json(self, {"error": "not found"}, 404)


def serve(port: int = DEFAULT_PORT):
    pool_store.init_schema()
    model_store.init_schema()
    pool_store.seed_demo()
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"[gpu_pool] serving on http://127.0.0.1:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[gpu_pool] shutting down")
        server.shutdown()


def main():
    ap = argparse.ArgumentParser(description="GPU pool + Model Zoo server")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    serve(args.port)


if __name__ == "__main__":
    main()
