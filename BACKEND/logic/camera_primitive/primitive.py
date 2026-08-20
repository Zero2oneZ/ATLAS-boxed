"""camera_primitive/primitive.py — reusable camera input/output primitive for ATLAS.

A session captures frames from a client (browser getUserMedia, native device, or file)
and routes them to registered consumers. Frames are content-addressed and can be
projected as L0 pixel layers for the semantic SVG pipeline.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent
ATLAS = ROOT.parents[2]

STORE_DIR = ATLAS / "stores" / "camera_primitive"
STORE_DIR.mkdir(parents=True, exist_ok=True)

DCC_BIN = ATLAS / "bin" / "dcc"


@dataclass
class CaptureSession:
    session_id: str
    kind: str  # "photo", "video", "stream", "depth", "screen"
    owner: str  # agent_id or user scope that owns this capture
    consumer: str  # e.g. "lyv/archviz", "homerender3d/streamer", "twitch/model"
    created_at: float
    frames: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    active: bool = True


_sessions: dict[str, CaptureSession] = {}
_frame_callbacks: list[Callable[[str, dict], None]] = []


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _dcc_claim(agent_id: str, kind: str, scope: str, body: dict) -> None:
    try:
        env = os.environ.copy()
        env["DCC_AGENT"] = agent_id
        subprocess.run(
            [str(DCC_BIN), "claim", kind, scope, json.dumps(body)],
            capture_output=True,
            text=True,
            cwd=str(ATLAS),
            env=env,
            check=False,
            timeout=10,
        )
    except Exception:
        pass


def start_capture(kind: str, owner: str, consumer: str, meta: dict | None = None) -> CaptureSession:
    """Start a new capture session."""
    sid = f"cam-{uuid.uuid4().hex[:16]}"
    sess = CaptureSession(
        session_id=sid,
        kind=kind,
        owner=owner,
        consumer=consumer,
        created_at=time.time(),
        meta=meta or {},
    )
    _sessions[sid] = sess
    _dcc_claim(
        "agent:camera_primitive",
        "state_change",
        f"atlas/primitive/camera/{sid}",
        {
            "event": "capture_started",
            "session_id": sid,
            "kind": kind,
            "owner": owner,
            "consumer": consumer,
            "ts": _now(),
        },
    )
    return sess


def stop_capture(session_id: str) -> CaptureSession | None:
    """Stop a capture session and persist summary."""
    sess = _sessions.get(session_id)
    if not sess:
        return None
    sess.active = False
    summary = {
        "session_id": sess.session_id,
        "kind": sess.kind,
        "owner": sess.owner,
        "consumer": sess.consumer,
        "frame_count": len(sess.frames),
        "started": sess.created_at,
        "stopped": time.time(),
        "meta": sess.meta,
    }
    (STORE_DIR / f"{session_id}.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    _dcc_claim(
        "agent:camera_primitive",
        "state_change",
        f"atlas/primitive/camera/{session_id}",
        {
            "event": "capture_stopped",
            "session_id": session_id,
            "frame_count": len(sess.frames),
            "ts": _now(),
        },
    )
    return sess


def ingest_frame(session_id: str, payload: dict) -> dict:
    """Ingest a frame from a client. Payload may contain base64 image or binary chunk reference."""
    sess = _sessions.get(session_id)
    if not sess:
        return {"ok": False, "error": "session not found"}
    if not sess.active:
        return {"ok": False, "error": "session stopped"}

    # Compute content hash if image data present.
    cid = payload.get("cid")
    if not cid:
        data = payload.get("data", "")
        if data:
            raw = base64.b64decode(data.split(",")[-1]) if "," in data else base64.b64decode(data)
            cid = _sha256(raw)
            # Persist raw to disk keyed by cid.
            blob_dir = STORE_DIR / "blobs"
            blob_dir.mkdir(exist_ok=True)
            blob_path = blob_dir / cid
            if not blob_path.exists():
                blob_path.write_bytes(raw)
            payload["cid"] = cid
            payload["size"] = len(raw)

    frame = {
        "seq": len(sess.frames),
        "cid": cid,
        "ts": time.time(),
        "meta": payload.get("meta", {}),
    }
    sess.frames.append(frame)

    # Notify callbacks (consumers).
    for cb in _frame_callbacks:
        try:
            cb(session_id, frame)
        except Exception:
            pass

    _dcc_claim(
        "agent:camera_primitive",
        "checkpoint",
        f"atlas/primitive/camera/{session_id}",
        {
            "event": "frame_ingested",
            "session_id": session_id,
            "seq": frame["seq"],
            "cid": cid,
            "consumer": sess.consumer,
            "ts": _now(),
        },
    )
    return {"ok": True, "seq": frame["seq"], "cid": cid, "frame_count": len(sess.frames)}


def get_session(session_id: str) -> CaptureSession | None:
    return _sessions.get(session_id)


def list_sessions(kind: str | None = None, consumer: str | None = None, active_only: bool = False) -> list[dict]:
    rows = []
    for sess in _sessions.values():
        if kind and sess.kind != kind:
            continue
        if consumer and sess.consumer != consumer:
            continue
        if active_only and not sess.active:
            continue
        rows.append(
            {
                "session_id": sess.session_id,
                "kind": sess.kind,
                "owner": sess.owner,
                "consumer": sess.consumer,
                "frame_count": len(sess.frames),
                "active": sess.active,
                "created_at": sess.created_at,
                "meta": sess.meta,
            }
        )
    return rows


def get_blob(cid: str) -> bytes | None:
    p = STORE_DIR / "blobs" / cid
    return p.read_bytes() if p.exists() else None


def get_blob_path(cid: str) -> Path | None:
    p = STORE_DIR / "blobs" / cid
    return p if p.exists() else None


def register_frame_callback(cb: Callable[[str, dict], None]) -> None:
    _frame_callbacks.append(cb)


def build_manifest(session_id: str) -> dict:
    """Build an L0/L1/L2 semantic manifest from the captured frames for the SVG pipeline."""
    sess = _sessions.get(session_id)
    if not sess:
        return {"ok": False, "error": "session not found"}
    layers = []
    for i, f in enumerate(sess.frames):
        cid = f.get("cid")
        if not cid:
            continue
        layers.append(
            {
                "class": "pixel",
                "cid": cid,
                "page": i,
                "source": "camera_primitive",
                "session_id": session_id,
            }
        )
        layers.append(
            {
                "class": "depth",
                "z": i * 10,
                "source": "camera_primitive",
                "session_id": session_id,
            }
        )
    return {
        "ok": True,
        "session_id": session_id,
        "kind": sess.kind,
        "consumer": sess.consumer,
        "layers": layers,
    }
