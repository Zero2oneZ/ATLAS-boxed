"""model_zoo/sources.py — Discover local models and search/pull from remote sources.

No heavy dependencies — urllib + subprocess only.
"""
from __future__ import annotations

import json, os, re, subprocess, threading, urllib.error, urllib.request, time

ATLAS = os.environ.get("ATLAS", "/data/Projects/ATLAS")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
HF_API = "https://huggingface.co/api"

# Local scan paths
FS_SCAN_PATHS = [
    f"{ATLAS}/MODELS/llms",
    f"{ATLAS}/MODELS/huggingface",
    os.path.expanduser("~/.ollama/models"),
]


def _json_req(url: str, timeout: int = 10) -> dict | list | None:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


# ── Local discovery ──

def discover_local_ollama() -> list[dict]:
    """Query live ollama daemon for installed models."""
    d = _json_req(f"{OLLAMA_URL}/api/tags", timeout=4)
    if not d or "models" not in d:
        return []
    out = []
    for m in d.get("models", []):
        name = m.get("name", "")
        size = m.get("size", 0)
        size_gb = round(size / (1024 ** 3), 2) if size else 0
        # Try to get exact VRAM from ollama show
        vram = _ollama_show_vram(name)
        out.append({
            "model_id": name,
            "name": name.split(":")[0],
            "size_gb": size_gb,
            "vram_gb": vram or 0,
            "category": _guess_category(name),
            "tags": [m.get("family", "")] if m.get("family") else [],
            "path": "",
            "meta_json": {"digest": m.get("digest", "")},
        })
    return out


def _ollama_show_vram(model_id: str) -> float | None:
    """Run 'ollama show' to get parameter size / quantization for better VRAM estimate."""
    try:
        out = subprocess.check_output(["ollama", "show", model_id], text=True, timeout=15)
        # Look for lines like "parameters       7B" or "quantization     Q4_K_M"
        param_m = re.search(r"parameters\s+(\d+\.?\d*)\s*([BKM]?)", out, re.I)
        quant_m = re.search(r"quantization\s+(\S+)", out, re.I)
        param_b = None
        if param_m:
            num, unit = float(param_m.group(1)), param_m.group(2).upper()
            if unit == "K":
                param_b = num / 1_000_000
            elif unit == "M":
                param_b = num / 1_000
            else:
                param_b = num
        quant = quant_m.group(1) if quant_m else "Q4_K_M"
        # Use hardware estimate
        import hardware
        return hardware.estimate_vram(model_id, param_b=param_b, quant=quant)
    except Exception:
        return None


def discover_local_filesystem(paths: list[str] | None = None) -> list[dict]:
    """Scan directories for .gguf / .safetensors / .bin model files."""
    paths = paths or FS_SCAN_PATHS
    out = []
    for p in paths:
        if not os.path.isdir(p):
            continue
        for root, _dirs, files in os.walk(p):
            for f in files:
                low = f.lower()
                if low.endswith(".gguf") or low.endswith(".safetensors") or low.endswith(".bin"):
                    full = os.path.join(root, f)
                    size = os.path.getsize(full)
                    size_gb = round(size / (1024 ** 3), 2)
                    # Infer model_id from filename
                    base = f.rsplit(".", 1)[0]
                    # Clean up common suffixes
                    model_id = re.sub(r"-_\d+of\d+$", "", base)
                    out.append({
                        "model_id": model_id,
                        "name": base,
                        "size_gb": size_gb,
                        "vram_gb": size_gb,  # for GGUF, file size ≈ VRAM
                        "category": _guess_category(base),
                        "tags": ["filesystem"],
                        "path": full,
                        "meta_json": {"filename": f},
                    })
    return out


# ── Category heuristic ──

def _guess_category(model_id: str) -> str:
    low = model_id.lower()
    if any(t in low for t in ("embed", "nomic", "all-minilm", "bge-", "gte-")):
        return "embedding"
    if any(t in low for t in ("vision", "vl", "llava", "moondream", "bunny")):
        return "vision"
    if any(t in low for t in ("flux", "sdxl", "stable-diffusion", "hunyuan", "dalle", "image")):
        return "image-gen"
    if any(t in low for t in ("whisper", "tts", "kokoro", "audio", "wav")):
        return "audio"
    if any(t in low for t in ("coder", "code", "devstral", "starcoder", "deepseek-coder")):
        return "code"
    if any(t in low for t in ("reason", "thinking", "r1", "deepseek-r")):
        return "reasoning"
    return "chat"


# ── HuggingFace search ──

def search_huggingface(query: str, filter_tags: list[str] | None = None, limit: int = 20) -> list[dict]:
    """Search HF Hub via public API. No auth required for search."""
    url = f"{HF_API}/models?search={urllib.parse.quote(query)}&limit={limit}&full=false&sort=likes"
    data = _json_req(url, timeout=10)
    if not isinstance(data, list):
        return []
    out = []
    for m in data:
        tags = m.get("tags", [])
        pipeline = m.get("pipeline_tag", "")
        # Size from siblings if available (rare in search)
        size_gb = 0
        likes = m.get("likes", 0)
        out.append({
            "model_id": m.get("modelId", ""),
            "name": m.get("modelId", "").split("/")[-1],
            "source": "huggingface",
            "size_gb": size_gb,
            "vram_gb": 0,  # unknown until inspected
            "category": _hf_pipeline_to_category(pipeline, tags),
            "tags": tags,
            "likes": likes,
            "meta_json": {"author": m.get("author", ""), "pipeline_tag": pipeline, "downloads": m.get("downloads", 0)},
        })
    return out


def _hf_pipeline_to_category(pipeline_tag: str, tags: list[str]) -> str:
    pt = (pipeline_tag or "").lower()
    if "text-generation" in pt:
        return "chat"
    if "text2text-generation" in pt:
        return "chat"
    if "image-generation" in pt or "text-to-image" in tags:
        return "image-gen"
    if "image-to-text" in pt or "visual-question-answering" in pt:
        return "vision"
    if "feature-extraction" in pt or "sentence-similarity" in pt:
        return "embedding"
    if "automatic-speech-recognition" in pt or "text-to-speech" in pt or "audio" in tags:
        return "audio"
    return "general"


# ── Ollama library search ──

def search_ollama_library(query: str, limit: int = 20) -> list[dict]:
    """Search ollama.com library. Falls back to local tags if web API unreachable."""
    # ollama.com/library does not have a public JSON search API, but /api/tags on localhost
    # gives us local. For remote library we scrape or use the limited public endpoint.
    # Best available: https://ollama.com/api/tags is the same shape as local
    data = _json_req("https://ollama.com/api/tags", timeout=10)
    if not data or "models" not in data:
        return []
    qlow = query.lower()
    out = []
    for m in data.get("models", [])[:limit * 3]:  # fetch more then filter
        name = m.get("name", "")
        if qlow not in name.lower():
            continue
        size = m.get("size", 0)
        size_gb = round(size / (1024 ** 3), 2) if size else 0
        out.append({
            "model_id": name,
            "name": name.split(":")[0],
            "source": "ollama",
            "size_gb": size_gb,
            "vram_gb": 0,
            "category": _guess_category(name),
            "tags": [m.get("family", "")] if m.get("family") else [],
            "meta_json": {"description": m.get("description", "")},
        })
        if len(out) >= limit:
            break
    return out


# ── Pull / download ──

def pull_ollama(model_id: str, on_progress=None) -> dict:
    """Run 'ollama pull' in background. Returns immediately with dl_id."""
    import store
    dl_id = store.queue_download(model_id, "ollama")

    def _run():
        store.update_download(dl_id, status="running")
        try:
            proc = subprocess.Popen(
                ["ollama", "pull", model_id],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
            )
            # Best-effort progress parsing (ollama pull emits plain text)
            for line in proc.stdout or []:
                line = line.strip()
                if "pulling" in line.lower() and "%" in line:
                    try:
                        pct = float(line.split("%")[0].split()[-1])
                        store.update_download(dl_id, progress=pct / 100.0)
                    except Exception:
                        pass
                if on_progress:
                    on_progress(dl_id, line)
            proc.wait()
            if proc.returncode == 0:
                store.update_download(dl_id, status="done", progress=1.0)
            else:
                store.update_download(dl_id, status="failed", error=f"exit {proc.returncode}")
        except Exception as e:
            store.update_download(dl_id, status="failed", error=str(e))

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "dl_id": dl_id, "status": "queued"}


def pull_hf_gguf(repo_id: str, filename: str | None = None, on_progress=None) -> dict:
    """Download a single GGUF file from HuggingFace to MODELS/huggingface/."""
    import store

    # If no filename provided, try to find the main GGUF in the repo
    if not filename:
        files = _hf_repo_files(repo_id)
        ggufs = [f for f in files if f.lower().endswith(".gguf")]
        if not ggufs:
            return {"ok": False, "error": f"no .gguf found in {repo_id}"}
        filename = ggufs[0]

    dest_dir = f"{ATLAS}/MODELS/huggingface/{repo_id.replace('/', '--')}"
    os.makedirs(dest_dir, exist_ok=True)
    dest_path = f"{dest_dir}/{filename}"
    url = f"https://huggingface.co/{repo_id}/resolve/main/{filename}"
    dl_id = store.queue_download(f"{repo_id}/{filename}", "huggingface", url=url)

    def _run():
        store.update_download(dl_id, status="running")
        try:
            req = urllib.request.Request(url, headers={"Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=30) as r:
                total = int(r.headers.get("Content-Length", 0))
                read = 0
                chunk = 256 * 1024
                with open(dest_path, "wb") as f:
                    while True:
                        data = r.read(chunk)
                        if not data:
                            break
                        f.write(data)
                        read += len(data)
                        if total > 0:
                            pct = read / total
                            store.update_download(dl_id, progress=round(pct, 3))
                            if on_progress:
                                on_progress(dl_id, pct)
            store.update_download(dl_id, status="done", progress=1.0)
        except Exception as e:
            store.update_download(dl_id, status="failed", error=str(e))
            # Clean up partial
            try:
                os.remove(dest_path)
            except Exception:
                pass

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "dl_id": dl_id, "status": "queued", "path": dest_path}


def _hf_repo_files(repo_id: str) -> list[str]:
    """List filenames in a HF repo root via the API."""
    data = _json_req(f"{HF_API}/models/{repo_id}/tree/main", timeout=10)
    if not isinstance(data, list):
        return []
    return [f.get("path", "") for f in data if f.get("type") == "file"]


# ── Remove ──

def remove_local(model_id: str, source: str) -> dict:
    if source == "ollama":
        try:
            subprocess.run(["ollama", "rm", model_id], capture_output=True, text=True, timeout=60)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}
    if source == "filesystem":
        import store
        row = store.get(model_id)
        if row and row.get("path"):
            try:
                os.remove(row["path"])
                return {"ok": True}
            except Exception as e:
                return {"ok": False, "error": str(e)}
        return {"ok": False, "error": "no path recorded"}
    return {"ok": False, "error": f"remove not implemented for source {source}"}


# ── Rescan ──

def full_rescan() -> dict:
    """Rescan all local sources and sync catalog. Returns delta summary."""
    import store
    before = {m["model_id"] for m in store.search(installed_only=True, limit=10000)}
    ollama_models = discover_local_ollama()
    fs_models = discover_local_filesystem()
    store.sync_local_ollama(ollama_models)
    store.sync_local_filesystem(fs_models)
    after = {m["model_id"] for m in store.search(installed_only=True, limit=10000)}
    added = list(after - before)
    removed = list(before - after)
    return {"added": added, "removed": removed, "total": len(after)}
