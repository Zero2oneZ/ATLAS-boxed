"""docs_engine/engine.py — the docs_regen workflow.

    watch(sources)                      # read the live truth
    -> detect_drift(source_hash != recorded hash)
    -> re-emit stale faces (.bb -> HTML)
    -> hash + record (cid + source_hash -> state)
    -> report what swapped

Runnable as:
    python3 -m docs_engine.engine            (from BACKEND/logic/)
    python3 BACKEND/logic/docs_engine/engine.py
    bin/docs_engine run|status

Siblings are loaded by file location via importlib — BACKEND/logic has
sys.path shadowing traps, so no bare `import watch`. Stdlib only.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

ATLAS = Path(os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS"))
DEFAULT_OUT = ATLAS / "FRONTEND" / "web" / "docs"

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name: str):
    """Load a sibling docs_engine module by file location."""
    spec = importlib.util.spec_from_file_location(
        f"_docs_engine_{name}", os.path.join(_HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses resolve cls.__module__ here
    spec.loader.exec_module(mod)
    return mod


watch = _load("watch")
drift = _load("drift")
emit = _load("emit")


# ── the workflow ─────────────────────────────────────────────────────────────

def run(out_dir: Path = DEFAULT_OUT, state_path: Path = None,
        paths: dict = None, force: bool = False) -> dict:
    """watch -> detect drift -> re-emit stale -> record -> report.

    out_dir:    where faces are written (the public surface).
    state_path: drift state json (default stores/docs_engine_state.json).
    paths:      per-source path overrides (tests point sources at tempdirs).
    force:      re-emit every doc regardless of drift.
    """
    out_dir = Path(out_dir)
    state = drift.DriftState(state_path)

    # 1. watch — read the live truth
    snapshots = watch.watch_all(paths)

    # 2. detect_drift — the cage's trick: source hash != recorded hash
    status = state.detect(snapshots)
    stale = list(snapshots.keys()) if force else status["stale"]

    # 3. re-emit stale faces; 4. hash + record
    swapped, errors = [], []
    for slug in stale:
        snap = snapshots[slug]
        try:
            face = emit.render_doc(slug, snap)
            dest = emit.write_doc(out_dir, slug, face)
            state.record(slug, snap.source_hash, snap.cid, str(dest))
            swapped.append({
                "slug": slug,
                "cid": snap.cid,
                "source_hash": snap.source_hash,
                "file": str(dest),
                "read_error": snap.error,
            })
        except Exception as e:
            errors.append({"slug": slug, "error": str(e)})
    if swapped or not state.path.exists():
        state.save()

    # 5. report what swapped
    return {
        "ran_at": time.time(),
        "checked": len(snapshots),
        "force": force,
        "stale": stale,
        "new": status["new"],
        "unchanged": [] if force else status["unchanged"],
        "swapped": swapped,
        "errors": errors,
        "out_dir": str(out_dir),
        "state": str(state.path),
    }


def status(state_path: Path = None, paths: dict = None) -> dict:
    """Read-only drift report — writes nothing."""
    state = drift.DriftState(state_path)
    snapshots = watch.watch_all(paths)
    d = state.detect(snapshots)
    return {
        "checked": len(snapshots),
        **d,
        "recorded": {
            slug: {"source_hash": rec.get("source_hash"),
                   "cid": rec.get("cid"),
                   "emitted_at": rec.get("emitted_at")}
            for slug, rec in state.docs.items()
        },
        "current": {slug: {"source_hash": s.source_hash, "cid": s.cid}
                    for slug, s in snapshots.items()},
    }


# ── cli ──────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="docs_engine",
        description="public docs engine — human-readable face, .bb-hash truth")
    ap.add_argument("command", nargs="?", default="run",
                    choices=["run", "status"])
    ap.add_argument("--out", default=str(DEFAULT_OUT),
                    help="output dir for faces (default FRONTEND/web/docs)")
    ap.add_argument("--state", default=None,
                    help="drift state json (default stores/docs_engine_state.json)")
    ap.add_argument("--force", action="store_true",
                    help="re-emit every doc regardless of drift")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)

    if args.command == "status":
        rep = status(args.state)
    else:
        rep = run(Path(args.out), args.state, force=args.force)

    if args.json:
        print(json.dumps(rep, indent=2, sort_keys=True))
        return 0 if not rep.get("errors") else 1

    if args.command == "status":
        print(f"checked {rep['checked']} sources")
        print(f"  stale:     {', '.join(rep['stale']) or '—'}")
        print(f"  unchanged: {', '.join(rep['unchanged']) or '—'}")
        print(f"  new:       {', '.join(rep['new']) or '—'}")
        return 0

    print(f"docs_regen: checked {rep['checked']} sources, "
          f"{len(rep['stale'])} stale, {len(rep['swapped'])} swapped")
    for s in rep["swapped"]:
        print(f"  ~ {s['slug']}: cid {_short(s['cid'])}… -> {s['file']}"
              + (f"  [read error: {s['read_error']}]" if s.get("read_error") else ""))
    for e in rep["errors"]:
        print(f"  ! {e['slug']}: {e['error']}")
    if not rep["swapped"] and not rep["errors"]:
        print("  no drift — no swap")
    return 0 if not rep["errors"] else 1


def _short(h: str, n: int = 12) -> str:
    return (h or "")[:n]


if __name__ == "__main__":
    sys.exit(main())
