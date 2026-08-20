"""genesis_chain/store.py — sovereign client hash chain.

Tables:
  chain_links      — append-only SHA-256 links per genesis root
  chain_checkpoints— periodic anchor hashes for pruning / recovery
  chain_proofs     — HMAC proofs of continuity (droplet↔client)

Protocol:
  G0 = { hw, identity_pubkey, created_at, prev: "0"*64 }
  L0 = SHA256(canonical_json(G0))
  L_n = SHA256(canonical_json({ payload..., prev_hash: L_{n-1} }))

Proofs:
  key = HKDF-SHA256(link_hash, info=direction)
  proof = HMAC-SHA256(key, payload_hash || nonce || ts)
"""
from __future__ import annotations

import hashlib, hmac, json, os, sqlite3, time
from typing import Optional

from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes

DB_PATH = os.environ.get(
    "GENESIS_CHAIN_DB",
    "/data/Projects/ATLAS/stores/genesis_chain.sqlite",
)

# ── helpers ──────────────────────────────────────────────────────────────────

def _conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    return sqlite3.connect(DB_PATH)


def _canonical(payload: dict) -> str:
    """Deterministic JSON — sorted keys, no spaces, no trailing newline."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _now() -> int:
    return int(time.time())


def _derive_key(link_hash: str, direction: str = "droplet->client") -> bytes:
    """HKDF-SHA256(link_hash_bytes, info=direction) → 32-byte HMAC key."""
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=direction.encode(),
    ).derive(link_hash.encode())


# ── schema ─────────────────────────────────────────────────────────────────

def init_db():
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS chain_links (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            genesis_hash  TEXT    NOT NULL,
            hash          TEXT    NOT NULL UNIQUE,
            prev_hash     TEXT    NOT NULL,
            canonical_json TEXT   NOT NULL,
            created_at    INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_chain_genesis ON chain_links(genesis_hash);
        CREATE INDEX IF NOT EXISTS idx_chain_hash    ON chain_links(hash);

        CREATE TABLE IF NOT EXISTS chain_checkpoints (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            genesis_hash  TEXT    NOT NULL,
            link_id       INTEGER NOT NULL,
            link_hash     TEXT    NOT NULL,
            created_at    INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ckpt_genesis ON chain_checkpoints(genesis_hash);

        CREATE TABLE IF NOT EXISTS chain_proofs (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            genesis_hash  TEXT    NOT NULL,
            link_hash     TEXT    NOT NULL,
            direction     TEXT    NOT NULL CHECK(direction IN ('droplet->client','client->droplet')),
            nonce         TEXT    NOT NULL,
            payload_hash  TEXT    NOT NULL,
            hmac          TEXT    NOT NULL,
            created_at    INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_proof_link ON chain_proofs(link_hash);
        """)
        db.commit()


# ── ChainStore ─────────────────────────────────────────────────────────────

class ChainStore:
    """Append-only hash chain with ratchet proofs."""

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        init_db()

    # ── internal ──

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    @staticmethod
    def _compute_hash(payload: dict) -> str:
        return hashlib.sha256(_canonical(payload).encode()).hexdigest()

    # ── genesis ──

    def genesis(self, genesis_hash: str, hw: dict, identity_pubkey: str,
                created_at: Optional[int] = None) -> dict:
        """Mint the first link (L0). Returns the link record."""
        ts = created_at or _now()
        payload = {
            "hw": hw,
            "identity_pubkey": identity_pubkey,
            "created_at": ts,
            "prev": "0" * 64,
        }
        h = self._compute_hash(payload)
        with self._db() as db:
            db.execute(
                """INSERT INTO chain_links (genesis_hash, hash, prev_hash, canonical_json, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (genesis_hash, h, "0" * 64, _canonical(payload), ts),
            )
            db.commit()
        return {"genesis_hash": genesis_hash, "hash": h, "prev_hash": "0" * 64,
                "payload": payload, "created_at": ts}

    # ── append ──

    def append(self, genesis_hash: str, payload: dict,
               created_at: Optional[int] = None) -> dict:
        """Append a new link. Automatically injects prev_hash from the tip."""
        tip = self.latest(genesis_hash)
        if tip is None:
            raise ValueError(f"No genesis found for {genesis_hash}; call genesis() first.")

        prev_hash = tip["hash"]
        payload["prev_hash"] = prev_hash
        ts = created_at or _now()
        # remove any caller-injected prev to avoid double keys
        payload.setdefault("created_at", ts)

        h = self._compute_hash(payload)
        with self._db() as db:
            db.execute(
                """INSERT INTO chain_links (genesis_hash, hash, prev_hash, canonical_json, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (genesis_hash, h, prev_hash, _canonical(payload), ts),
            )
            db.commit()
        return {"genesis_hash": genesis_hash, "hash": h, "prev_hash": prev_hash,
                "payload": payload, "created_at": ts}

    # ── read ──

    def get(self, link_hash: str) -> Optional[dict]:
        """Fetch one link by its hash."""
        with self._db() as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT * FROM chain_links WHERE hash = ?", (link_hash,)
            ).fetchone()
        if not row:
            return None
        return dict(row)

    def latest(self, genesis_hash: str) -> Optional[dict]:
        """Return the tip link for a genesis root."""
        with self._db() as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                """SELECT * FROM chain_links
                   WHERE genesis_hash = ?
                   ORDER BY id DESC LIMIT 1""",
                (genesis_hash,),
            ).fetchone()
        if not row:
            return None
        return dict(row)

    def list_links(self, genesis_hash: str, limit: int = 1000,
                   offset: int = 0) -> list[dict]:
        """Return links in chronological order."""
        with self._db() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT * FROM chain_links
                   WHERE genesis_hash = ?
                   ORDER BY id ASC LIMIT ? OFFSET ?""",
                (genesis_hash, limit, offset),
            ).fetchall()
        return [dict(r) for r in rows]

    # ── verify ──

    def verify(self, genesis_hash: str, max_links: Optional[int] = None) -> dict:
        """Replay the chain from genesis; return {ok, links_verified, tip_hash, error}."""
        with self._db() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT * FROM chain_links
                   WHERE genesis_hash = ?
                   ORDER BY id ASC LIMIT ?""",
                (genesis_hash, max_links or -1),
            ).fetchall()

        if not rows:
            return {"ok": False, "links_verified": 0, "tip_hash": None,
                    "error": "no links for genesis_hash"}

        prev_hash = "0" * 64
        for i, row in enumerate(rows):
            payload = json.loads(row["canonical_json"])
            expected = self._compute_hash(payload)
            if row["hash"] != expected:
                return {"ok": False, "links_verified": i, "tip_hash": row["hash"],
                        "error": f"hash mismatch at link id {row['id']}: expected {expected}, got {row['hash']}"}
            if row["prev_hash"] != prev_hash:
                return {"ok": False, "links_verified": i, "tip_hash": row["hash"],
                        "error": f"prev_hash mismatch at link id {row['id']}: expected {prev_hash}, got {row['prev_hash']}"}
            prev_hash = row["hash"]

        return {"ok": True, "links_verified": len(rows), "tip_hash": prev_hash,
                "error": None}

    # ── prove / verify_proof ──

    @staticmethod
    def challenge() -> str:
        """Return a fresh random nonce (hex)."""
        return os.urandom(32).hex()

    def prove(self, link_hash: str, payload: bytes, direction: str = "droplet->client") -> dict:
        """Create an HMAC proof for a payload against a link."""
        nonce = self.challenge()
        ts = _now()
        payload_hash = hashlib.sha256(payload).hexdigest()
        key = _derive_key(link_hash, direction)
        hm = hmac.new(key, f"{payload_hash}:{nonce}:{ts}".encode(), hashlib.sha256).hexdigest()
        # optionally persist for audit
        return {"link_hash": link_hash, "direction": direction,
                "nonce": nonce, "payload_hash": payload_hash,
                "ts": ts, "hmac": hm}

    def verify_proof(self, link_hash: str, payload: bytes, nonce: str,
                     hmac_hex: str, direction: str = "droplet->client",
                     ts: Optional[int] = None, window_seconds: int = 300) -> dict:
        """Verify an HMAC proof. Checks ts window if ts supplied."""
        if ts is not None and abs(_now() - ts) > window_seconds:
            return {"ok": False, "error": "timestamp outside window"}
        payload_hash = hashlib.sha256(payload).hexdigest()
        key = _derive_key(link_hash, direction)
        expected = hmac.new(key, f"{payload_hash}:{nonce}:{ts}".encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, hmac_hex):
            return {"ok": False, "error": "hmac mismatch"}
        return {"ok": True, "error": None}

    # ── checkpoint / prune ──

    def checkpoint(self, genesis_hash: str, every: int = 1000) -> list[dict]:
        """Create checkpoint rows for every Nth link. Idempotent.

        Position is PER-CHAIN (genesis = position 0, never checkpointed — it is
        already the anchor). The old `id % every` used the table's global
        autoincrement, so two devices' chains sharing the id sequence would get
        arbitrary checkpoint spacing (2026-08-19 review).
        """
        with self._db() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT id, hash, created_at,
                          ROW_NUMBER() OVER (ORDER BY id) - 1 AS pos
                   FROM chain_links
                   WHERE genesis_hash = ?
                   ORDER BY id ASC""",
                (genesis_hash,),
            ).fetchall()

            out = []
            for row in rows:
                if row["pos"] == 0 or row["pos"] % every != 0:
                    continue
                db.execute(
                    """INSERT OR IGNORE INTO chain_checkpoints
                       (genesis_hash, link_id, link_hash, created_at)
                       VALUES (?, ?, ?, ?)""",
                    (genesis_hash, row["id"], row["hash"], row["created_at"]),
                )
                out.append({"link_id": row["id"], "link_hash": row["hash"]})
            db.commit()
        return out

    def prune(self, genesis_hash: str, before_link_id: int,
              keep_checkpoints: bool = True) -> dict:
        """Delete links before a given id, but keep (or create) a checkpoint at the prune boundary."""
        with self._db() as db:
            # ensure boundary checkpoint exists
            boundary = db.execute(
                "SELECT hash FROM chain_links WHERE id = ?", (before_link_id,)
            ).fetchone()
            if not boundary:
                raise ValueError(f"Link id {before_link_id} not found")
            boundary_hash = boundary[0]

            if keep_checkpoints:
                db.execute(
                    """INSERT OR IGNORE INTO chain_checkpoints
                       (genesis_hash, link_id, link_hash, created_at)
                       VALUES (?, ?, ?, ?)""",
                    (genesis_hash, before_link_id, boundary_hash, _now()),
                )

            cur = db.execute(
                "DELETE FROM chain_links WHERE genesis_hash = ? AND id < ?",
                (genesis_hash, before_link_id),
            )
            deleted = cur.rowcount
            db.commit()
        return {"deleted": deleted, "boundary_hash": boundary_hash,
                "boundary_link_id": before_link_id}

    # ── proof audit helpers ──

    def save_proof(self, genesis_hash: str, link_hash: str, direction: str,
                   nonce: str, payload_hash: str, hmac_hex: str):
        """Persist a proof for audit / reconciliation."""
        with self._db() as db:
            db.execute(
                """INSERT INTO chain_proofs
                   (genesis_hash, link_hash, direction, nonce, payload_hash, hmac, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (genesis_hash, link_hash, direction, nonce, payload_hash, hmac_hex, _now()),
            )
            db.commit()

    def list_proofs(self, link_hash: str, limit: int = 100) -> list[dict]:
        with self._db() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT * FROM chain_proofs
                   WHERE link_hash = ?
                   ORDER BY id DESC LIMIT ?""",
                (link_hash, limit),
            ).fetchall()
        return [dict(r) for r in rows]


# ── convenience singleton ──────────────────────────────────────────────────

_store: Optional[ChainStore] = None

def get_store() -> ChainStore:
    global _store
    if _store is None:
        _store = ChainStore()
    return _store
