#!/usr/bin/env python3
# yabs_bridge_db.py — Python sqlite3 helper for yabs_bridge_daemon.js
# Node daemon spawns this script for all DB operations (sqlite3 is built into Python).
#
# Usage:
#   python3 yabs_bridge_db.py init <db_path>
#   python3 yabs_bridge_db.py insert_session <db_path> <target_url> <title>
#   python3 yabs_bridge_db.py insert_click <db_path> <session_id> <json>
#   python3 yabs_bridge_db.py insert_message <db_path> <session_id> <role> <text> <source>
#   python3 yabs_bridge_db.py insert_mutation <db_path> <session_id> <json>
#   python3 yabs_bridge_db.py query <db_path> <sql> [params_json]
#   python3 yabs_bridge_db.py close_session <db_path> <session_id>

import sys, json, sqlite3, time

def init_db(db_path):
    with sqlite3.connect(db_path) as c:
        c.executescript("""
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at INTEGER NOT NULL,
  target_url TEXT NOT NULL,
  title TEXT,
  ended_at INTEGER
);
CREATE TABLE IF NOT EXISTS clicks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  session_id INTEGER,
  tag TEXT,
  element_id TEXT,
  class TEXT,
  text TEXT,
  x INTEGER,
  y INTEGER
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  session_id INTEGER,
  role TEXT CHECK(role IN ('user','assistant','system','unknown')),
  text TEXT,
  source TEXT DEFAULT 'bridge'
);
CREATE TABLE IF NOT EXISTS mutations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  session_id INTEGER,
  type TEXT,
  added INTEGER,
  removed INTEGER,
  target TEXT
);
CREATE INDEX IF NOT EXISTS idx_clicks_session ON clicks(session_id);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
CREATE INDEX IF NOT EXISTS idx_messages_ts ON messages(ts);
CREATE INDEX IF NOT EXISTS idx_mutations_session ON mutations(session_id);
        """)
    return {"ok": True}

def insert_session(db_path, target_url, title):
    with sqlite3.connect(db_path) as c:
        cur = c.execute(
            "INSERT INTO sessions (started_at, target_url, title) VALUES (?, ?, ?)",
            (int(time.time() * 1000), target_url, title)
        )
        return {"ok": True, "session_id": cur.lastrowid}

def insert_click(db_path, session_id, data_json):
    d = json.loads(data_json)
    with sqlite3.connect(db_path) as c:
        c.execute(
            "INSERT INTO clicks (ts, session_id, tag, element_id, class, text, x, y) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (d.get("ts", int(time.time() * 1000)), session_id, d.get("tag"), d.get("id"), d.get("class"), d.get("text"), d.get("x"), d.get("y"))
        )
    return {"ok": True}

def insert_message(db_path, session_id, role, text, source):
    with sqlite3.connect(db_path) as c:
        c.execute(
            "INSERT INTO messages (ts, session_id, role, text, source) VALUES (?, ?, ?, ?, ?)",
            (int(time.time() * 1000), session_id, role, text, source)
        )
    return {"ok": True}

def insert_mutation(db_path, session_id, data_json):
    d = json.loads(data_json)
    with sqlite3.connect(db_path) as c:
        c.execute(
            "INSERT INTO mutations (ts, session_id, type, added, removed, target) VALUES (?, ?, ?, ?, ?, ?)",
            (d.get("ts", int(time.time() * 1000)), session_id, d.get("type"), d.get("added"), d.get("removed"), d.get("target"))
        )
    return {"ok": True}

def query(db_path, sql, params_json="null"):
    params = json.loads(params_json) if params_json != "null" else []
    with sqlite3.connect(db_path) as c:
        c.row_factory = sqlite3.Row
        rows = c.execute(sql, params).fetchall()
        return {"ok": True, "rows": [dict(r) for r in rows]}

def close_session(db_path, session_id):
    with sqlite3.connect(db_path) as c:
        c.execute("UPDATE sessions SET ended_at = ? WHERE id = ?", (int(time.time() * 1000), session_id))
    return {"ok": True}

if __name__ == "__main__":
    cmd = sys.argv[1]
    db_path = sys.argv[2] if len(sys.argv) > 2 else "/data/Projects/ATLAS/stores/yabs_bridge.sqlite"
    result = {}
    if cmd == "init":
        result = init_db(db_path)
    elif cmd == "insert_session":
        result = insert_session(db_path, sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "")
    elif cmd == "insert_click":
        result = insert_click(db_path, int(sys.argv[3]), sys.argv[4])
    elif cmd == "insert_message":
        result = insert_message(db_path, int(sys.argv[3]), sys.argv[4], sys.argv[5], sys.argv[6] if len(sys.argv) > 6 else "bridge")
    elif cmd == "insert_mutation":
        result = insert_mutation(db_path, int(sys.argv[3]), sys.argv[4])
    elif cmd == "query":
        result = query(db_path, sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "null")
    elif cmd == "close_session":
        result = close_session(db_path, int(sys.argv[3]))
    else:
        result = {"ok": False, "error": "unknown command: " + cmd}
    print(json.dumps(result))
