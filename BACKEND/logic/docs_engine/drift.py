"""docs_engine/drift.py — which docs are stale?

A doc is stale when its source's current hash differs from the hash recorded
the last time the doc was emitted. This is the cage docs-circle trick applied
to the public face: the system moves, the hash moves, the doc follows.

State is a small JSON file (default stores/docs_engine_state.json):

{
  "docs": {
    "<slug>": {
      "source_hash": "...",   # source hash at last emission
      "cid": "...",           # .bb cid of the emitted content
      "doc_file": "...",      # where the face was written
      "emitted_at": 123.4
    }
  }
}

Stdlib only.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Optional

ATLAS = Path(os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS"))
DEFAULT_STATE = ATLAS / "stores" / "docs_engine_state.json"


class DriftState:
    """The recorded hashes of the last emission, per doc slug."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else DEFAULT_STATE
        self.docs: dict[str, dict] = {}
        self._load()

    def _load(self):
        if self.path.exists():
            try:
                self.docs = json.loads(self.path.read_text()).get("docs", {})
            except Exception:
                self.docs = {}  # corrupt state -> treat everything as stale

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps({"docs": self.docs}, indent=2, sort_keys=True))
        os.replace(tmp, self.path)  # atomic — a state write never half-lands

    def recorded(self, slug: str) -> Optional[dict]:
        return self.docs.get(slug)

    def record(self, slug: str, source_hash: str, cid: str, doc_file: str):
        self.docs[slug] = {
            "source_hash": source_hash,
            "cid": cid,
            "doc_file": doc_file,
            "emitted_at": time.time(),
        }

    def detect(self, snapshots) -> dict:
        """Compare current source hashes to recorded ones.

        snapshots: dict slug -> watch.Snapshot (anything with .source_hash/.cid).
        Returns {"stale": [slug...], "unchanged": [slug...], "new": [slug...]}.
        A doc with no record is "new" (a subset of stale — it has never been
        emitted, so it must be emitted now).
        """
        stale, unchanged, new = [], [], []
        for slug, snap in snapshots.items():
            rec = self.docs.get(slug)
            if rec is None:
                stale.append(slug)
                new.append(slug)
            elif rec.get("source_hash") != snap.source_hash:
                stale.append(slug)
            else:
                unchanged.append(slug)
        return {"stale": sorted(stale), "unchanged": sorted(unchanged),
                "new": sorted(new)}
