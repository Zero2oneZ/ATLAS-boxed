"""shelf_io.ytclip — the YouTube clipper (product #5, 2026-08-18).

The wedge: a simple search → trim → cut tool for clipping communities that
doubles as the VOICE intake for the media pipeline. Engine: yt-dlp (the
canonical tool — no own-infra equivalent; installed into the ATLAS venv
2026-08-18, documented per the external-lib rule) + ffmpeg 8.

  search(query)                        → metadata via ytsearch (no download)
  cut(video_id, start, end, mode, …)   → background thread: --download-sections
                                         for the clip, -x mp3 for the voice,
                                         then ingests into the user's library
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

ATLAS = Path(os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS"))
YTDLP = str(ATLAS / ".venv" / "bin" / "yt-dlp")
USERS_ROOT = ATLAS / "users"

JOBS: dict[str, dict] = {}   # in-memory job registry (v1)


def search(query: str, limit: int = 12) -> dict:
    query = (query or "").strip()
    if not query:
        return {"ok": False, "error": "query required"}
    try:
        out = subprocess.run(
            [YTDLP, f"ytsearch{min(limit, 20)}:{query}", "--dump-json", "--flat-playlist",
             "--no-warnings", "--quiet"],
            capture_output=True, text=True, timeout=45)
        items = []
        for line in out.stdout.splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            thumbs = d.get("thumbnails") or []
            thumb = thumbs[-1]["url"] if thumbs else (d.get("thumbnail") or "")
            items.append({
                "id": d.get("id"),
                "title": (d.get("title") or "")[:140],
                "duration": d.get("duration"),
                "channel": d.get("channel") or d.get("uploader") or "",
                "thumb": thumb,
                "link": f"https://www.youtube.com/watch?v={d.get('id')}",
            })
        return {"ok": True, "items": items, "via": "yt-dlp ytsearch"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _mmss(sec) -> str:
    sec = max(0, int(sec or 0))
    return f"{sec // 60}:{sec % 60:02d}"


def _run_cut(job_id: str, video_id: str, start: int, end: int, mode: str, owner_id: str, title: str):
    job = JOBS[job_id]
    clip_dir = USERS_ROOT / owner_id / "assets"
    (clip_dir / "clips").mkdir(parents=True, exist_ok=True)
    (clip_dir / "voices").mkdir(parents=True, exist_ok=True)
    url = f"https://www.youtube.com/watch?v={video_id}"
    section = f"*{_mmss(start)}-{_mmss(end)}"
    files = []
    try:
        if mode in ("clip", "both"):
            job["status"] = "cutting video"
            out_t = str(clip_dir / "clips" / f"{job_id}.%(ext)s")
            subprocess.run([YTDLP, "-f", "bv*+ba/b", "--download-sections", section,
                            "--force-keyframes-at-cuts", "--no-warnings", "-o", out_t, url],
                           capture_output=True, text=True, timeout=600)
            for f in sorted((clip_dir / "clips").glob(job_id + ".*")):
                files.append(str(f.relative_to(ATLAS)))
        if mode in ("voice", "both"):
            job["status"] = "extracting voice"
            out_t = str(clip_dir / "voices" / f"{job_id}.%(ext)s")
            subprocess.run([YTDLP, "-x", "--audio-format", "mp3", "--download-sections", section,
                            "--force-keyframes-at-cuts", "--no-warnings", "-o", out_t, url],
                           capture_output=True, text=True, timeout=600)
            for f in sorted((clip_dir / "voices").glob(job_id + ".*")):
                files.append(str(f.relative_to(ATLAS)))
        if not files:
            job["status"] = "failed"
            job["error"] = "no output files (video unavailable or section empty)"
            return
        # ingest into the library (lineage: clip children of the source video)
        import importlib.util as _ilu
        spec = _ilu.spec_from_file_location("asset_fs_store", str(ATLAS / "BACKEND" / "logic" / "asset_fs" / "store.py"))
        store = _ilu.module_from_spec(spec); spec.loader.exec_module(store)
        parent = store.ingest(owner_id, url=url, app="clips", kind="video-source",
                              caption=f"source: {title}", source="clipped", tags=["youtube", "source"])
        pid = parent.get("asset_id")
        for fp in files:
            app = "voices" if "/voices/" in fp else "clips"
            kind = "audio" if app == "voices" else "video-clip"
            store.ingest(owner_id, url="/" + fp, app=app, kind=kind, parent_id=pid,
                         caption=f"{title} · {_mmss(start)}-{_mmss(end)}", source="clipped",
                         tags=["youtube", "clip", kind])
        job["status"] = "done"
        job["files"] = files
    except Exception as e:
        job["status"] = "failed"
        job["error"] = str(e)


def cut(video_id: str, start: int, end: int, mode: str, owner_id: str, title: str = "") -> dict:
    if not video_id:
        return {"ok": False, "error": "video_id required"}
    if end <= start:
        return {"ok": False, "error": "end must be after start"}
    if (end - start) > 600:
        return {"ok": False, "error": "clips cap at 10 minutes (v1)"}
    job_id = "yt-" + uuid.uuid4().hex[:8]
    JOBS[job_id] = {"status": "queued", "files": [], "created": time.time()}
    threading.Thread(target=_run_cut, args=(job_id, video_id, start, end, mode, owner_id, title),
                     daemon=True).start()
    return {"ok": True, "job_id": job_id}


def status(job_id: str) -> dict:
    j = JOBS.get(job_id)
    if not j:
        return {"ok": False, "error": "no such job"}
    return {"ok": True, **j}
