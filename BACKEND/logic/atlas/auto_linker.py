"""
auto_linker.py — Scale-ready auto-linker for ColdCache.

Fires on every chat_turn insert. Creates links via:
  1. Same-mask affinity    — same persona across streams = link
  2. File-touch overlap     — same file modified = link
  3. Lexical overlap        — Jaccard similarity on snippets ≥ threshold
  4. Temporal proximity     — same stream, within window = link
  5. Semantic proximity     — embedding cosine similarity ≥ threshold

Design for scale:
  - Batched writes (queue + flush every N ms)
  - Lexical index in SQLite FTS (optional)
  - Embedding cache keyed by cold_hash
  - Background thread for heavy compute
"""
import json, time, sqlite3, re, math, os, threading, queue
from typing import List, Dict, Any, Optional, Tuple
from collections import Counter

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
DB_PATH = f"{ATLAS}/stores/bot_memory.sqlite"

# ── Config ────────────────────────────────────────────────────────────
SAME_MASK_BOOST = 0.35
FILE_TOUCH_BOOST = 0.50
TEMPORAL_BOOST = 0.20
LEXICAL_THRESHOLD = 0.40   # Jaccard on token sets
SEMANTIC_THRESHOLD = 0.75  # cosine on embeddings
TEMPORAL_WINDOW_S = 300    # 5 minutes
BATCH_FLUSH_MS = 500       # write queue flush interval
MAX_BATCH_SIZE = 100

# ── Lexical helpers ──────────────────────────────────────────────────
_re_word = re.compile(r"[a-z0-9_]+")

def _tokens(text: str) -> set:
    """Normalized word tokens for Jaccard."""
    return set(_re_word.findall(text.lower()))

def _jaccard(a: str, b: str) -> float:
    s1, s2 = _tokens(a), _tokens(b)
    if not s1 or not s2:
        return 0.0
    inter = len(s1 & s2)
    union = len(s1 | s2)
    return inter / union if union else 0.0

# ── Embedding helpers (lazy load) ─────────────────────────────────────
_embedder = None

def _get_embedder():
    global _embedder
    if _embedder is not None:
        return _embedder
    try:
        # Prefer sentence-transformers if installed
        from sentence_transformers import SentenceTransformer
        _embedder = SentenceTransformer("all-MiniLM-L6-v2")
        return _embedder
    except ImportError:
        pass
    try:
        # Fallback: nomic-embed via ollama/local API
        import urllib.request
        def _ollama_embed(texts: List[str]) -> List[List[float]]:
            body = json.dumps({"model": "nomic-embed-text", "input": texts}).encode()
            req = urllib.request.Request(
                "http://127.0.0.1:11434/api/embed",
                data=body, headers={"Content-Type": "application/json"}, method="POST"
            )
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = json.loads(resp.read().decode())
                    return data.get("embeddings", [])
            except Exception:
                return []
        _embedder = _ollama_embed
        return _embedder
    except Exception:
        pass
    # Last resort: identity (no embeddings)
    _embedder = lambda texts: [[0.0] * 768 for _ in texts]
    return _embedder

def _embedding(text: str) -> Optional[List[float]]:
    emb = _get_embedder()
    if hasattr(emb, "encode"):
        # sentence-transformers
        return emb.encode([text], normalize_embeddings=True).tolist()[0]
    # callable fallback
    return emb([text])[0] if emb else None

def _cosine(a: List[float], b: List[float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0

# ── AutoLinker core ───────────────────────────────────────────────────
class AutoLinker:
    """Background batched link builder for ColdCache."""

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._ensure_schema()
        self._queue: queue.Queue = queue.Queue()
        self._shutdown = threading.Event()
        self._flush_thread = threading.Thread(target=self._flush_loop, daemon=True)
        self._flush_thread.start()

    def _ensure_schema(self):
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        # Embedding cache table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS embedding_cache (
                cold_hash TEXT PRIMARY KEY,
                vector_json TEXT NOT NULL,
                model TEXT DEFAULT 'unknown',
                ts REAL NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS ix_emb_ts ON embedding_cache(ts)")
        conn.close()

    # ── Public: enqueue a label for linking ────────────────────────────
    def enqueue(self, label: Dict):
        """Called by server.py on every new cold label. Non-blocking."""
        self._queue.put(label, block=False)

    def shutdown(self):
        self._shutdown.set()
        self._flush_thread.join(timeout=2.0)

    # ── Background flush loop ───────────────────────────────────────────
    def _flush_loop(self):
        batch = []
        last_flush = time.time()
        while not self._shutdown.is_set():
            try:
                item = self._queue.get(timeout=BATCH_FLUSH_MS / 1000)
                batch.append(item)
            except queue.Empty:
                pass

            now = time.time()
            if len(batch) >= MAX_BATCH_SIZE or (batch and now - last_flush >= BATCH_FLUSH_MS / 1000):
                self._process_batch(batch)
                batch = []
                last_flush = now

        if batch:
            self._process_batch(batch)

    # ── Batch processing: the linking engine ──────────────────────────
    def _process_batch(self, batch: List[Dict]):
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        try:
            for label in batch:
                self._link_one(label, conn)
        finally:
            conn.close()

    def _link_one(self, label: Dict, conn: sqlite3.Connection):
        cold_hash = label["cold_hash"]
        stream_id = label.get("stream_id", "")
        slot = label.get("slot", "")
        type_ = label.get("type", "")
        snippet = label.get("snippet", "")
        ts = label.get("ts", time.time())
        meta = label.get("meta", {})
        mask = meta.get("mask", "")
        files = meta.get("files", [])

        links: List[Tuple[str, str, float]] = []  # (from, to, score)

        # 1. Temporal proximity: same stream, recent labels
        if stream_id:
            rows = conn.execute("""
                SELECT cold_hash, snippet, meta_json, ts FROM cold_labels
                WHERE stream_id = ? AND cold_hash != ? AND ts > ?
                ORDER BY ts DESC LIMIT 20
            """, (stream_id, cold_hash, ts - TEMPORAL_WINDOW_S)).fetchall()
            for r in rows:
                score = TEMPORAL_BOOST * max(0, 1 - (ts - r[3]) / TEMPORAL_WINDOW_S)
                if score > 0.05:
                    links.append((cold_hash, r[0], score))

        # 2. Same-mask affinity: other streams where this mask appeared
        if mask and slot in ("chat", "behavior"):
            rows = conn.execute("""
                SELECT DISTINCT c.cold_hash, c.snippet, c.ts
                FROM cold_labels c
                WHERE c.cold_hash != ?
                  AND c.meta_json LIKE ?
                  AND c.slot IN ('chat','behavior')
                ORDER BY c.ts DESC LIMIT 30
            """, (cold_hash, f'%"mask":"{mask}"%')).fetchall()
            for r in rows:
                # Don't double-link if already temporal-linked
                if not any(l[1] == r[0] for l in links):
                    links.append((cold_hash, r[0], SAME_MASK_BOOST))

        # 3. File-touch overlap: same files touched
        if files:
            placeholders = ",".join("?" for _ in files)
            rows = conn.execute(f"""
                SELECT DISTINCT c.cold_hash, c.snippet, c.ts
                FROM cold_labels c
                WHERE c.cold_hash != ?
                  AND c.meta_json LIKE '%\"files\":%'
                  AND c.meta_json REGEXP ?
                ORDER BY c.ts DESC LIMIT 20
            """, (cold_hash, "|".join(re.escape(f) for f in files))).fetchall()
            for r in rows:
                if not any(l[1] == r[0] for l in links):
                    links.append((cold_hash, r[0], FILE_TOUCH_BOOST))

        # 4. Lexical overlap on snippets
        if snippet:
            # Fetch recent unlinked candidates from same slot
            rows = conn.execute("""
                SELECT cold_hash, snippet FROM cold_labels
                WHERE cold_hash != ? AND slot = ?
                ORDER BY ts DESC LIMIT 50
            """, (cold_hash, slot)).fetchall()
            for r in rows:
                if any(l[1] == r[0] for l in links):
                    continue
                j = _jaccard(snippet, r[1] or "")
                if j >= LEXICAL_THRESHOLD:
                    links.append((cold_hash, r[0], j))

        # 5. Semantic proximity via embeddings
        if snippet:
            emb = self._get_or_compute_embedding(cold_hash, snippet, conn)
            if emb:
                # Find candidates without embeddings yet
                rows = conn.execute("""
                    SELECT c.cold_hash, c.snippet, e.vector_json
                    FROM cold_labels c
                    LEFT JOIN embedding_cache e ON c.cold_hash = e.cold_hash
                    WHERE c.cold_hash != ? AND c.slot = ?
                    ORDER BY c.ts DESC LIMIT 30
                """, (cold_hash, slot)).fetchall()
                for r in rows:
                    if any(l[1] == r[0] for l in links):
                        continue
                    other_emb = self._parse_emb(r[2]) if r[2] else None
                    if other_emb is None and r[1]:
                        other_emb = self._get_or_compute_embedding(r[0], r[1], conn)
                    if other_emb:
                        sim = _cosine(emb, other_emb)
                        if sim >= SEMANTIC_THRESHOLD:
                            links.append((cold_hash, r[0], sim))

        # Write all deduplicated links
        seen = set()
        for from_h, to_h, score in links:
            key = tuple(sorted([from_h, to_h]))
            if key in seen:
                continue
            seen.add(key)
            conn.execute("""
                INSERT OR REPLACE INTO nonlinear_links(from_hash, to_hash, link_type, score, ts)
                VALUES(?,?,?,?,?)
            """, (from_h, to_h, "auto", round(score, 4), ts))

    # ── Embedding cache ───────────────────────────────────────────────
    def _get_or_compute_embedding(self, cold_hash: str, text: str,
                                    conn: sqlite3.Connection) -> Optional[List[float]]:
        row = conn.execute(
            "SELECT vector_json FROM embedding_cache WHERE cold_hash = ?",
            (cold_hash,)
        ).fetchone()
        if row:
            return self._parse_emb(row[0])
        vec = _embedding(text)
        if vec:
            conn.execute(
                "INSERT OR REPLACE INTO embedding_cache(cold_hash, vector_json, model, ts) VALUES(?,?,?,?)",
                (cold_hash, json.dumps(vec), "auto_linker", time.time())
            )
        return vec

    @staticmethod
    def _parse_emb(raw: Any) -> Optional[List[float]]:
        if not raw:
            return None
        try:
            if isinstance(raw, str):
                return json.loads(raw)
            return list(raw)
        except Exception:
            return None

    # ── Prune ───────────────────────────────────────────────────────────
    def prune_embeddings(self, older_than: float = 86400 * 30):
        """Remove embeddings older than N seconds (default 30 days)."""
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        cutoff = time.time() - older_than
        conn.execute("DELETE FROM embedding_cache WHERE ts < ?", (cutoff,))
        conn.close()

# ── Singleton for server.py import ──────────────────────────────────
_default_linker: Optional[AutoLinker] = None

def get_linker(db_path: str = DB_PATH) -> AutoLinker:
    global _default_linker
    if _default_linker is None:
        _default_linker = AutoLinker(db_path)
    return _default_linker

def enqueue_label(label: Dict):
    """Convenience: enqueue from server.py without holding a reference."""
    get_linker().enqueue(label)
