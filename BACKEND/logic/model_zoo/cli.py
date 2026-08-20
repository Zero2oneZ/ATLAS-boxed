#!/usr/bin/env python3
"""model_zoo/cli.py — CLI frontend for the Model Zoo API.

Called by bin/model_zoo. No bash quoting issues here.
"""
from __future__ import annotations

import json, sys, urllib.parse, urllib.request

API = "http://127.0.0.1:7830"


def _req(path: str, method: str = "GET", data: dict | None = None) -> dict:
    url = API + path
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(url, data=body, method=method,
                                  headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            return {"ok": False, "error": f"HTTP {e.code}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def status_cmd():
    d = _req("/api/models?installed=1&limit=200")
    hw = _req("/api/models/hardware")
    print("=== Local Models ===")
    for m in d.get("models", []):
        c = m.get("compatibility", {})
        status = c.get("status", "?")
        badge = {"ok": "🟢", "warn": "🟡", "no": "🔴", "unknown": "⚪"}.get(status, "?")
        need = c.get("need_gb", "?")
        free = c.get("free_gb", "?")
        cat = m.get("category", "general")
        size = m.get("size_gb", 0)
        src = m.get("source", "?")
        print(f"{badge} {m.get('model_id',''):40s}  {src:12s}  {cat:10s}  {size:6.1f}GB  needs {need}GB  (free {free}GB)")
    print("")
    print("=== GPU Snapshot ===")
    for g in hw.get("gpus", []):
        print(f"  {g['name']}  {g['total_gb']}GB total  {g['free_gb']}GB free  {g['util_pct']}% util")


def rescan_cmd():
    d = _req("/api/models/rescan", method="POST")
    if d.get("ok"):
        print(f"Rescanned: +{len(d.get('added', []))} new, -{len(d.get('removed', []))} gone, total {d.get('total', 0)}")
    else:
        print("Rescan failed:", d.get("error"))


def search_cmd(query: str, source: str = "all"):
    src_param = "all" if source == "local" else source
    d = _req(f"/api/models/search?query={urllib.parse.quote(query)}&source={src_param}")
    for m in d.get("results", []):
        c = m.get("compatibility", {})
        badge = {"ok": "🟢", "warn": "🟡", "no": "🔴", "unknown": "⚪"}.get(c.get("status"), "?")
        size = m.get("size_gb", 0)
        likes = m.get("likes", "")
        likes_str = f"  ♥ {likes}" if likes else ""
        print(f"{badge} {m.get('model_id',''):50s}  {m.get('source',''):12s}  {m.get('category','general'):10s}  {size:6.1f}GB{likes_str}")


def pull_cmd(model_id: str, source: str, repo: str = "", filename: str = ""):
    body: dict = {"model_id": model_id, "source": source}
    if source == "huggingface":
        body["repo"] = repo
        body["filename"] = filename
    d = _req("/api/models/pull", method="POST", data=body)
    if d.get("ok"):
        print(f"Queued {d.get('dl_id','')}  status={d.get('status','?')}")
    else:
        print("Pull failed:", d.get("error"))


def rm_cmd(model_id: str):
    d = _req(f"/api/models/{model_id}", method="DELETE")
    print("Removed" if d.get("ok") else f"Failed: {d.get('error')}")


def hardware_cmd():
    d = _req("/api/models/hardware")
    print(f"GPUs: {d.get('gpu_count',0)}  total VRAM: {d.get('total_vram_gb',0)}GB  free: {d.get('free_vram_gb',0)}GB")
    for g in d.get("gpus", []):
        print(f"  {g['name']}  {g['total_gb']}GB total  {g['free_gb']}GB free  {g['util_pct']}% util")


def categories_cmd():
    d = _req("/api/models/categories")
    for c in d.get("categories", []):
        print(f"{c.get('category',''):15s}  {c.get('installed_count',0)} installed / {c.get('count',0)} known")


def downloads_cmd():
    d = _req("/api/models/downloads?limit=20")
    rows = d.get("downloads", [])
    if not rows:
        print("No active downloads.")
        return
    for dl in rows:
        pct = dl.get("progress", 0) * 100
        print(f"{dl.get('dl_id','')}  {dl.get('model_id',''):40s}  {dl.get('source',''):12s}  {pct:5.1f}%  {dl.get('status','')}")


def usage():
    print("""Usage: model_zoo <cmd> [args]

Commands:
  status                Show local models + GPU compatibility table
  rescan                Full rescan of ollama + filesystem models
  search <query>        Search HuggingFace + Ollama library
    --hf                Search only HuggingFace
    --ollama            Search only Ollama library
  pull <model_id>       Queue a download
    --source ollama|hf  Source (default: ollama)
    --repo <repo>       HF repo id (required for hf source)
    --file <file>       HF filename (optional, auto-detects GGUF)
  rm <model_id>         Remove a local model
  hardware              Live GPU snapshot
  categories            List categories + counts
  downloads             Show active download queue
""")


def main():
    if len(sys.argv) < 2:
        usage()
        sys.exit(1)
    cmd = sys.argv[1]
    args = sys.argv[2:]

    if cmd == "status":
        status_cmd()
    elif cmd == "rescan":
        rescan_cmd()
    elif cmd == "search":
        query = args[0] if args else ""
        source = "all"
        i = 1
        while i < len(args):
            if args[i] == "--hf":
                source = "huggingface"
                i += 1
            elif args[i] == "--ollama":
                source = "ollama"
                i += 1
            else:
                i += 1
        search_cmd(query, source)
    elif cmd == "pull":
        model_id = ""
        source = "ollama"
        repo = ""
        filename = ""
        i = 0
        while i < len(args):
            if args[i] == "--source" and i + 1 < len(args):
                source = args[i + 1]
                i += 2
            elif args[i] == "--repo" and i + 1 < len(args):
                repo = args[i + 1]
                i += 2
            elif args[i] == "--file" and i + 1 < len(args):
                filename = args[i + 1]
                i += 2
            else:
                if not model_id:
                    model_id = args[i]
                i += 1
        if not model_id:
            print("model_id required")
            sys.exit(1)
        pull_cmd(model_id, source, repo, filename)
    elif cmd == "rm":
        if not args:
            print("model_id required")
            sys.exit(1)
        rm_cmd(args[0])
    elif cmd == "hardware":
        hardware_cmd()
    elif cmd == "categories":
        categories_cmd()
    elif cmd == "downloads":
        downloads_cmd()
    elif cmd in ("help", "--help", "-h"):
        usage()
    else:
        print(f"Unknown command: {cmd}")
        usage()
        sys.exit(1)


if __name__ == "__main__":
    main()
