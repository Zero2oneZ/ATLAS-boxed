#!/usr/bin/env python3
"""
_filetree_index_runner.py — Wave 3 agent 20/30

Build a per-directory index for canon/filetree.jsonl (6.1GB · 30M+ lines).

Walks filetree.jsonl ONCE and emits:
  - canon/filetree.idx.jsonl     (one line per unique directory · query-friendly)
  - canon/filetree.dir_index.json (flat dict: dir_path -> byte_offset · O(1) seek)

Each entry in filetree.jsonl has shape:
  {"path": "/data/Projects/...", "kind": "dir"|"file", ...}

The "directory" of an entry is:
  - the entry's own path if kind == "dir"
  - os.path.dirname(path) otherwise

For each unique directory we record:
  dir_path         -- the directory itself
  byte_offset      -- byte offset of the FIRST line within filetree.jsonl that
                      belongs to this directory (its own dir entry if present,
                      otherwise the first child)
  n_entries        -- count of lines belonging to this directory (the dir
                      itself + its direct children)
  first_entry_ts   -- earliest mtime across those entries (ISO 8601)
  last_entry_ts    -- latest mtime
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

CANON_DIR = Path("/data/Projects/ATLAS/canon")
SRC = CANON_DIR / "filetree.jsonl"
IDX_JSONL = CANON_DIR / "filetree.idx.jsonl"
DIR_INDEX = CANON_DIR / "filetree.dir_index.json"


def main() -> int:
    if not SRC.exists():
        print(f"ERR: missing {SRC}", file=sys.stderr)
        return 1

    src_size = SRC.stat().st_size
    print(f"[indexer] source: {SRC} ({src_size:,} bytes)")

    # dir_path -> dict(byte_offset, n_entries, first_ts, last_ts)
    dirs: dict[str, dict] = {}

    t0 = time.time()
    n_lines = 0
    n_bad = 0
    last_report = t0

    with SRC.open("rb") as fh:
        offset = 0
        for raw in fh:
            line_len = len(raw)
            try:
                rec = json.loads(raw)
                path = rec.get("path")
                if path:
                    kind = rec.get("kind", "file")
                    dir_path = path if kind == "dir" else os.path.dirname(path) or "/"
                    mtime = rec.get("mtime") or ""

                    entry = dirs.get(dir_path)
                    if entry is None:
                        dirs[dir_path] = {
                            "byte_offset": offset,
                            "n_entries": 1,
                            "first_ts": mtime,
                            "last_ts": mtime,
                        }
                    else:
                        entry["n_entries"] += 1
                        if mtime:
                            if not entry["first_ts"] or mtime < entry["first_ts"]:
                                entry["first_ts"] = mtime
                            if mtime > entry["last_ts"]:
                                entry["last_ts"] = mtime
                        # If this is the directory's own dir entry and we
                        # previously only had children, prefer the dir entry's
                        # offset (lines for a dir typically come before its
                        # children in our walker).
                        if kind == "dir" and offset < entry["byte_offset"]:
                            entry["byte_offset"] = offset
            except json.JSONDecodeError:
                n_bad += 1

            offset += line_len
            n_lines += 1

            now = time.time()
            if now - last_report > 5.0:
                pct = 100.0 * offset / src_size
                rate = n_lines / (now - t0)
                print(
                    f"[indexer] {n_lines:,} lines · {offset:,}/{src_size:,} bytes "
                    f"({pct:.1f}%) · {len(dirs):,} dirs · {rate:,.0f} lines/s",
                    flush=True,
                )
                last_report = now

    elapsed = time.time() - t0
    print(
        f"[indexer] walk done: {n_lines:,} lines · {n_bad} bad · "
        f"{len(dirs):,} unique dirs in {elapsed:.1f}s",
        flush=True,
    )

    # Write idx.jsonl (sorted by byte_offset for cache locality on seek)
    print(f"[indexer] writing {IDX_JSONL}")
    sorted_items = sorted(dirs.items(), key=lambda kv: kv[1]["byte_offset"])
    with IDX_JSONL.open("w") as out:
        for dir_path, meta in sorted_items:
            out.write(
                json.dumps(
                    {
                        "dir_path": dir_path,
                        "byte_offset": meta["byte_offset"],
                        "n_entries": meta["n_entries"],
                        "first_entry_ts": meta["first_ts"],
                        "last_entry_ts": meta["last_ts"],
                    },
                    separators=(",", ":"),
                )
                + "\n"
            )

    # Write flat dict for O(1) seek
    print(f"[indexer] writing {DIR_INDEX}")
    with DIR_INDEX.open("w") as out:
        json.dump(
            {dp: meta["byte_offset"] for dp, meta in sorted_items},
            out,
            separators=(",", ":"),
        )

    idx_size = IDX_JSONL.stat().st_size
    dir_size = DIR_INDEX.stat().st_size
    print(
        f"[indexer] DONE · idx.jsonl={idx_size:,} bytes · "
        f"dir_index.json={dir_size:,} bytes · n_unique_dirs={len(dirs):,}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
