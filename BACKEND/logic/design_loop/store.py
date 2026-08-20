"""Request-array store: a simple append-only JSON array agents can push to."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

DEFAULT_STORE = Path("/data/Projects/ATLAS/WORKFLOWS/design_loop/queue.jsonl")


class QueueStore:
    """Append-only JSONL queue with atomic marking via a sidecar status file."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path or DEFAULT_STORE)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def push(self, request: dict[str, Any]) -> dict[str, Any]:
        """Append a request. Auto-assign id/timestamp if missing."""
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        item = {
            "id": request.get("id") or f"dl_{int(time.time()*1000)}_{os.urandom(4).hex()}",
            "created": request.get("created") or now,
            "kind": request.get("kind", "design"),
            "target": request.get("target", "*"),
            "prompt": request.get("prompt", ""),
            "inputs": request.get("inputs", {}),
            "status": "pending",
            "tries": 0,
            "artifacts": [],
        }
        item.update({k: v for k, v in request.items() if k not in item})
        with self._lock:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
        return item

    def _read_all(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        with self._lock:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        out = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def list(self, status: str | None = None) -> list[dict[str, Any]]:
        all_items = self._read_all()
        if status:
            return [i for i in all_items if i.get("status") == status]
        return all_items

    def next_pending(self) -> dict[str, Any] | None:
        all_items = self._read_all()
        for item in all_items:
            if item.get("status") == "pending":
                return item
        return None

    def update(self, item_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        all_items = self._read_all()
        found = None
        for idx, item in enumerate(all_items):
            if item.get("id") == item_id:
                found = item
                all_items[idx] = {**item, **patch, "id": item_id}
                break
        if found is None:
            return None
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as f:
                for it in all_items:
                    f.write(json.dumps(it, ensure_ascii=False) + "\n")
            tmp.replace(self.path)
        return all_items[idx]

    def ensure_default_output_dirs(self) -> dict[str, Path]:
        base = Path("/data/Projects/ATLAS/FRONTEND/design_loop")
        for sub in ("html", "css", "xml", "preview"):
            (base / sub).mkdir(parents=True, exist_ok=True)
        return {"base": base, "html": base / "html", "css": base / "css", "xml": base / "xml", "preview": base / "preview"}
