"""argus_bridge — ARGUS's client-side Playwright dispatch bridge.

Sister to janus_bridge. Where JANUS dispatches simple fetch() calls to
the user's React tab, ARGUS dispatches full browser-control action
sequences (click/type/scroll/extract) to the user's LOCAL Chrome via
`bin/argus_runner`. Cookies stay on the client.

Per doctrine `janus-3-mode-gateway-client-render` extended by ARGUS:
  - cookies, session, fingerprint NEVER leave the user's machine
  - ARGUS composes actions · the local runner executes via Playwright
  - server-side clean-HTML extractor strips garbage post-return

Tom 2026-06-22: "raw htm minus the grabage just links and like h tas
tables and p tags you know where the goods at"
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional


ATLAS = Path("/data/Projects/ATLAS")
ACTION_DB = ATLAS / "intelligence" / "orcs" / "state" / "argus.sqlite"  # Phase C 2026-06-24
DEFAULT_EXPIRY_S = 60        # browser-control needs more time than fetch


ALLOWED_OPS = {
    "goto", "wait_for", "wait_ms", "click", "type", "press",
    "scroll", "scroll_into_view", "fill", "select_option",
    "extract", "screenshot", "evaluate_safe",
}


class ArgusBridgeError(Exception):
    pass


# ─── sqlite ────────────────────────────────────────────────────────


def _ensure_db():
    ACTION_DB.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(ACTION_DB) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS actions (
            action_id      TEXT PRIMARY KEY,
            service        TEXT NOT NULL,
            descriptor     TEXT NOT NULL,
            status         TEXT NOT NULL,      -- pending | running | completed | denied | expired
            result         TEXT,
            client_id      TEXT,
            requested_by   TEXT,
            rotation_id    INTEGER,
            created_at     INTEGER NOT NULL,
            expires_at     INTEGER NOT NULL,
            completed_at   INTEGER
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_actions_status ON actions(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_actions_service ON actions(service)")
        conn.commit()


def _action_cid(descriptor: dict) -> str:
    payload = json.dumps(descriptor, sort_keys=True).encode("utf-8")
    try:
        import blake3  # type: ignore
        return blake3.blake3(payload).hexdigest()[:16]
    except ImportError:
        return hashlib.sha256(payload).hexdigest()[:16]


def _validate_actions(actions: list) -> list:
    """Allowlist-only · refuse any op not in ALLOWED_OPS."""
    if not isinstance(actions, list) or not actions:
        raise ArgusBridgeError("actions must be a non-empty list")
    for a in actions:
        if not isinstance(a, dict) or "op" not in a:
            raise ArgusBridgeError(f"action missing op: {a}")
        if a["op"] not in ALLOWED_OPS:
            raise ArgusBridgeError(f"op not in allowlist: {a['op']}")
    return actions


# ─── create an action ─────────────────────────────────────────────


def create_action(
    *,
    service: str,
    actions: list,
    extract_filter: Optional[dict] = None,
    requested_by: str = "anonymous",
    expiry_s: int = DEFAULT_EXPIRY_S,
    rotation_id: Optional[int] = None,
) -> dict:
    if not service:
        raise ArgusBridgeError("service required")
    actions = _validate_actions(actions)

    now = int(time.time())
    descriptor_inner = {
        "service":        service,
        "actions":        actions,
        "extract_filter": extract_filter or _default_extract_filter(),
        "expires_at":     now + max(15, min(int(expiry_s), 600)),
        "rotation_id":    rotation_id,
    }
    action_id = _action_cid({**descriptor_inner, "_nonce": f"{now}:{requested_by}"})

    full_descriptor = {
        "action_id":  action_id,
        "callback":   f"/api/argus/action/{action_id}/result",
        **descriptor_inner,
    }

    _ensure_db()
    with sqlite3.connect(ACTION_DB) as conn:
        conn.execute(
            "INSERT INTO actions (action_id, service, descriptor, status, "
            "requested_by, rotation_id, created_at, expires_at) "
            "VALUES (?, ?, ?, 'pending', ?, ?, ?, ?)",
            (action_id, service, json.dumps(full_descriptor), requested_by,
             rotation_id, now, descriptor_inner["expires_at"]),
        )
        conn.commit()

    return {
        "action_id":  action_id,
        "descriptor": full_descriptor,
        "status":     "pending",
        "created_at": now,
    }


def _default_extract_filter() -> dict:
    return {
        "keep_tags":   ["a", "h1", "h2", "h3", "h4", "h5", "h6", "p",
                        "ul", "ol", "li", "table", "tr", "td", "th",
                        "blockquote", "strong", "em", "code", "pre", "img"],
        "drop_tags":   ["script", "style", "noscript", "iframe", "svg",
                        "footer", "header", "nav", "aside", "form",
                        "button", "input", "textarea", "select"],
        "keep_attrs":  ["href", "src", "alt", "title"],
        "drop_classes_matching": ["ad", "sponsor", "promo", "tracking",
                                  "cookie-banner", "newsletter", "popup",
                                  "modal-overlay", "subscribe"],
    }


# ─── pending actions (local runner polls) ──────────────────────────


def list_pending(*, limit: int = 50) -> list[dict]:
    _ensure_db()
    now = int(time.time())
    with sqlite3.connect(ACTION_DB) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute(
            "UPDATE actions SET status='expired' "
            "WHERE status='pending' AND expires_at < ?", (now,)
        )
        conn.commit()
        rows = conn.execute(
            "SELECT action_id, service, descriptor, requested_by, rotation_id, "
            "       created_at, expires_at "
            "FROM actions WHERE status='pending' AND expires_at >= ? "
            "ORDER BY created_at ASC LIMIT ?", (now, limit),
        ).fetchall()
    return [
        {
            "action_id":   r["action_id"],
            "service":     r["service"],
            "descriptor":  json.loads(r["descriptor"]),
            "requested_by": r["requested_by"],
            "rotation_id": r["rotation_id"],
            "created_at":  r["created_at"],
            "expires_at":  r["expires_at"],
        }
        for r in rows
    ]


# ─── post a result (local runner → server) ────────────────────────


def post_result(
    *,
    action_id: str,
    ok: bool,
    raw_results: list,
    client_id: Optional[str] = None,
    apply_filter: bool = True,
) -> dict:
    """Accept results from the local runner.

    `raw_results` is a list of per-action outputs (one entry per `extract`
    op in the original descriptor). If apply_filter=True, any HTML in the
    results gets cleaned per the descriptor's extract_filter before
    persisting.
    """
    _ensure_db()
    now = int(time.time())
    with sqlite3.connect(ACTION_DB) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT status, expires_at, descriptor FROM actions WHERE action_id=?",
            (action_id,)
        ).fetchone()
        if not row:
            raise ArgusBridgeError(f"unknown action_id: {action_id}")
        if row["status"] not in ("pending", "running"):
            raise ArgusBridgeError(f"action already {row['status']}")
        if row["expires_at"] < now:
            conn.execute("UPDATE actions SET status='expired' WHERE action_id=?", (action_id,))
            conn.commit()
            raise ArgusBridgeError("action expired before result arrived")

        # Apply clean-HTML filter to any extract:clean_html outputs
        if apply_filter:
            descriptor = json.loads(row["descriptor"])
            filt = descriptor.get("extract_filter") or _default_extract_filter()
            raw_results = _filter_results(raw_results, filt)

        conn.execute(
            "UPDATE actions SET status='completed', result=?, "
            "client_id=?, completed_at=? WHERE action_id=?",
            (json.dumps({"ok": ok, "results": raw_results}),
             client_id, now, action_id),
        )
        conn.commit()
    return {"action_id": action_id, "status": "completed", "completed_at": now}


def deny_action(action_id: str, client_id: Optional[str] = None) -> dict:
    _ensure_db()
    now = int(time.time())
    with sqlite3.connect(ACTION_DB) as conn:
        conn.execute(
            "UPDATE actions SET status='denied', client_id=?, completed_at=? "
            "WHERE action_id=? AND status IN ('pending','running')",
            (client_id, now, action_id),
        )
        conn.commit()
    return {"action_id": action_id, "status": "denied"}


def get_action(action_id: str) -> dict:
    _ensure_db()
    with sqlite3.connect(ACTION_DB) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM actions WHERE action_id=?", (action_id,)
        ).fetchone()
    if not row:
        raise ArgusBridgeError(f"unknown action_id: {action_id}")
    out = dict(row)
    out["descriptor"] = json.loads(out["descriptor"])
    if out.get("result"):
        out["result"] = json.loads(out["result"])
    return out


# ─── clean-HTML extractor · "where the goods at" ──────────────────


class _CleanExtractor(HTMLParser):
    """Strict allowlist DOM walker · keeps only semantic tags + safe attrs."""

    def __init__(self, keep_tags, drop_tags, keep_attrs, drop_class_patterns):
        super().__init__(convert_charrefs=True)
        self.keep_tags = set(keep_tags)
        self.drop_tags = set(drop_tags)
        self.keep_attrs = set(keep_attrs)
        self.drop_class_re = [re.compile(p, re.IGNORECASE) for p in drop_class_patterns]
        self.out: list[str] = []
        self.skip_depth = 0
        self.skip_tag = None
        # Parallel structured collectors
        self.links: list[dict] = []
        self.headers: list[dict] = []
        self.paragraphs: list[str] = []
        self._cur_text_buf: list[str] = []
        self._cur_collector = None        # "p" | "h<n>" | "a:<href>" | None

    def _attr_dict_to_str(self, attrs):
        keep = []
        for k, v in attrs:
            if k in self.keep_attrs and v is not None:
                keep.append(f'{k}="{v}"')
        return (" " + " ".join(keep)) if keep else ""

    def _has_drop_class(self, attrs):
        for k, v in attrs:
            if k in ("class", "id") and v:
                for r in self.drop_class_re:
                    if r.search(v):
                        return True
        return False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.skip_depth > 0:
            if tag == self.skip_tag:
                self.skip_depth += 1
            return
        if tag in self.drop_tags or self._has_drop_class(attrs):
            self.skip_depth = 1
            self.skip_tag = tag
            return
        if tag in self.keep_tags:
            self.out.append(f"<{tag}{self._attr_dict_to_str(attrs)}>")
            if tag == "a":
                href = next((v for k, v in attrs if k == "href"), None)
                self._cur_collector = ("a", href, [])
            elif tag in ("p", "li", "td", "th", "blockquote"):
                self._cur_collector = (tag, None, [])
            elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                self._cur_collector = (tag, None, [])

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.skip_depth > 0:
            if tag == self.skip_tag:
                self.skip_depth -= 1
                if self.skip_depth == 0:
                    self.skip_tag = None
            return
        if tag in self.keep_tags:
            self.out.append(f"</{tag}>")
            if self._cur_collector and self._cur_collector[0] == tag:
                collector_tag, href, buf = self._cur_collector
                text = " ".join("".join(buf).split())
                if collector_tag == "a" and text:
                    self.links.append({"href": href or "", "text": text})
                elif collector_tag.startswith("h") and len(collector_tag) == 2:
                    self.headers.append({"level": int(collector_tag[1]), "text": text})
                elif collector_tag == "p" and text:
                    self.paragraphs.append(text)
                self._cur_collector = None

    def handle_data(self, data):
        if self.skip_depth > 0:
            return
        self.out.append(data)
        if self._cur_collector:
            self._cur_collector[2].append(data)


def clean_html(raw: str, extract_filter: Optional[dict] = None) -> dict:
    """Run the clean-HTML pass · return both filtered HTML and structured arrays."""
    f = extract_filter or _default_extract_filter()
    ex = _CleanExtractor(
        keep_tags=f.get("keep_tags", []),
        drop_tags=f.get("drop_tags", []),
        keep_attrs=f.get("keep_attrs", []),
        drop_class_patterns=f.get("drop_classes_matching", []),
    )
    try:
        ex.feed(raw)
        ex.close()
    except Exception:
        pass
    return {
        "filtered_html": "".join(ex.out),
        "links":         ex.links,
        "headers":       ex.headers,
        "paragraphs":    ex.paragraphs,
    }


def _filter_results(raw_results, extract_filter):
    out = []
    for r in raw_results:
        if isinstance(r, dict) and r.get("kind") == "clean_html" and isinstance(r.get("html"), str):
            cleaned = clean_html(r["html"], extract_filter)
            out.append({**r, "cleaned": cleaned, "html": None})  # drop raw to save space
        else:
            out.append(r)
    return out
