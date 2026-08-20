"""cascade_drive.tree_ingest — ATLAS file tree ingestion for planner prompts.

Produces a compact tree snapshot (path | size | lang | hash) that the planner
can use to understand what code exists before decomposing a task.

All snapshots route through ai_cache.cached() so repeated tree walks with an
unchanged filesystem hit the transposition table instantly.
"""
from __future__ import annotations
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
_SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", ".claude", ".nixstring_shell", "__pycache__"}
_SKIP_EXTS = {".pyc", ".pyo", ".so", ".dylib", ".dll", ".class", ".o", ".a"}

# Import ai_cache from bin
_ATLAS_BIN = "/data/Projects/ATLAS/bin"
if _ATLAS_BIN not in sys.path:
    sys.path.insert(0, _ATLAS_BIN)
import ai_cache  # noqa: E402


def _file_sig(path: Path) -> str:
    """Fast signature: mtime + size + first 4 KB content hash."""
    try:
        st = path.stat()
        # Only hash first 4 KB to keep it fast on large blobs
        with open(path, "rb") as f:
            head = f.read(4096)
        seed = f"{st.st_mtime}|{st.st_size}|{head.hex()}"
        return hashlib.sha256(seed.encode()).hexdigest()[:12]
    except Exception:
        return "?"


def _lang(path: Path) -> str:
    """Infer language from extension for the planner."""
    ext = path.suffix.lower()
    return {
        ".py": "py", ".js": "js", ".ts": "ts", ".jsx": "jsx", ".tsx": "tsx",
        ".html": "html", ".css": "css", ".scss": "scss", ".sass": "sass",
        ".json": "json", ".md": "md", ".rst": "rst", ".sql": "sql",
        ".rs": "rs", ".go": "go", ".java": "java", ".c": "c", ".cpp": "cpp",
        ".h": "h", ".hpp": "hpp", ".sh": "sh", ".bash": "bash",
        ".yml": "yml", ".yaml": "yaml", ".toml": "toml", ".nix": "nix",
        ".svg": "svg", ".xml": "xml", ".bb": "bb",
    }.get(ext, "txt")


def _root_fingerprint(root: Path, max_depth: int) -> str:
    """A fast fingerprint of the tree for cache invalidation.
    Uses the 20 most recently modified file mtimes + paths."""
    mtimes: list[tuple[float, str]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        # Prune skip dirs
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        rel = Path(dirpath).relative_to(root)
        depth = len(rel.parts)
        if depth > max_depth:
            dirnames[:] = []  # don't recurse deeper
            continue
        for fn in filenames:
            if any(fn.endswith(e) for e in _SKIP_EXTS):
                continue
            p = Path(dirpath) / fn
            try:
                st = p.stat()
                mtimes.append((st.st_mtime, str(rel / fn)))
            except Exception:
                pass
    # Sort by mtime desc, take top 20
    mtimes.sort(key=lambda x: x[0], reverse=True)
    top = mtimes[:20]
    seed = json.dumps(top, sort_keys=True)
    return hashlib.sha256(seed.encode()).hexdigest()[:16]


def _build_snapshot(root: Path, max_depth: int) -> str:
    """Walk the tree and build the text snapshot."""
    lines: list[str] = []
    lines.append(f"# ATLAS file tree snapshot (root={root}, max_depth={max_depth})\n")
    lines.append(f"{'PATH':<60} | {'SIZE':>8} | {'LANG':>6} | {'SIG':>12}")
    lines.append("-" * 100)

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        rel = Path(dirpath).relative_to(root)
        depth = len(rel.parts)
        if depth > max_depth:
            dirnames[:] = []
            continue
        # Directory line
        if rel != Path("."):
            lines.append(f"{str(rel) + '/':<60} | {'dir':>8} | {'':>6} | {'':>12}")
        for fn in sorted(filenames):
            if any(fn.endswith(e) for e in _SKIP_EXTS):
                continue
            p = Path(dirpath) / fn
            try:
                st = p.stat()
                size = st.st_size
                sig = _file_sig(p)
                lang = _lang(p)
                display_size = f"{size:,}B" if size < 1024 else f"{size/1024:,.1f}KB"
                file_rel = str(rel / fn) if rel != Path(".") else fn
                lines.append(f"{file_rel:<60} | {display_size:>8} | {lang:>6} | {sig:>12}")
            except Exception:
                pass
    return "\n".join(lines)


def ingest(scope: str = "rlp-cascade", max_depth: int = 4,
           include_hash: bool = True) -> str:
    """Return a compact file-tree snapshot for the planner.

    Cached via ai_cache so unchanged trees return instantly.
    """
    root = ATLAS
    fingerprint = _root_fingerprint(root, max_depth)

    def _infer() -> str:
        return _build_snapshot(root, max_depth)

    cached = ai_cache.cached(
        workflow="cascade:tree_ingest",
        inputs=[str(root), str(max_depth), fingerprint],
        infer=_infer,
        params={"max_depth": max_depth, "include_hash": include_hash},
        scope=scope,
        label="atlas tree snapshot",
        kind="inference",
        intent=f"tree:{scope}:{fingerprint}",
        model="cascade",
    )
    return cached["output"]


def ingest_for_prompt(scope: str = "rlp-cascade", max_depth: int = 4,
                      focus_paths: list[str] | None = None) -> str:
    """Same as ingest(), but appends a focused subsection if focus_paths given.
    focus_paths are relative to ATLAS root (e.g. ['BACKEND/logic/cascade_drive/'])."""
    base = ingest(scope=scope, max_depth=max_depth)
    if not focus_paths:
        return base
    extra: list[str] = ["\n# Focus paths (full depth):\n"]
    for fp in focus_paths:
        sub = ATLAS / fp
        if not sub.exists():
            extra.append(f"# MISSING: {fp}\n")
            continue
        extra.append(f"## {fp}\n")
        extra.append(f"{'PATH':<60} | {'SIZE':>8} | {'LANG':>6} | {'SIG':>12}")
        extra.append("-" * 100)
        for p in sorted(sub.rglob("*")):
            if p.is_dir():
                if any(part in _SKIP_DIRS or part.startswith(".") for part in p.parts):
                    continue
                rel = str(p.relative_to(root))
                extra.append(f"{rel + '/':<60} | {'dir':>8} | {'':>6} | {'':>12}")
            else:
                if any(p.suffix == e for e in _SKIP_EXTS):
                    continue
                if any(part.startswith(".") for part in p.parts):
                    continue
                rel = str(p.relative_to(root))
                try:
                    st = p.stat()
                    size = st.st_size
                    sig = _file_sig(p)
                    lang = _lang(p)
                    display_size = f"{size:,}B" if size < 1024 else f"{size/1024:,.1f}KB"
                    extra.append(f"{rel:<60} | {display_size:>8} | {lang:>6} | {sig:>12}")
                except Exception:
                    pass
    return base + "\n".join(extra)
