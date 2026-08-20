"""artifacts/store.py — pluggable-artifact store.

Implements PLUGGABLE_SVG_ARTIFACTS_2026-08-19.md:

  mint:     commit      = sha256(payload ‖ salt)          (salt stays client-side)
            L_mint      = artifact.mint link appended to the owner's genesis lane
            ledger_hash = sha256(commit ‖ L_mint.hash)     ← the lock, cut to the lane

  plug:     candidate   = sha256(commit ‖ profile_lane_tip)
            complete    = (candidate == current ledger_hash)

  transfer: append an artifact.transfer link on the NEW owner's lane; re-cut
            ledger_hash = sha256(commit ‖ L_transfer.hash). The old lane's tip
            stops completing.

  verify:   replay the artifact ledger; every row's ledger_hash must recompute
            from (commit ‖ lock_link), and the owner lane's genesis chain must
            verify clean.

The raw salt is NEVER stored — only salt_commit = sha256(salt), so a holder of
the salt can later prove control without the store being able to redeem anything.

genesis_chain is loaded by file location via importlib — the repo has sys.path
shadowing traps (multiple logic/*/store.py modules), so a bare `from
genesis_chain.store import ...` is forbidden.
"""
from __future__ import annotations

import hashlib, importlib.util, json, os, sqlite3, time
from typing import Optional, Union

# ── load genesis_chain by file location (no bare import — shadowing traps) ──

_GC_STORE_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "genesis_chain", "store.py")
)

def _load_genesis_chain():
    spec = importlib.util.spec_from_file_location("genesis_chain_store", _GC_STORE_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load genesis_chain store from {_GC_STORE_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

_gc = _load_genesis_chain()
ChainStore = _gc.ChainStore  # re-exported for convenience

DB_PATH = os.environ.get(
    "ARTIFACTS_DB",
    "/data/Projects/ATLAS/stores/artifacts.sqlite",
)

GENESIS_PREFIX_LEN = 16  # public prefix only — points at the lane, exposes no links

# ── helpers ──────────────────────────────────────────────────────────────────

def _now() -> int:
    return int(time.time())


def _sha256_hex(data: Union[str, bytes]) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def _canon_payload(payload) -> str:
    """Deterministic payload form: dicts/lists → canonical JSON, else str()."""
    if isinstance(payload, (dict, list)):
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))
    if isinstance(payload, bytes):
        return payload.decode("utf-8", errors="surrogateescape")
    return str(payload)


def compute_commit(payload, salt: str) -> str:
    """commit = sha256(payload ‖ salt). The plug. One-way."""
    return _sha256_hex(_canon_payload(payload) + salt)


def compute_cid(face_svg: str) -> str:
    """cid = sha256 of the face — the picture itself, before any metadata embed."""
    return _sha256_hex(face_svg)


def compute_lock(commit: str, lane_link: str) -> str:
    """ledger_hash = sha256(commit ‖ lane_link). The lock, cut to one lane link."""
    return _sha256_hex(commit + lane_link)


# ── schema ───────────────────────────────────────────────────────────────────

_SCHEMA = """
CREATE TABLE IF NOT EXISTS artifacts (
    cid            TEXT PRIMARY KEY,
    commitment     TEXT NOT NULL,          -- sha256(payload ‖ salt)
    genesis_prefix TEXT NOT NULL,          -- issuing lane's genesis hash prefix (public)
    owner_lane     TEXT NOT NULL,          -- genesis_hash of the current owner's lane
    lock_link      TEXT NOT NULL,          -- lane link hash the lock is currently cut to
    ledger_hash    TEXT NOT NULL,          -- sha256(commit ‖ lock_link)
    salt_commit    TEXT NOT NULL,          -- sha256(salt) — commitment ONLY, never raw salt
    face_svg       TEXT NOT NULL,
    issued         INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS artifact_ledger (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    cid         TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK(kind IN ('mint','transfer')),
    lock_link   TEXT NOT NULL,
    ledger_hash TEXT NOT NULL,
    from_lane   TEXT,
    to_lane     TEXT,
    created_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artifact_ledger_cid ON artifact_ledger(cid);
"""


def init_db(db_path: str = DB_PATH):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    with sqlite3.connect(db_path) as db:
        db.executescript(_SCHEMA)
        db.commit()


# ── ArtifactStore ────────────────────────────────────────────────────────────

class ArtifactStore:
    """Mint / plug / verify / transfer for pluggable artifacts.

    Rides a genesis_chain ChainStore: mints and transfers are appended to the
    owning lane as chain links, and the artifact's lock is cut to the hash of
    the very link that records it — the ledger entry and the lock are the same
    object, so the chain signature covers the lock.
    """

    def __init__(self, chain: Optional[ChainStore] = None, db_path: str = DB_PATH):
        self.db_path = db_path
        init_db(db_path)
        self.chain = chain

    # ── internal ──

    def _db(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        return db

    def _resolve_lane_link(self, lane_link: str) -> dict:
        """Resolve a lane link hash to its chain row (must exist on a lane)."""
        if self.chain is None:
            raise ValueError("ArtifactStore has no genesis_chain; cannot resolve lane links")
        row = self.chain.get(lane_link)
        if row is None:
            raise ValueError(f"lane link {lane_link[:16]}… not found on any genesis chain")
        return row

    def _append_ledger(self, cid: str, kind: str, lock_link: str, ledger_hash: str,
                       from_lane: Optional[str], to_lane: Optional[str], ts: int):
        with self._db() as db:
            db.execute(
                """INSERT INTO artifact_ledger
                   (cid, kind, lock_link, ledger_hash, from_lane, to_lane, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (cid, kind, lock_link, ledger_hash, from_lane, to_lane, ts),
            )
            db.commit()

    # ── mint ──

    def mint(self, owner_lane_link: str, face_svg: str, payload, salt: str) -> dict:
        """Mint an artifact onto the lane whose tip is `owner_lane_link`.

        Returns the artifact record: {cid, commit, genesis (prefix), issued,
        lock_link, ledger_hash, owner_lane}. The raw salt never touches the DB.
        """
        lane = self._resolve_lane_link(owner_lane_link)
        genesis_hash = lane["genesis_hash"]

        cid = compute_cid(face_svg)
        commit = compute_commit(payload, salt)
        issued = _now()

        # The mint lands on the owner's lane as a chain link; the lock is cut
        # to THAT link's hash, so the chain signature covers the lock itself.
        link = self.chain.append(genesis_hash, {
            "kind": "artifact.mint",
            "cid": cid,
            "commit": commit,
            "issued": issued,
        }, created_at=issued)
        lock_link = link["hash"]
        ledger_hash = compute_lock(commit, lock_link)

        with self._db() as db:
            db.execute(
                """INSERT INTO artifacts
                   (cid, commitment, genesis_prefix, owner_lane, lock_link,
                    ledger_hash, salt_commit, face_svg, issued)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (cid, commit, genesis_hash[:GENESIS_PREFIX_LEN], genesis_hash,
                 lock_link, ledger_hash, _sha256_hex(salt), face_svg, issued),
            )
            db.commit()
        self._append_ledger(cid, "mint", lock_link, ledger_hash,
                            from_lane=None, to_lane=genesis_hash, ts=issued)

        return self.get(cid)

    # ── read ──

    def get(self, cid: str) -> Optional[dict]:
        # `commit` is a SQLite reserved word — stored as `commitment`, aliased
        # back to the spec's field name on the way out.
        with self._db() as db:
            row = db.execute(
                """SELECT cid, commitment AS "commit", genesis_prefix, owner_lane,
                          lock_link, ledger_hash, salt_commit, face_svg, issued
                   FROM artifacts WHERE cid = ?""",
                (cid,),
            ).fetchone()
        return dict(row) if row else None

    def ledger(self, cid: str) -> list[dict]:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM artifact_ledger WHERE cid = ? ORDER BY id ASC", (cid,)
            ).fetchall()
        return [dict(r) for r in rows]

    # ── plug ──

    def plug(self, artifact_cid: str, profile_lane_tip: str) -> dict:
        """Dock the artifact into a profile. complete=True only when the
        profile's lane tip is the link the lock is currently cut to."""
        art = self.get(artifact_cid)
        if art is None:
            raise ValueError(f"unknown artifact {artifact_cid[:16]}…")
        candidate = compute_lock(art["commit"], profile_lane_tip)
        complete = candidate == art["ledger_hash"]
        return {
            "cid": artifact_cid,
            "complete": complete,
            "candidate": candidate,
            "ledger_hash": art["ledger_hash"],
            "lock_link": art["lock_link"],
            "owner_lane": art["owner_lane"],
        }

    # ── verify ──

    def verify(self, cid: str) -> dict:
        """The ledger proof: replay every artifact link, recompute each lock,
        and verify the current owner lane's genesis chain."""
        art = self.get(cid)
        if art is None:
            return {"ok": False, "cid": cid, "error": "unknown artifact", "links": []}

        links = self.ledger(cid)
        ok = True
        error = None
        checked = []
        for row in links:
            expected = compute_lock(art["commit"], row["lock_link"])
            row_ok = expected == row["ledger_hash"]
            checked.append({
                "id": row["id"], "kind": row["kind"], "lock_link": row["lock_link"],
                "ledger_hash": row["ledger_hash"], "ok": row_ok,
                "created_at": row["created_at"],
            })
            if not row_ok and ok:
                ok = False
                error = f"ledger row {row['id']} lock mismatch"

        # the artifact's current state must match its latest ledger row
        if links:
            tip = links[-1]
            if tip["ledger_hash"] != art["ledger_hash"] or tip["lock_link"] != art["lock_link"]:
                ok = False
                error = "artifact state diverges from ledger tip"

        chain_result = self.chain.verify(art["owner_lane"]) if self.chain else {"ok": None}
        if chain_result.get("ok") is False:
            ok = False
            error = f"owner lane chain broken: {chain_result.get('error')}"

        return {
            "ok": ok,
            "error": error,
            "cid": cid,
            "genesis_prefix": art["genesis_prefix"],
            "owner_lane": art["owner_lane"],
            "lock_link": art["lock_link"],
            "ledger_hash": art["ledger_hash"],
            "links": checked,
            "chain": chain_result,
        }

    # ── transfer ──

    def transfer(self, cid: str, from_lane: str, to_lane: str) -> dict:
        """Re-cut the lock to a new owner's lane.

        `from_lane` / `to_lane` are lane LINK hashes (tips). The current lock
        must complete against `from_lane` — you cannot transfer what does not
        plug into you. The transfer lands as a link on the NEW owner's lane and
        the lock is re-cut to that link, so the old lane stops completing.
        """
        art = self.get(cid)
        if art is None:
            raise ValueError(f"unknown artifact {cid[:16]}…")

        from_row = self._resolve_lane_link(from_lane)
        to_row = self._resolve_lane_link(to_lane)

        if compute_lock(art["commit"], from_lane) != art["ledger_hash"]:
            raise ValueError("from_lane is not the lane the lock is currently cut to")

        ts = _now()
        link = self.chain.append(to_row["genesis_hash"], {
            "kind": "artifact.transfer",
            "cid": cid,
            "from_lane": from_row["genesis_hash"],
            "from_lock": art["lock_link"],
            "ts": ts,
        }, created_at=ts)
        new_lock_link = link["hash"]
        new_ledger_hash = compute_lock(art["commit"], new_lock_link)

        with self._db() as db:
            db.execute(
                """UPDATE artifacts
                   SET owner_lane = ?, lock_link = ?, ledger_hash = ?
                   WHERE cid = ?""",
                (to_row["genesis_hash"], new_lock_link, new_ledger_hash, cid),
            )
            db.commit()
        self._append_ledger(cid, "transfer", new_lock_link, new_ledger_hash,
                            from_lane=from_row["genesis_hash"],
                            to_lane=to_row["genesis_hash"], ts=ts)

        return self.get(cid)


# ── convenience singleton ────────────────────────────────────────────────────

_store: Optional[ArtifactStore] = None

def get_store(chain: Optional[ChainStore] = None) -> ArtifactStore:
    global _store
    if _store is None:
        _store = ArtifactStore(chain=chain if chain is not None else _gc.get_store())
    return _store
