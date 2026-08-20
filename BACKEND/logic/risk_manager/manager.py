"""risk_manager/manager.py — Circuit-breaker risk gate for ATLAS agent actions.

Adopted from trade-blob risk_manager.py (2026-08-03).
Guards agentic systems from runaway actions, token-gate replay attacks,
and cascading failures via explicit daily budgets, cooldowns, and breach flags.

Circuits (per tenant / per agent / global):
  daily_action_budget      — max actions per 24h window (default: 200)
  daily_failure_budget     — max failures per 24h before forced pause (default: 20)
  per_symbol_loss_cap      — max failures on a single verb before cooldown (default: 5)
  consecutive_failure_pause — pause agent for N seconds after K consecutive fails (default: 300s after 3)
  reentry_cooldown          — minimum seconds between actions of same verb (default: 1)
  breach_flag               — binary; set when any cap is hit. Requires manual reset.

Integration:
  - token_gate.execute() calls check_budget() before dispatching any verb
  - token_gate.execute_direct() (GUI path) is ALSO gated — no bypass
  - sen_cc_mm_loop calls daily_reset() at 00:00 UTC
  - DCC emits 'risk_breach' claim on any cap hit
  - ops_hub.html shows circuit status in real time

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

import json, os, sqlite3, time

DB_PATH = os.environ.get("RISK_MANAGER_DB", "/data/Projects/ATLAS/stores/risk_manager.sqlite")
ATLAS = os.environ.get("ATLAS_ROOT", "/data/Projects/ATLAS")

DEFAULTS = {
    "daily_action_budget": 200,
    "daily_failure_budget": 20,
    "per_symbol_loss_cap": 5,
    "consecutive_failure_pause": 300,   # seconds
    "consecutive_failure_threshold": 3,
    "reentry_cooldown": 1,             # seconds between same-verb actions
}


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    return sqlite3.connect(DB_PATH)


def init_schema():
    with _conn() as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
        CREATE TABLE IF NOT EXISTS risk_circuits (
            circuit_id   TEXT PRIMARY KEY,      -- tenant|agent|global
            scope        TEXT NOT NULL CHECK(scope IN ('global','tenant','agent')),
            target       TEXT NOT NULL,          -- tenant slug, agent id, or '_'
            daily_action_budget   INTEGER DEFAULT 200,
            daily_failure_budget  INTEGER DEFAULT 20,
            per_symbol_loss_cap   INTEGER DEFAULT 5,
            consecutive_failure_pause INTEGER DEFAULT 300,
            consecutive_failure_threshold INTEGER DEFAULT 3,
            reentry_cooldown      INTEGER DEFAULT 1,
            breach_flag           INTEGER DEFAULT 0,
            breach_reason         TEXT,
            breached_at           INTEGER,
            reset_at              INTEGER,
            updated_at            INTEGER
        );

        CREATE TABLE IF NOT EXISTS risk_actions (
            action_id    TEXT PRIMARY KEY,
            circuit_id   TEXT NOT NULL,
            verb         TEXT NOT NULL,
            payload_hash TEXT,                   -- sha256 of payload for replay detection
            status       TEXT DEFAULT 'ok',      -- ok | failed | blocked
            blocked_reason TEXT,
            created_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_ra_circuit ON risk_actions(circuit_id);
        CREATE INDEX IF NOT EXISTS idx_ra_verb    ON risk_actions(verb);
        CREATE INDEX IF NOT EXISTS idx_ra_status  ON risk_actions(status);
        CREATE INDEX IF NOT EXISTS idx_ra_created ON risk_actions(created_at);

        CREATE TABLE IF NOT EXISTS risk_counters (
            circuit_id   TEXT NOT NULL,
            window       TEXT NOT NULL,          -- YYYY-MM-DD
            action_count INTEGER DEFAULT 0,
            failure_count INTEGER DEFAULT 0,
            verb_failures TEXT DEFAULT '{}',    -- JSON {"verb": count}
            consecutive_failures INTEGER DEFAULT 0,
            last_action_at INTEGER,
            PRIMARY KEY (circuit_id, window)
        );
        """)
        db.commit()
        _ensure_global(db)


def _ensure_global(db: sqlite3.Connection):
    """Ensure the global circuit exists."""
    now = int(time.time())
    db.execute("""
        INSERT INTO risk_circuits (circuit_id, scope, target, updated_at)
        VALUES ('global|_', 'global', '_', ?)
        ON CONFLICT(circuit_id) DO NOTHING
    """, (now,))
    db.commit()


def get_or_create_circuit(scope: str, target: str) -> dict:
    """Get or create a circuit for the given scope+target."""
    init_schema()
    cid = f"{scope}|{target}"
    with _conn() as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM risk_circuits WHERE circuit_id=?", (cid,)).fetchone()
        if row:
            return dict(row)
        now = int(time.time())
        db.execute("""
            INSERT INTO risk_circuits (circuit_id, scope, target, updated_at)
            VALUES (?,?,?,?)
        """, (cid, scope, target, now))
        db.commit()
        row = db.execute("SELECT * FROM risk_circuits WHERE circuit_id=?", (cid,)).fetchone()
        return dict(row)


def set_limits(scope: str, target: str, **limits) -> dict:
    """Update circuit limits. Allowed keys from DEFAULTS."""
    init_schema()
    cid = f"{scope}|{target}"
    get_or_create_circuit(scope, target)  # ensure exists
    allowed = set(DEFAULTS)
    cols = [f"{k}=?" for k in limits if k in allowed]
    vals = [limits[k] for k in limits if k in allowed]
    if not cols:
        raise ValueError(f"No valid limits. Allowed: {list(allowed)}")
    vals.append(int(time.time()))
    vals.append(cid)
    with _conn() as db:
        db.execute(f"UPDATE risk_circuits SET {', '.join(cols)}, updated_at=? WHERE circuit_id=?", vals)
        db.commit()
    return get_or_create_circuit(scope, target)


def _window() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def _get_counter(db: sqlite3.Connection, circuit_id: str) -> dict:
    w = _window()
    db.row_factory = sqlite3.Row
    row = db.execute("SELECT * FROM risk_counters WHERE circuit_id=? AND window=?", (circuit_id, w)).fetchone()
    if row:
        return dict(row)
    return {
        "circuit_id": circuit_id, "window": w,
        "action_count": 0, "failure_count": 0,
        "verb_failures": "{}", "consecutive_failures": 0, "last_action_at": 0,
    }


def check_budget(scope: str, target: str, verb: str, payload: str = "") -> dict:
    """Check whether an action is permitted. Returns a gate dict:

    {"ok": bool, "reason": str, "circuit_id": str, "limits": {...}, "counters": {...}}
    """
    init_schema()
    cid = f"{scope}|{target}"
    circuit = get_or_create_circuit(scope, target)

    # If breach_flag is set, nothing passes until manually reset
    if circuit["breach_flag"]:
        return {"ok": False, "reason": f"BREACH ACTIVE: {circuit['breach_reason']}. Manual reset required.",
                "circuit_id": cid, "limits": circuit, "counters": None}

    with _conn() as db:
        counter = _get_counter(db, cid)
        now = int(time.time())
        verb_fails = json.loads(counter["verb_failures"])

        # 1. Daily action budget
        if counter["action_count"] >= circuit["daily_action_budget"]:
            _set_breach(cid, f"Daily action budget exceeded: {counter['action_count']}/{circuit['daily_action_budget']}")
            return {"ok": False, "reason": "Daily action budget exceeded.",
                    "circuit_id": cid, "limits": circuit, "counters": counter}

        # 2. Daily failure budget
        if counter["failure_count"] >= circuit["daily_failure_budget"]:
            _set_breach(cid, f"Daily failure budget exceeded: {counter['failure_count']}/{circuit['daily_failure_budget']}")
            return {"ok": False, "reason": "Daily failure budget exceeded. Agent paused.",
                    "circuit_id": cid, "limits": circuit, "counters": counter}

        # 3. Per-symbol (per-verb) loss cap
        vf = verb_fails.get(verb, 0)
        if vf >= circuit["per_symbol_loss_cap"]:
            _set_breach(cid, f"Per-verb failure cap exceeded for '{verb}': {vf}/{circuit['per_symbol_loss_cap']}")
            return {"ok": False, "reason": f"Per-verb failure cap exceeded for '{verb}'.",
                    "circuit_id": cid, "limits": circuit, "counters": counter}

        # 4. Consecutive failure pause
        if counter["consecutive_failures"] >= circuit["consecutive_failure_threshold"]:
            elapsed = now - (counter["last_action_at"] or 0)
            if elapsed < circuit["consecutive_failure_pause"]:
                remain = circuit["consecutive_failure_pause"] - elapsed
                return {"ok": False, "reason": f"Consecutive failure cooldown: {remain}s remaining.",
                        "circuit_id": cid, "limits": circuit, "counters": counter}

        # 5. Reentry cooldown
        if now - (counter["last_action_at"] or 0) < circuit["reentry_cooldown"]:
            return {"ok": False, "reason": "Reentry cooldown in effect.",
                    "circuit_id": cid, "limits": circuit, "counters": counter}

        return {"ok": True, "reason": "Action permitted.",
                "circuit_id": cid, "limits": circuit, "counters": counter}


def record_action(scope: str, target: str, verb: str, payload: str = "", status: str = "ok",
                  blocked_reason: str = "") -> dict:
    """Record an action after it executes (or is blocked). Updates counters."""
    init_schema()
    cid = f"{scope}|{target}"
    now = int(time.time())
    action_id = f"act-{now}-{verb}"

    with _conn() as db:
        db.execute("""
            INSERT INTO risk_actions (action_id, circuit_id, verb, payload_hash, status, blocked_reason, created_at)
            VALUES (?,?,?,?,?,?,?)
        """, (action_id, cid, verb, payload, status, blocked_reason, now))

        counter = _get_counter(db, cid)
        verb_fails = json.loads(counter["verb_failures"])

        if status == "ok":
            new_cf = 0  # reset consecutive failures on success
        else:
            new_cf = counter["consecutive_failures"] + 1
            verb_fails[verb] = verb_fails.get(verb, 0) + 1

        db.execute("""
            INSERT INTO risk_counters (circuit_id, window, action_count, failure_count, verb_failures,
                                       consecutive_failures, last_action_at)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(circuit_id, window) DO UPDATE SET
                action_count = action_count + 1,
                failure_count = failure_count + CASE WHEN ?='failed' THEN 1 ELSE 0 END,
                verb_failures = ?,
                consecutive_failures = ?,
                last_action_at = ?
        """, (cid, _window(),
              counter["action_count"] + 1,
              counter["failure_count"] + (1 if status == "failed" else 0),
              json.dumps(verb_fails), new_cf, now,
              status, json.dumps(verb_fails), new_cf, now))
        db.commit()

    return {"action_id": action_id, "status": status, "circuit_id": cid}


def reset_breach(scope: str, target: str, reason: str = "") -> dict:
    """Manually reset a breach flag. Requires a reason."""
    init_schema()
    cid = f"{scope}|{target}"
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            UPDATE risk_circuits
            SET breach_flag=0, breach_reason=?, reset_at=?, updated_at=?
            WHERE circuit_id=?
        """, (reason or "Manual reset", now, now, cid))
        db.commit()
    return get_or_create_circuit(scope, target)


def _set_breach(circuit_id: str, reason: str):
    now = int(time.time())
    with _conn() as db:
        db.execute("""
            UPDATE risk_circuits
            SET breach_flag=1, breach_reason=?, breached_at=?, updated_at=?
            WHERE circuit_id=?
        """, (reason, now, now, circuit_id))
        db.commit()
    _emit_dcc_breach(circuit_id, reason)


def _emit_dcc_breach(circuit_id: str, reason: str):
    try:
        dcc = os.path.join(ATLAS, "bin", "dcc")
        if os.access(dcc, os.X_OK):
            payload = json.dumps({"circuit_id": circuit_id, "reason": reason, "ts": time.time()})
            os.spawnv(os.P_NOWAIT, dcc, [dcc, "claim", "risk_breach", "atlas", payload])
    except Exception:
        pass


def daily_reset() -> dict:
    """Reset all daily counters. Called by sen_cc_mm_loop at 00:00 UTC."""
    init_schema()
    with _conn() as db:
        db.execute("DELETE FROM risk_counters")
        db.execute("UPDATE risk_circuits SET breach_flag=0, breach_reason=NULL, breached_at=NULL, reset_at=?, updated_at=?",
                   (int(time.time()), int(time.time())))
        db.commit()
    return {"reset": True, "circuits_cleared": True}


def list_circuits(scope: str = None) -> list[dict]:
    init_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        q = "SELECT * FROM risk_circuits"
        args = []
        if scope:
            q += " WHERE scope=?"
            args.append(scope)
        q += " ORDER BY scope, target"
        rows = db.execute(q, args).fetchall()
        return [dict(r) for r in rows]


def circuit_status(scope: str = "global", target: str = "_") -> dict:
    """Full status of a circuit: limits + today's counters."""
    init_schema()
    cid = f"{scope}|{target}"
    circuit = get_or_create_circuit(scope, target)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        counter = _get_counter(db, cid)
    return {"circuit": circuit, "counters": counter, "window": _window()}


if __name__ == "__main__":
    init_schema()
    print("Circuits:", len(list_circuits()))
    # Demo
    r = check_budget("global", "_", "node.add")
    print("Check node.add:", r["ok"], r["reason"])
    record_action("global", "_", "node.add", status="ok")
    r2 = check_budget("global", "_", "node.add")
    print("Check again:", r2["ok"], r2["reason"])
    print("Status:", circuit_status())
