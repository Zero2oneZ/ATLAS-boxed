"""OURO Phase 1 tape — the .bb session log (web v1, JSONL).

A session is a state machine of transitions. The tape is the append-only
projection used for O(1)-ish seek by turn (the renderer is a pure function of a
byte range). v1 stores JSONL at stores/agent_tui_tape.jsonl; the binary
fixed-width 136-byte layout (OURO §8.1) is the v2 Rust target — the field set
is identical, so a v1 tape migrates to v2 by re-encoding.

The tape is NOT the coordination truth — DCC is. The tape is rebuilt from DCC
claims via rebuild_from_dcc(); local edits (EditZone commits, §4) append both
to the tape AND post a DCC claim, so the two never diverge.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Iterable

try:
    from .dcc_bridge import snapshot as dcc_snapshot, claims_for_scope
except ImportError:
    from dcc_bridge import snapshot as dcc_snapshot, claims_for_scope

ATLAS = Path("/data/Projects/ATLAS")
STATE_PATH = ATLAS / "passes" / "ouro_state_v0.json"
TAPE_PATH = ATLAS / "stores" / "agent_tui_tape.jsonl"
IDEX_PATH = ATLAS / "stores" / "agent_tui_tape.idx"

# OURO §3 planes (bit positions in plane_mask).
P0_CONTROL, P1_TASK, P2_MUTATION, P3_AGENT, P4_CONTEXT = 1, 2, 4, 8, 16
PLANE_BY_KIND = {
    "identity": P0_CONTROL, "awareness": P0_CONTROL, "intent": P0_CONTROL,
    "checkpoint": P1_TASK | P2_MUTATION, "state": P3_AGENT,
    "message": P0_CONTROL, "conflict": P1_TASK,
}
STATES = ("OPEN", "RUN", "DONE", "FLAG", "GHOST", "FAIL")


def _state_cfg() -> dict:
    try:
        return json.loads(STATE_PATH.read_text())
    except Exception:
        return {}


def _hash32(text: str) -> str:
    # v1 stand-in for blake3 (stdlib lacks it); 32-byte blake2b digest.
    return hashlib.blake2b(text.encode(), digest_size=32).hexdigest()


def _nanos() -> int:
    return int(time.time_ns())


@dataclass
class Record:
    turn_id: int
    parent_id: int
    ts_nanos: int
    plane_mask: int
    state: str
    entropy: float
    blake3_prompt: str
    blake3_artifact: str
    mutation_pct: float
    agent_bitmap: int
    codie_ref: str
    # denormalized for the web (binary slot resolution is v2):
    scope: str = ""
    agent_id: str = ""
    kind: str = ""
    note: str = ""


class Tape:
    def __init__(self, path: Path = TAPE_PATH, idx_path: Path = IDEX_PATH):
        self.path = path
        self.idx_path = idx_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.touch()
        self._idx: dict[int, int] = {}  # turn_id -> byte offset
        self._load_index()

    # ── index ────────────────────────────────────────────────────────────
    def _load_index(self):
        self._idx = {}
        try:
            for line in self.idx_path.read_text().splitlines():
                if not line.strip():
                    continue
                tid, off = line.split("\t")
                self._idx[int(tid)] = int(off)
        except FileNotFoundError:
            self._rebuild_index()

    def _rebuild_index(self):
        self._idx = {}
        off = 0
        with self.path.open("r") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                    self._idx[int(rec["turn_id"])] = off
                except Exception:
                    pass
                off += len(line.encode())
        self._write_index()

    def _write_index(self):
        self.idx_path.write_text(
            "".join(f"{t}\t{o}\n" for t, o in sorted(self._idx.items()))
        )

    # ── write ────────────────────────────────────────────────────────────
    def _next_turn_id(self) -> int:
        return (max(self._idx) + 1) if self._idx else 1

    def append(self, rec: Record) -> Record:
        if rec.turn_id == 0:
            rec.turn_id = self._next_turn_id()
        line = json.dumps(asdict(rec), separators=(",", ":")) + "\n"
        with self.path.open("ab") as f:
            off = f.tell()
            f.write(line.encode())
        self._idx[rec.turn_id] = off
        self._write_index()
        return rec

    # ── read ─────────────────────────────────────────────────────────────
    def read(self, turn_id: int) -> Record | None:
        off = self._idx.get(turn_id)
        if off is None:
            return None
        with self.path.open("r") as f:
            f.seek(off)
            try:
                return Record(**json.loads(f.readline()))
            except Exception:
                return None

    def range(self, start: int = 1, end: int | None = None) -> list[Record]:
        out: list[Record] = []
        with self.path.open("r") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                    tid = int(rec["turn_id"])
                    if tid < start:
                        continue
                    if end is not None and tid > end:
                        break
                    out.append(Record(**rec))
                except Exception:
                    pass
        return out

    def all_turns(self) -> list[Record]:
        return self.range(1)

    def latest(self) -> Record | None:
        if not self._idx:
            return None
        return self.read(max(self._idx))

    # ── rebuild from DCC ─────────────────────────────────────────────────
    def rebuild_from_dcc(self) -> int:
        """Reconstruct the tape from DCC claims (the coordination truth).
        Returns the number of records written. Append-only tape is wiped first
        on a rebuild (the tape is a derived projection; DCC is authoritative)."""
        self.path.write_text("")
        self._idx = {}
        snap = dcc_snapshot()
        if not snap.get("online"):
            self._write_index()
            return 0
        # claims_for_scope only filters by scope; we want all claims.
        from dcc_bridge import _dcc_json  # type: ignore
        claims = _dcc_json(["claims"]) or []
        parent = 0
        for c in claims:
            kind = c.get("kind", "")
            scope = c.get("scope", "")
            body = c.get("body", {})
            plane = PLANE_BY_KIND.get(kind, P0_CONTROL)
            state = "DONE" if kind in ("checkpoint", "identity", "awareness", "intent") else "RUN"
            rec = Record(
                turn_id=0, parent_id=parent, ts_nanos=int(time.time_ns()),
                plane_mask=plane, state=state, entropy=0.0,
                blake3_prompt=_hash32(scope + kind),
                blake3_artifact=_hash32(json.dumps(body, sort_keys=True)),
                mutation_pct=float(body.get("mutation_pct", 0.0)) if isinstance(body, dict) else 0.0,
                agent_bitmap=0, codie_ref="",
                scope=scope, agent_id=c.get("agent_id", ""), kind=kind,
                note=str(body)[:120] if isinstance(body, dict) else "",
            )
            self.append(rec)
            parent = rec.turn_id
        return len(self._idx)

    # ── query helpers ────────────────────────────────────────────────────
    def for_scope(self, scope: str) -> list[Record]:
        return [r for r in self.all_turns() if r.scope == scope]


# module-level singleton used by the server/edit modules
TAPE = Tape()


# ── turn-body sidecar ───────────────────────────────────────────────────────
# The tape `note` is truncated to 160 chars (the tape is a slim projection). The
# expand view needs the FULL prompt + response text — that lives here, keyed by
# turn_id. Append-only like the tape; never edited in place.
BODIES_PATH = ATLAS / "stores" / "agent_tui_turn_bodies.jsonl"


class Bodies:
    """turn_id → {prompt, response, ts}. Append-only JSONL sidecar."""

    def __init__(self, path: Path = BODIES_PATH):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.touch()
        self._cache: dict[int, dict] = {}
        self._load()

    def _load(self):
        self._cache = {}
        try:
            for line in self.path.read_text().splitlines():
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                    self._cache[int(rec["turn_id"])] = rec
                except Exception:
                    pass
        except FileNotFoundError:
            pass

    def get(self, turn_id: int) -> dict | None:
        return self._cache.get(int(turn_id))

    def append(self, turn_id: int, prompt: str, response: str):
        rec = {"turn_id": int(turn_id), "prompt": prompt, "response": response,
               "ts": _nanos()}
        with self.path.open("ab") as f:
            f.write((json.dumps(rec, separators=(",", ":")) + "\n").encode())
        self._cache[int(turn_id)] = rec
        return rec


BODIES = Bodies()


# ── flag overlay ────────────────────────────────────────────────────────────
# A manual flag marks an existing tape turn as a conflict (red []) WITHOUT
# mutating the append-only tape. The overlay is a small JSON file. Resolving
# removes the flag and appends a fresh green `kind="resolved"` DONE record to
# the tape — so the chain visibly grows a resolution node, and the originally
# flagged piece reverts to its pre-flag state (green).
FLAGS_PATH = ATLAS / "stores" / "agent_tui_flags.json"


def _load_flags() -> dict:
    try:
        return json.loads(FLAGS_PATH.read_text())
    except Exception:
        return {}


def _save_flags(data: dict):
    FLAGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    FLAGS_PATH.write_text(json.dumps(data, indent=2))


def get_flag(turn_id: int) -> dict | None:
    return _load_flags().get(str(int(turn_id)))


def all_flags() -> dict:
    return _load_flags()


def flag_turn(turn_id: int, reason: str = "", conflict_id: int | None = None,
              agent: str = "") -> dict:
    data = _load_flags()
    data[str(int(turn_id))] = {"reason": reason[:200], "conflict_id": conflict_id,
                               "agent": agent, "ts": _nanos()}
    _save_flags(data)
    return data[str(int(turn_id))]


def resolve_turn(turn_id: int, note: str = "", agent: str = "") -> dict:
    """Clear the overlay flag for turn_id and append a green `resolved` record to
    the tape (parent = turn_id, scope = the flagged turn's scope). The flagged
    piece reverts to its pre-flag state; the chain grows a resolution node."""
    data = _load_flags()
    flag = data.pop(str(int(turn_id)), None)
    _save_flags(data)
    rec = TAPE.read(int(turn_id)) if hasattr(TAPE, "read") else None
    scope = rec.scope if rec else "resolved"
    parent = int(turn_id)
    TAPE.append(Record(
        turn_id=0, parent_id=parent, ts_nanos=_nanos(),
        plane_mask=P1_TASK, state="DONE", entropy=0.0,
        blake3_prompt="", blake3_artifact="", mutation_pct=0.0,
        agent_bitmap=0, codie_ref="", scope=scope, agent_id=agent or "human-tom",
        kind="resolved", note=(note or "resolved")[:160],
    ))
    return {"cleared": flag is not None, "resolved_turn": TAPE.latest().turn_id}


# ── turn detail (the expand view) ───────────────────────────────────────────
def turn_detail(turn_id: int) -> dict:
    """Full piece: tape record + full bodies (prompt/response) + child turns
    (turns whose parent_id == turn_id) + linked DCC conflict on the scope."""
    rec = TAPE.read(int(turn_id))
    if rec is None:
        return {"error": "turn not found", "turn_id": int(turn_id)}
    body = BODIES.get(int(turn_id)) or {}
    children = [r for r in TAPE.all_turns() if r.parent_id == int(turn_id)]
    flag = get_flag(int(turn_id))
    # linked DCC conflict on the scope (lazy import avoids any cycle)
    conflict = None
    try:
        from dcc_bridge import _dcc_json  # type: ignore
        conflicts = _dcc_json(["conflicts"]) or []
        conflict = next((c for c in conflicts
                         if c.get("scope") == rec.scope
                         and c.get("status") in ("open", "reconciling")), None)
    except Exception:
        pass
    return {
        "turn_id": int(turn_id),
        "record": {k: getattr(rec, k) for k in rec.__dataclass_fields__},
        "body": {"prompt": body.get("prompt", ""), "response": body.get("response", "")},
        "children": [{k: getattr(c, k) for k in c.__dataclass_fields__} for c in children],
        "flag": flag,
        "conflict": conflict,
    }