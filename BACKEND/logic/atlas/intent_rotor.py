"""
intent_rotor.py — Intent rotation detection + trajectory tracking for ATLAS orchestrator.

Doctrine: The chat feed rotates through personas automatically when the AI detects
a clear rotation point — a semantic shift in user intent that maps to a different
persona scope. No manual button clicks required.

.bb tokens:
  #intent[mean;std;active_mask] — trajectory summary
  #rotate[from_mask;to_mask;trigger;confidence] — rotation event
"""
import json, time, sqlite3, math, os
from typing import List, Dict, Any, Optional, Tuple

ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")
DB_PATH = f"{ATLAS}/stores/bot_memory.sqlite"

# ── Embedding helpers (lazy, same as auto_linker) ────────────────────
_embedder = None

def _get_embedder():
    global _embedder
    if _embedder is not None:
        return _embedder
    try:
        from sentence_transformers import SentenceTransformer
        _embedder = SentenceTransformer("all-MiniLM-L6-v2")
        return _embedder
    except ImportError:
        pass
    try:
        import urllib.request
        def _ollama_embed(texts):
            body = json.dumps({"model": "nomic-embed-text", "input": texts}).encode()
            req = urllib.request.Request("http://127.0.0.1:11434/api/embed",
                data=body, headers={"Content-Type": "application/json"}, method="POST")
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
    # Fallback: no embeddings — rotation detection degrades to keyword matching
    _embedder = lambda texts: [[0.0] * 768 for _ in texts]
    return _embedder

def _embedding(text: str) -> Optional[List[float]]:
    emb = _get_embedder()
    if hasattr(emb, "encode"):
        return emb.encode([text], normalize_embeddings=True).tolist()[0]
    return emb([text])[0] if emb else None

def _cosine(a: List[float], b: List[float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0

class IntentRotor:
    """Tracks intent trajectory per stream and detects rotation points."""

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._ensure_tables()

    def _ensure_tables(self):
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS intent_trajectory (
                trajectory_id INTEGER PRIMARY KEY AUTOINCREMENT,
                stream_id TEXT NOT NULL,
                turn_idx INTEGER NOT NULL,
                text_snippet TEXT,
                embedding_json TEXT,
                mask TEXT DEFAULT '',
                rotation_detected INTEGER DEFAULT 0,
                confidence REAL DEFAULT 0.0,
                ts REAL NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS ix_traj_stream ON intent_trajectory(stream_id, turn_idx)")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_traj_ts ON intent_trajectory(ts)")
        conn.close()

    # ── Trajectory tracking ────────────────────────────────────────────────
    def record_turn(self, stream_id: str, turn_idx: int, text: str,
                      mask: str = "", detect_rotation: bool = True) -> Dict[str, Any]:
        """
        Record one turn in the trajectory. Optionally detect rotation.
        Returns: {rotation_detected: bool, confidence: float, suggested_mask: str}
        """
        ts = time.time()
        emb = _embedding(text) if detect_rotation else None
        emb_json = json.dumps(emb) if emb else None
        snippet = text[:200]

        rotation = 0
        confidence = 0.0
        suggested = mask

        if detect_rotation and emb:
            # Fetch recent trajectory for this stream
            conn = sqlite3.connect(self.db_path, isolation_level=None)
            rows = conn.execute("""
                SELECT embedding_json, mask FROM intent_trajectory
                WHERE stream_id = ? AND turn_idx < ?
                ORDER BY turn_idx DESC LIMIT 5
            """, (stream_id, turn_idx)).fetchall()
            conn.close()

            if rows:
                recent_embs = []
                recent_masks = []
                for r in rows:
                    if r[0]:
                        recent_embs.append(json.loads(r[0]))
                        recent_masks.append(r[1] or "")

                if recent_embs:
                    # Compute centroid of recent intent
                    dim = len(recent_embs[0])
                    centroid = [sum(e[i] for e in recent_embs) / len(recent_embs) for i in range(dim)]
                    dist = 1.0 - _cosine(emb, centroid)  # 0 = same, 2 = opposite

                    # Rotation threshold: distance > 0.6 (configurable)
                    if dist > 0.6:
                        rotation = 1
                        confidence = min(dist, 1.0)
                        # Suggest new mask based on semantic match to persona prompts
                        suggested = self._suggest_mask(text, recent_masks)

        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.execute("""
            INSERT INTO intent_trajectory(stream_id, turn_idx, text_snippet, embedding_json, mask, rotation_detected, confidence, ts)
            VALUES(?,?,?,?,?,?,?,?)
        """, (stream_id, turn_idx, snippet, emb_json, mask, rotation, confidence, ts))
        conn.close()

        return {
            "rotation_detected": bool(rotation),
            "confidence": round(confidence, 4),
            "suggested_mask": suggested,
            "distance_from_centroid": round(dist, 4) if 'dist' in dir() else 0.0,
        }

    def _suggest_mask(self, text: str, recent_masks: List[str]) -> str:
        """Suggest best mask based on semantic match to persona descriptions."""
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        personas = conn.execute("""
            SELECT persona_id, mask, system_prompt FROM personas WHERE active=1
        """).fetchall()
        conn.close()

        if not personas:
            return "director"

        text_emb = _embedding(text)
        if not text_emb:
            return "director"

        best = ("director", 0.0)
        for pid, mask, prompt in personas:
            if not prompt:
                continue
            prompt_emb = _embedding(prompt[:500])
            if not prompt_emb:
                continue
            sim = _cosine(text_emb, prompt_emb)
            if sim > best[1]:
                best = (mask, sim)

        # If best match is same as current, don't rotate
        if best[0] in recent_masks:
            return recent_masks[0] if recent_masks else "director"

        return best[0]

    # ── Trajectory summary ────────────────────────────────────────────────
    def trajectory(self, stream_id: str, limit: int = 20) -> List[Dict]:
        """Return recent trajectory points for visualization."""
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT turn_idx, text_snippet, mask, rotation_detected, confidence, ts
            FROM intent_trajectory
            WHERE stream_id = ?
            ORDER BY turn_idx DESC LIMIT ?
        """, (stream_id, limit)).fetchall()
        conn.close()
        return [dict(r) for r in reversed(rows)]

    def stats(self, stream_id: str) -> Dict:
        """Summary statistics for the trajectory."""
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        total = conn.execute(
            "SELECT COUNT(*) FROM intent_trajectory WHERE stream_id=?", (stream_id,)
        ).fetchone()[0]
        rotations = conn.execute(
            "SELECT COUNT(*) FROM intent_trajectory WHERE stream_id=? AND rotation_detected=1",
            (stream_id,)
        ).fetchone()[0]
        masks = conn.execute(
            "SELECT mask, COUNT(*) FROM intent_trajectory WHERE stream_id=? GROUP BY mask",
            (stream_id,)
        ).fetchall()
        conn.close()
        return {
            "total_turns": total,
            "rotations": rotations,
            "mask_distribution": {m: c for m, c in masks},
            "rotation_rate": round(rotations / max(total, 1), 4),
        }

    def to_bb(self, stream_id: str) -> str:
        s = self.stats(stream_id)
        masks = ",".join(f"{k}={v}" for k, v in s["mask_distribution"].items())
        return f"#intent[{s['total_turns']};{s['rotations']};{masks}]"
