"""automation_graph/recorder.py — Automation recording sessions.

The user hits "record", gives a prompt ("renew my license at the DMV"), and
drives the browser. Every navigation, click, input, and scroll lands here as
an ordered event stream. When they stop (or go idle), a frontier LLM pass
(analyze.py) separates LOCAL data (my email account, my name, my PDF) from
PROCESS data (open DMV site, fill form, submit) and infers the async DAG that
becomes a runnable automation_graph workflow.

The discipline: a recording is RAW TRUTH — append-only events, never edited.
The LLM reads it; it never writes back into it. Separation output lives in
recordings.analysis_json.

Tables:
  recording_sessions — one per recording stint
  recording_events   — append-only event stream
  recording_notes    — post-prompt comments (the idle toast writes here)
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "automation_graph.db"

# How long with no events before the client shows the "anything to add?" toast.
IDLE_TOAST_SECONDS = 45

EVENT_KINDS = ("nav", "click", "input", "scroll", "select", "submit",
               "tab_open", "tab_close", "key", "marker", "clipboard")


def _conn():
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _row(r):
    return {k: r[k] for k in r.keys()} if r else None


def init():
    conn = _conn()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS recording_sessions (
            session_id   TEXT PRIMARY KEY,
            prompt       TEXT NOT NULL,          -- what the user said they were doing
            owner_id     TEXT,
            status       TEXT DEFAULT 'recording'
                         CHECK(status IN ('recording','idle_prompted','stopped','analyzed','promoted')),
            origin       TEXT DEFAULT 'client',  -- client | headless_droplet
            started_at   REAL,
            stopped_at   REAL,
            event_count  INTEGER DEFAULT 0,
            analysis_json TEXT,                  -- the LLM separation+DAG output
            workflow_id  TEXT                    -- set when promoted into automation_graph
        );
        CREATE TABLE IF NOT EXISTS recording_events (
            event_id     TEXT PRIMARY KEY,
            session_id   TEXT NOT NULL REFERENCES recording_sessions(session_id) ON DELETE CASCADE,
            seq          INTEGER NOT NULL,        -- monotonic per session
            ts           REAL NOT NULL,
            kind         TEXT NOT NULL,           -- nav|click|input|scroll|select|submit|tab_*|key|marker|clipboard
            url          TEXT,
            tab_id       TEXT,
            selector     TEXT,                    -- css path of the target when known
            label        TEXT,                    -- human label: button text, input placeholder, page title
            value_kind   TEXT,                    -- input classification: text|email|password|file|search
            value_redacted INTEGER DEFAULT 0,     -- 1 = value was captured but stored redacted
            value        TEXT,                    -- NULL when redacted (passwords never stored raw)
            meta         TEXT                     -- json extras (coords, key, scrollY...)
        );
        CREATE INDEX IF NOT EXISTS idx_revents_session ON recording_events(session_id, seq);
        CREATE TABLE IF NOT EXISTS recording_notes (
            note_id      TEXT PRIMARY KEY,
            session_id   TEXT NOT NULL REFERENCES recording_sessions(session_id) ON DELETE CASCADE,
            ts           REAL NOT NULL,
            body         TEXT NOT NULL,
            source       TEXT DEFAULT 'idle_toast'  -- idle_toast | manual | post_stop
        );
        CREATE INDEX IF NOT EXISTS idx_rnotes_session ON recording_notes(session_id);
        """
    )
    conn.commit()
    conn.close()


# ── sessions ────────────────────────────────────────────────────────────────

def start_session(prompt: str, owner_id: str | None = None, origin: str = "client") -> dict:
    init()
    sid = "rec-" + uuid.uuid4().hex[:10]
    with _conn() as db:
        db.execute(
            "INSERT INTO recording_sessions (session_id, prompt, owner_id, origin, started_at) VALUES (?,?,?,?,?)",
            (sid, prompt, owner_id, origin, time.time()))
        db.commit()
    return {"session_id": sid, "prompt": prompt, "status": "recording"}


def stop_session(session_id: str) -> dict:
    init()
    with _conn() as db:
        db.execute(
            "UPDATE recording_sessions SET status='stopped', stopped_at=? WHERE session_id=? AND status IN ('recording','idle_prompted')",
            (time.time(), session_id))
        db.commit()
    return get_session(session_id) or {"ok": False, "error": "not found"}


def set_status(session_id: str, status: str):
    init()
    with _conn() as db:
        db.execute("UPDATE recording_sessions SET status=? WHERE session_id=?", (status, session_id))
        db.commit()


def get_session(session_id: str) -> dict | None:
    init()
    with _conn() as db:
        row = db.execute("SELECT * FROM recording_sessions WHERE session_id=?", (session_id,)).fetchone()
        s = _row(row)
        if not s:
            return None
        s["ok"] = True
        if s.get("analysis_json"):
            try:
                s["analysis"] = json.loads(s["analysis_json"])
            except Exception:
                pass
        return s


def list_sessions(owner_id: str | None = None, status: str | None = None, limit: int = 50) -> list:
    init()
    q = "SELECT * FROM recording_sessions"
    args: list = []
    where = []
    if owner_id:
        where.append("owner_id=?"); args.append(owner_id)
    if status:
        where.append("status=?"); args.append(status)
    if where:
        q += " WHERE " + " AND ".join(where)
    q += " ORDER BY started_at DESC LIMIT ?"
    args.append(limit)
    with _conn() as db:
        return [_row(r) for r in db.execute(q, args).fetchall()]


# ── events ──────────────────────────────────────────────────────────────────

SENSITIVE_KINDS = {"password"}

# ── server-side scrub (defense in depth — the client scrubs too, 2026-08-19) ──
import re as _re

_SENSITIVE_QS = _re.compile(
    r"(?i)([?&](?:token|session|sess|auth|key|api_?key|access_token|code|sig|signature|jwt|bearer)=)[^&]*")
_CC = _re.compile(r"\b(?:\d[ -]?){13,19}\b")
_SSN = _re.compile(r"\b\d{3}-\d{2}-\d{4}\b")


def _scrub_url(u: str | None) -> str | None:
    if not u:
        return u
    return _SENSITIVE_QS.sub(r"\1<redacted>", u)


def _scrub_text(s: str | None) -> str | None:
    if not s:
        return s
    return _SSN.sub("<ssn?>", _CC.sub("<cc?>", s))


def append_event(session_id: str, kind: str, url: str | None = None, tab_id: str | None = None,
                 selector: str | None = None, label: str | None = None,
                 value_kind: str | None = None, value: str | None = None,
                 meta: dict | None = None) -> dict:
    """Append one event. Password-classified values are stored redacted, never raw.
    URLs and labels are scrubbed server-side regardless of what the client did."""
    init()
    if kind not in EVENT_KINDS:
        return {"ok": False, "error": f"unknown kind '{kind}' (allowed: {EVENT_KINDS})"}
    redacted = 0
    if value_kind in SENSITIVE_KINDS:
        value, redacted = None, 1
        label = None  # belt-and-suspenders: a label near a password field is suspect
    url = _scrub_url(url)
    label = _scrub_text(label)
    value = _scrub_text(value)
    with _conn() as db:
        seq = db.execute(
            "SELECT COALESCE(MAX(seq),0)+1 FROM recording_events WHERE session_id=?",
            (session_id,)).fetchone()[0]
        eid = "ev-" + uuid.uuid4().hex[:10]
        db.execute(
            """INSERT INTO recording_events
               (event_id, session_id, seq, ts, kind, url, tab_id, selector, label,
                value_kind, value_redacted, value, meta)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (eid, session_id, seq, time.time(), kind, url, tab_id, selector, label,
             value_kind, redacted, value,
             json.dumps(meta) if meta else None))
        db.execute(
            "UPDATE recording_sessions SET event_count=event_count+1 WHERE session_id=?",
            (session_id,))
        db.commit()
    return {"ok": True, "event_id": eid, "seq": seq, "redacted": bool(redacted)}


def list_events(session_id: str, limit: int = 2000) -> list:
    init()
    with _conn() as db:
        rows = db.execute(
            "SELECT * FROM recording_events WHERE session_id=? ORDER BY seq LIMIT ?",
            (session_id, limit)).fetchall()
        out = []
        for r in rows:
            e = _row(r)
            if e.get("meta"):
                try:
                    e["meta"] = json.loads(e["meta"])
                except Exception:
                    pass
            out.append(e)
        return out


def last_event_ts(session_id: str) -> float | None:
    init()
    with _conn() as db:
        row = db.execute(
            "SELECT MAX(ts) FROM recording_events WHERE session_id=?", (session_id,)).fetchone()
        return row[0] if row else None


def idle_seconds(session_id: str) -> float | None:
    ts = last_event_ts(session_id)
    return (time.time() - ts) if ts else None


# ── notes (the idle toast) ──────────────────────────────────────────────────

def add_note(session_id: str, body: str, source: str = "idle_toast") -> dict:
    init()
    nid = "note-" + uuid.uuid4().hex[:8]
    with _conn() as db:
        db.execute(
            "INSERT INTO recording_notes (note_id, session_id, ts, body, source) VALUES (?,?,?,?,?)",
            (nid, session_id, time.time(), body, source))
        db.commit()
    return {"ok": True, "note_id": nid}


def list_notes(session_id: str) -> list:
    init()
    with _conn() as db:
        return [_row(r) for r in db.execute(
            "SELECT * FROM recording_notes WHERE session_id=? ORDER BY ts", (session_id,)).fetchall()]


# ── analysis handoff ────────────────────────────────────────────────────────

def save_analysis(session_id: str, analysis: dict):
    init()
    with _conn() as db:
        db.execute(
            "UPDATE recording_sessions SET analysis_json=?, status='analyzed' WHERE session_id=?",
            (json.dumps(analysis), session_id))
        db.commit()


def mark_promoted(session_id: str, workflow_id: str):
    init()
    with _conn() as db:
        db.execute(
            "UPDATE recording_sessions SET status='promoted', workflow_id=? WHERE session_id=?",
            (workflow_id, session_id))
        db.commit()


def session_bundle(session_id: str) -> dict:
    """Everything the LLM pass reads: session + events + notes, one dict."""
    s = get_session(session_id)
    if not s:
        return {"ok": False, "error": "not found"}
    return {
        "ok": True,
        "session": {k: v for k, v in s.items() if k not in ("analysis", "analysis_json")},
        "events": list_events(session_id),
        "notes": list_notes(session_id),
        "idle_toast_seconds": IDLE_TOAST_SECONDS,
    }
