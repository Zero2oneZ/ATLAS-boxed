"""atlaslib — shared helpers for the ATLAS browser/context bins.

Consolidation of copy-pasted primitives (audit 2026-07-21): _cid/_now/_t, the SourceFileLoader
importer, the sqlite connect prologue, and the ~8× "pin this node under the r0 global root" block.
Import as `import atlaslib` (bin/ is sys.path[0] for any bin) and alias to the old private names:
    import atlaslib; _cid, _now, _load = atlaslib.cid, atlaslib.now, atlaslib.load_bin
"""
from __future__ import annotations
import hashlib, importlib.util, sqlite3, time
from importlib.machinery import SourceFileLoader
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")


def cid(*parts) -> str:
    """blake2b digest_size=6 → 12-hex content id (same bytes as ccu._cid)."""
    return hashlib.blake2b("\x1f".join(map(str, parts)).encode(), digest_size=6).hexdigest()


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def t() -> str:
    return time.strftime("%H:%M:%S", time.gmtime())


def load_bin(name: str):
    """Import a sibling bin by name (e.g. load_bin('ccu'))."""
    l = SourceFileLoader(name, str(ATLAS / "bin" / name))
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, l)); l.exec_module(m)
    return m


def connect(db_path, schema_sql: str | None = None) -> sqlite3.Connection:
    """mkdir + connect + Row factory + optional schema — the copy-pasted db() prologue."""
    p = Path(db_path); p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(p); c.row_factory = sqlite3.Row
    if schema_sql:
        c.executescript(schema_sql)
    return c


# ── CCU: one lazy connection reused across a bin's run ──────────────────────
_ccu = None
_cc = None


def _ccu_conn():
    global _ccu, _cc
    if _ccu is None:
        _ccu = load_bin("ccu"); _cc = _ccu.db()
    return _ccu, _cc


def register_root(key: str, kind: str, text: str, *, dims: dict | None = None,
                  scope: str = "rlp-browser", label: str | None = None,
                  root: str = "r0:global", rel: str = "part_of_idea",
                  to_kind: str = "r0_root", commit: bool = True):
    """The canonical 'note + pin this node under the r0 global root' block.

    Replaces the ~8 hand-rolled copies (canvas/glean/site/contextd/coldcrawl/set), centralizing
    the r0:global/part_of_idea/r0_root triple and the swallow-on-failure policy. Non-load-bearing
    (CCU graph overlay) so failures are intentionally swallowed. Returns key on success else None.
    """
    try:
        ccu, cc = _ccu_conn()
        ccu.note(cc, key, kind, text, scope=scope, label=label or kind)
        ccu.pin(cc, key, root, rel, from_kind=kind, to_kind=to_kind, scope=scope, dims=dims or {})
        if commit:
            cc.commit()
        return key
    except Exception:
        return None


def ccu_commit():
    """Commit the shared ccu connection — for loops that pin with commit=False."""
    if _cc is not None:
        _cc.commit()


def ccu_module():
    """The loaded ccu module (for the odd non-root pin, e.g. set.share)."""
    return _ccu_conn()[0]
