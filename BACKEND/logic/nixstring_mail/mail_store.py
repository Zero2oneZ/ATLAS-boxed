"""mail_store.py — SQLite-backed mail storage for nixstring.com mail service.

This module is the canonical mail substrate. It reuses the schema from
nixstring_webmail but adds user_id linkage and MCP-facing helpers.

Tables:
  mailboxes      — user mailboxes (inbox, sent, drafts, spam, trash)
  messages       — email headers + body + flags
  attachments    — MIME parts saved to disk, referenced by CID
"""
from __future__ import annotations

import datetime
import json
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores"
# Share the canonical webmail DB so existing mailboxes stay intact during transition.
DB_PATH = DB_DIR / "nixstring_webmail.sqlite"
ATTACH_DIR = DB_DIR / "webmail_attachments"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conn(row_factory: bool = True) -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    ATTACH_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=15)
    if row_factory:
        c.row_factory = sqlite3.Row
    return c


def init_schema():
    """Idempotent schema creation."""
    c = _conn(row_factory=False)
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS mailboxes (
            mailbox_id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            name TEXT NOT NULL,
            display_name TEXT,
            kind TEXT DEFAULT 'user',
            created_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_mailboxes_email ON mailboxes(email);

        CREATE TABLE IF NOT EXISTS folders (
            folder_id INTEGER PRIMARY KEY AUTOINCREMENT,
            mailbox_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            path TEXT NOT NULL,
            parent_id INTEGER,
            unread_count INTEGER DEFAULT 0,
            total_count INTEGER DEFAULT 0,
            created_at TEXT,
            FOREIGN KEY (mailbox_id) REFERENCES mailboxes(mailbox_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_folders_mailbox ON folders(mailbox_id);
        CREATE INDEX IF NOT EXISTS idx_folders_path ON folders(path);

        CREATE TABLE IF NOT EXISTS messages (
            message_id INTEGER PRIMARY KEY AUTOINCREMENT,
            folder_id INTEGER NOT NULL,
            mailbox_id INTEGER NOT NULL,
            uid TEXT NOT NULL,
            message_id_header TEXT,
            subject TEXT,
            from_name TEXT,
            from_email TEXT,
            to_json TEXT,
            cc_json TEXT,
            bcc_json TEXT,
            date TEXT,
            body_text TEXT,
            body_html TEXT,
            size_bytes INTEGER DEFAULT 0,
            flags TEXT DEFAULT '',
            is_read INTEGER DEFAULT 0,
            is_starred INTEGER DEFAULT 0,
            is_spam INTEGER DEFAULT 0,
            is_draft INTEGER DEFAULT 0,
            reply_to_message_id INTEGER,
            thread_id TEXT,
            created_at TEXT,
            FOREIGN KEY (folder_id) REFERENCES folders(folder_id) ON DELETE CASCADE,
            FOREIGN KEY (mailbox_id) REFERENCES mailboxes(mailbox_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_messages_folder ON messages(folder_id);
        CREATE INDEX IF NOT EXISTS idx_messages_mailbox ON messages(mailbox_id);
        CREATE INDEX IF NOT EXISTS idx_messages_uid ON messages(uid);
        CREATE INDEX IF NOT EXISTS idx_messages_date ON messages(date);
        CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(thread_id);
        CREATE INDEX IF NOT EXISTS idx_messages_unread ON messages(is_read);

        CREATE TABLE IF NOT EXISTS attachments (
            attachment_id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id INTEGER NOT NULL,
            file_name TEXT,
            content_type TEXT,
            size_bytes INTEGER,
            cid TEXT,
            file_path TEXT,
            created_at TEXT,
            FOREIGN KEY (message_id) REFERENCES messages(message_id) ON DELETE CASCADE
        );
        """
    )
    c.commit()
    c.close()


def row_to_dict(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in row.keys()}


# ── seed ────────────────────────────────────────────────────────────────

def seed_demo():
    """Idempotent seed: one demo mailbox with inbox/sent/drafts/spam/trash."""
    init_schema()
    c = _conn(row_factory=False)
    now = _now()

    c.execute(
        "INSERT OR IGNORE INTO mailboxes (mailbox_id, email, name, display_name, kind, created_at) VALUES (?,?,?,?,?,?)",
        (1, "demo@nixstring.com", "demo", "Demo User", "user", now),
    )

    folders = [
        (1, 1, "Inbox", "INBOX", None, 2, 3),
        (2, 1, "Sent", "Sent", None, 0, 1),
        (3, 1, "Drafts", "Drafts", None, 0, 0),
        (4, 1, "Spam", "Spam", None, 0, 1),
        (5, 1, "Trash", "Trash", None, 0, 0),
    ]
    for fid, mid, name, path, parent, unread, total in folders:
        c.execute(
            "INSERT OR IGNORE INTO folders (folder_id, mailbox_id, name, path, parent_id, unread_count, total_count, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (fid, mid, name, path, parent, unread, total, now),
        )

    msgs = [
        (1, 1, 1, str(uuid.uuid4()), "Welcome to nixstring.com", "nixstring", "noreply@nixstring.com",
         '[{"name":"Demo User","email":"demo@nixstring.com"}]', None, None, now,
         "Welcome to your new nixstring.com mailbox. This is a demo message.", None, 512, "", 1, 0, 0, 0, None, None),
        (2, 1, 1, str(uuid.uuid4()), "Your quote is ready", "Lennox Insurance", "quotes@lennoxrisk.com",
         '[{"name":"Demo User","email":"demo@nixstring.com"}]', None, None, now,
         "Hi Demo, your auto quote is ready. Progressive $142/mo, Geico $158/mo.", None, 1024, "", 0, 0, 0, 0, None, None),
        (3, 1, 1, str(uuid.uuid4()), "Urgent: Action required", "Support", "support@nixstring.com",
         '[{"name":"Demo User","email":"demo@nixstring.com"}]', None, None, now,
         "Please verify your account within 24 hours.", None, 256, "", 0, 0, 0, 1, None, None),
    ]
    for m in msgs:
        c.execute(
            """
            INSERT OR IGNORE INTO messages
            (message_id, folder_id, mailbox_id, uid, subject, from_name, from_email,
             to_json, cc_json, bcc_json, date, body_text, body_html, size_bytes, flags,
             is_read, is_starred, is_spam, is_draft, reply_to_message_id, thread_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            m + (now,),
        )

    c.commit()
    c.close()


# ── mailboxes ────────────────────────────────────────────────────────

def get_mailbox(email: str) -> dict | None:
    init_schema()
    c = _conn()
    row = c.execute("SELECT * FROM mailboxes WHERE email=?", (email,)).fetchone()
    c.close()
    return row_to_dict(row) if row else None


def get_mailbox_by_id(mailbox_id: int) -> dict | None:
    init_schema()
    c = _conn()
    row = c.execute("SELECT * FROM mailboxes WHERE mailbox_id=?", (mailbox_id,)).fetchone()
    c.close()
    return row_to_dict(row) if row else None


def list_mailboxes_for_user(user_id: str) -> list[dict]:
    """Best-effort user linkage by email prefix/slug until explicit user_id column is added."""
    init_schema()
    c = _conn()
    # Match emails like user_id@nixstring.com or user_id@...
    rows = c.execute(
        "SELECT * FROM mailboxes WHERE email LIKE ? OR email LIKE ? ORDER BY email",
        (f"{user_id}@%", f"%{user_id}%"),
    ).fetchall()
    out = [row_to_dict(r) for r in rows]
    c.close()
    return out


def ensure_mailbox(email: str, name: str, display_name: str | None = None) -> dict:
    """Idempotent mailbox creation for signup/auto-provision."""
    existing = get_mailbox(email)
    if existing:
        return {"ok": True, "mailbox_id": existing["mailbox_id"], "created": False}
    return create_mailbox(email, name, display_name=display_name)


def create_mailbox(email: str, name: str, display_name: str | None = None) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    now = _now()
    cur = c.execute(
        "INSERT INTO mailboxes (email, name, display_name, kind, created_at) VALUES (?,?,?,?,?)",
        (email, name, display_name or name, "user", now),
    )
    mailbox_id = cur.lastrowid
    for folder_name, path in [("Inbox", "INBOX"), ("Sent", "Sent"), ("Drafts", "Drafts"), ("Spam", "Spam"), ("Trash", "Trash")]:
        c.execute(
            "INSERT INTO folders (mailbox_id, name, path, created_at) VALUES (?,?,?,?)",
            (mailbox_id, folder_name, path, now),
        )
    c.commit()
    c.close()
    return {"ok": True, "mailbox_id": mailbox_id, "created": True}


# ── folders ──────────────────────────────────────────────────────────

def list_folders(mailbox_id: int) -> list[dict]:
    init_schema()
    c = _conn()
    rows = c.execute("SELECT * FROM folders WHERE mailbox_id=? ORDER BY folder_id", (mailbox_id,)).fetchall()
    out = [row_to_dict(r) for r in rows]
    c.close()
    return out


def get_folder(mailbox_id: int, path: str) -> dict | None:
    init_schema()
    c = _conn()
    row = c.execute("SELECT * FROM folders WHERE mailbox_id=? AND path=?", (mailbox_id, path)).fetchone()
    c.close()
    return row_to_dict(row) if row else None


def update_folder_counts(folder_id: int):
    init_schema()
    c = _conn(row_factory=False)
    total = c.execute("SELECT COUNT(*) FROM messages WHERE folder_id=?", (folder_id,)).fetchone()[0]
    unread = c.execute("SELECT COUNT(*) FROM messages WHERE folder_id=? AND is_read=0", (folder_id,)).fetchone()[0]
    c.execute("UPDATE folders SET total_count=?, unread_count=? WHERE folder_id=?", (total, unread, folder_id))
    c.commit()
    c.close()


# ── messages ───────────────────────────────────────────────────────────

def list_messages(folder_id: int, limit: int = 50, offset: int = 0) -> list[dict]:
    init_schema()
    c = _conn()
    rows = c.execute(
        "SELECT * FROM messages WHERE folder_id=? ORDER BY date DESC LIMIT ? OFFSET ?",
        (folder_id, limit, offset),
    ).fetchall()
    out = []
    for r in rows:
        d = row_to_dict(r)
        for k in ("to_json", "cc_json", "bcc_json"):
            try:
                d[k.replace("_json", "")] = json.loads(d.pop(k, "[]") or "[]")
            except Exception:
                d[k.replace("_json", "")] = []
        out.append(d)
    c.close()
    return out


def get_message(message_id: int) -> dict | None:
    init_schema()
    c = _conn()
    row = c.execute("SELECT * FROM messages WHERE message_id=?", (message_id,)).fetchone()
    if not row:
        c.close()
        return None
    d = row_to_dict(row)
    for k in ("to_json", "cc_json", "bcc_json"):
        try:
            d[k.replace("_json", "")] = json.loads(d.pop(k, "[]") or "[]")
        except Exception:
            d[k.replace("_json", "")] = []
    atts = c.execute("SELECT * FROM attachments WHERE message_id=?", (message_id,)).fetchall()
    d["attachments"] = [row_to_dict(a) for a in atts]
    c.close()
    return d


def create_message(
    folder_id: int,
    mailbox_id: int,
    subject: str,
    from_name: str,
    from_email: str,
    to_list: list[dict],
    cc_list: list[dict] | None = None,
    bcc_list: list[dict] | None = None,
    body_text: str | None = None,
    body_html: str | None = None,
    size_bytes: int = 0,
    is_draft: bool = False,
    reply_to: int | None = None,
    thread_id: str | None = None,
) -> dict:
    init_schema()
    uid = str(uuid.uuid4())
    now = _now()
    c = _conn(row_factory=False)
    cur = c.execute(
        """
        INSERT INTO messages
        (folder_id, mailbox_id, uid, subject, from_name, from_email,
         to_json, cc_json, bcc_json, date, body_text, body_html, size_bytes,
         is_read, is_starred, is_spam, is_draft, reply_to_message_id, thread_id, created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            folder_id, mailbox_id, uid, subject, from_name, from_email,
            json.dumps(to_list), json.dumps(cc_list or []), json.dumps(bcc_list or []),
            now, body_text, body_html, size_bytes,
            0, 0, 0, 1 if is_draft else 0, reply_to, thread_id or uid, now,
        ),
    )
    msg_id = cur.lastrowid
    c.commit()
    c.close()
    update_folder_counts(folder_id)
    return {"ok": True, "message_id": msg_id, "uid": uid}


def move_message(message_id: int, folder_id: int) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    old = c.execute("SELECT folder_id FROM messages WHERE message_id=?", (message_id,)).fetchone()
    c.execute("UPDATE messages SET folder_id=? WHERE message_id=?", (folder_id, message_id))
    c.commit()
    c.close()
    if old:
        update_folder_counts(old[0])
    update_folder_counts(folder_id)
    return {"ok": True}


def flag_message(message_id: int, **flags) -> dict:
    """flags: is_read, is_starred, is_spam"""
    init_schema()
    allowed = {"is_read", "is_starred", "is_spam"}
    updates = {k: (1 if v else 0) for k, v in flags.items() if k in allowed}
    if not updates:
        return {"ok": False, "error": "no valid flags"}
    cols = ", ".join(f"{k}=?" for k in updates.keys())
    vals = list(updates.values()) + [message_id]
    c = _conn(row_factory=False)
    c.execute(f"UPDATE messages SET {cols} WHERE message_id=?", vals)
    folder_id = c.execute("SELECT folder_id FROM messages WHERE message_id=?", (message_id,)).fetchone()
    c.commit()
    c.close()
    if folder_id:
        update_folder_counts(folder_id[0])
    return {"ok": True}


def delete_message(message_id: int) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    folder = c.execute("SELECT folder_id FROM messages WHERE message_id=?", (message_id,)).fetchone()
    c.execute("DELETE FROM messages WHERE message_id=?", (message_id,))
    c.commit()
    c.close()
    if folder:
        update_folder_counts(folder[0])
    return {"ok": True}


# ── search ─────────────────────────────────────────────────────────────

def search_messages(mailbox_id: int, q: str, limit: int = 50) -> list[dict]:
    init_schema()
    c = _conn()
    like = f"%{q}%"
    rows = c.execute(
        """
        SELECT * FROM messages WHERE mailbox_id=?
        AND (subject LIKE ? OR from_name LIKE ? OR from_email LIKE ? OR body_text LIKE ?)
        ORDER BY date DESC LIMIT ?
        """,
        (mailbox_id, like, like, like, like, limit),
    ).fetchall()
    out = []
    for r in rows:
        d = row_to_dict(r)
        for k in ("to_json", "cc_json", "bcc_json"):
            try:
                d[k.replace("_json", "")] = json.loads(d.pop(k, "[]") or "[]")
            except Exception:
                d[k.replace("_json", "")] = []
        out.append(d)
    c.close()
    return out


# ── send / receive ─────────────────────────────────────────────────────

def send_outbound(
    mailbox_id: int,
    subject: str,
    from_email: str,
    from_name: str,
    to_list: list[dict],
    cc_list: list[dict] | None = None,
    bcc_list: list[dict] | None = None,
    body_text: str | None = None,
    body_html: str | None = None,
) -> dict:
    """Save to Sent folder and (if Postmark configured) relay outbound."""
    sent_folder = get_folder(mailbox_id, "Sent")
    if not sent_folder:
        return {"ok": False, "error": "Sent folder not found"}

    msg = create_message(
        folder_id=sent_folder["folder_id"],
        mailbox_id=mailbox_id,
        subject=subject,
        from_name=from_name,
        from_email=from_email,
        to_list=to_list,
        cc_list=cc_list,
        bcc_list=bcc_list,
        body_text=body_text,
        body_html=body_html,
    )

    postmark_token = os.environ.get("POSTMARK_SERVER_TOKEN")
    if not postmark_token:
        try:
            env_file = ATLAS / ".env"
            if env_file.exists():
                with open(env_file) as f:
                    for line in f:
                        if line.strip().startswith("POSTMARK_SERVER_TOKEN="):
                            postmark_token = line.split("=", 1)[1].strip().strip('"').strip("'")
                            break
        except Exception:
            pass

    if postmark_token and to_list:
        try:
            payload = {
                "From": from_email,
                "To": ", ".join(t["email"] for t in to_list),
                "Subject": subject,
                "TextBody": body_text or "",
                "HtmlBody": body_html or "",
            }
            req = urllib.request.Request(
                "https://api.postmarkapp.com/email",
                data=json.dumps(payload).encode(),
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "X-Postmark-Server-Token": postmark_token,
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                postmark_resp = json.loads(resp.read().decode())
            return {"ok": True, "sent_via": "postmark", "postmark": postmark_resp, "local_message_id": msg.get("message_id")}
        except Exception as e:
            return {"ok": True, "sent_via": "local_only", "warning": f"Postmark failed: {e}", "local_message_id": msg.get("message_id")}

    return {"ok": True, "sent_via": "local_only", "note": "Postmark not configured. Email saved to Sent folder only.", "local_message_id": msg.get("message_id")}


def receive_inbound(
    mailbox_id: int,
    subject: str,
    from_name: str,
    from_email: str,
    to_list: list[dict],
    cc_list: list[dict] | None = None,
    bcc_list: list[dict] | None = None,
    body_text: str | None = None,
    body_html: str | None = None,
) -> dict:
    """Simulate / SMTP-bridge inbound email into INBOX."""
    folder = get_folder(mailbox_id, "INBOX")
    if not folder:
        return {"ok": False, "error": "INBOX not found"}
    msg = create_message(
        folder_id=folder["folder_id"],
        mailbox_id=mailbox_id,
        subject=subject,
        from_name=from_name,
        from_email=from_email,
        to_list=to_list,
        cc_list=cc_list,
        bcc_list=bcc_list,
        body_text=body_text,
        body_html=body_html,
    )
    return {"ok": True, "received": msg}


# ── MCP helpers ──────────────────────────────────────────────────────────

def mcp_list(user_id: str, mailbox_id: int | None = None, folder_path: str | None = None, limit: int = 20) -> dict:
    """MCP-facing list: return folders + recent messages."""
    if mailbox_id:
        mb = get_mailbox_by_id(mailbox_id)
    else:
        mbs = list_mailboxes_for_user(user_id)
        if not mbs:
            return {"ok": True, "mailboxes": [], "folders": [], "messages": []}
        mb = mbs[0]
        mailbox_id = mb["mailbox_id"]

    folders = list_folders(mailbox_id)
    target_folder = None
    if folder_path:
        target_folder = get_folder(mailbox_id, folder_path)
    if not target_folder:
        target_folder = get_folder(mailbox_id, "INBOX")

    messages = []
    if target_folder:
        messages = list_messages(target_folder["folder_id"], limit=limit)
    return {"ok": True, "mailbox": mb, "folders": folders, "messages": messages}


def mcp_read(user_id: str, message_id: int) -> dict:
    msg = get_message(message_id)
    if not msg:
        return {"ok": False, "error": "message not found"}
    return {"ok": True, "message": msg}


def mcp_send(
    user_id: str,
    to: list[str],
    subject: str,
    body_text: str,
    body_html: str | None = None,
    from_email: str | None = None,
) -> dict:
    """MCP-facing send. Resolves mailbox from user_id."""
    mbs = list_mailboxes_for_user(user_id)
    if not mbs:
        # Auto-provision
        email = from_email or f"{user_id}@nixstring.com"
        ensure_mailbox(email, user_id, display_name=user_id)
        mbs = list_mailboxes_for_user(user_id)
    mb = mbs[0]
    mailbox_id = mb["mailbox_id"]
    from_addr = from_email or mb["email"]
    to_list = [{"name": e, "email": e} for e in to]
    return send_outbound(
        mailbox_id=mailbox_id,
        subject=subject,
        from_email=from_addr,
        from_name=mb.get("display_name") or mb.get("name") or user_id,
        to_list=to_list,
        body_text=body_text,
        body_html=body_html,
    )
