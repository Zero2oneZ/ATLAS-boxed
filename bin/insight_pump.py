"""ATLAS — Insight pump (Task 19c, wave-A agent 4).

Visitor behavior → insight cards in operator chat.

The Insight Pump is step 9 in the transformer-sites full loop
(docs/architecture/transformer-sites.md §"the full loop"):

    9. INSIGHT PUMP
       - visitor behavior → cards in operator's chat

Operators see actionable nudges ("3 visitors abandoned at VIN — label may
be unclear") inside their `agency-ops` chat — no dashboard, no email — per
the chat-as-substrate doctrine (docs/architecture/chat-as-substrate.md).

Storage
-------
Events are written through `vector_db.vector_index_text` into the
chat-tier keyspace `(tenant, scope=chat, scope_id=case-<case_id>-events)`.
This piggybacks on the existing tiered-RAG plumbing so we don't introduce
a new substrate. Each visitor event becomes one indexed record whose chunk
text is the JSON-encoded event payload — that gives us both keyword recall
(via vec match) AND a plain SELECT over `chunk_meta.text` for aggregation.

Aggregation runs pure-Python detectors (no ML) over the recent window:
  - abandonment_at_field   : 3+ visitors typed in same field, never submitted
  - high_bounce_rate       : >40% of visitors bounced in <5s within a window
  - geo_concentration      : 80%+ of visitors from one region
  - off_hours_traffic      : 20%+ of visitors after 8pm (visitor local)
  - referrer_concentration : 50%+ of visitors from one referrer

Each detector emits a card with a stable `card_id` (deterministic hash of
the salient feature) so re-runs update-in-place rather than spamming.

Constraints honored
-------------------
- stdlib only
- no edits to server.py / app.jsx / style.css / vector_db.py
- chat_save and case_read imported lazily (inside function bodies) to dodge
  the import-cycle with server.py

Stub discipline
---------------
Two soft fallbacks; see `STUBS CREATED` in the agent's final report and
forge/stubs.jsonl ledger:

- If vector_db's scope-keyspace functions decline (sqlite-vec missing,
  embedding model down), events fall through to an in-memory deque keyed
  by (tenant, case_id). aggregate() reads BOTH sources transparently.

- If chat_save_kind isn't on server.py yet (Task 17a anchor), emit falls
  back to the legacy chat_save(text=…) signature; card identity is then
  encoded inline as a JSON line.
"""
import collections
import datetime
import hashlib
import json
import re
import threading
import time
from typing import Optional

ATLAS = "/data/Projects/ATLAS"

# ─── window parsing ───────────────────────────────────────────────────────

_WINDOW_RE = re.compile(r"^\s*(\d+)\s*([smhdw])\s*$", re.IGNORECASE)
_WINDOW_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def _parse_window(window: str) -> int:
    """'24h' → 86400 seconds. Accepts s/m/h/d/w. Defaults to 24h on bad input."""
    if not window:
        return 24 * 3600
    m = _WINDOW_RE.match(str(window))
    if not m:
        return 24 * 3600
    n = int(m.group(1))
    unit = m.group(2).lower()
    return n * _WINDOW_UNITS.get(unit, 3600)


# ─── event kinds ──────────────────────────────────────────────────────────

VALID_KINDS = {
    "page_view",
    "intake_field_typed",
    "intake_field_abandoned",
    "intake_submitted",
    "scrolled_bottom",
    "bounced",
    "returned",
}


# ─── in-memory fallback queue ─────────────────────────────────────────────
#
# Bounded per (tenant, case_id) so a runaway misbehaving site can't OOM us.
# Used ONLY when vector_db rejects the write; aggregate() reads both. Per
# stub discipline this is severity=low — works until the scope-keyspace
# index is fully wired.

_FALLBACK_MAX = 5000
_fallback_lock = threading.RLock()
_fallback: "dict[tuple, collections.deque]" = collections.defaultdict(
    lambda: collections.deque(maxlen=_FALLBACK_MAX)
)


def _fallback_push(tenant: str, case_id: str, event: dict) -> None:
    with _fallback_lock:
        _fallback[(tenant, case_id)].append(event)


def _fallback_drain(tenant: str, case_id: str, since_ts: int) -> "list[dict]":
    with _fallback_lock:
        q = _fallback.get((tenant, case_id))
        if not q:
            return []
        # snapshot copy; do not mutate so re-aggregation stays consistent
        return [e for e in list(q) if int(e.get("ts") or 0) >= since_ts]


# ─── scope keying ─────────────────────────────────────────────────────────

def _scope_id(case_id: str) -> str:
    """Per spec: scope_id=f'case-{case_id}-events'."""
    return f"case-{case_id}-events"


def _event_source_key(case_id: str, visitor_id: str, ts: int, kind: str) -> str:
    """Stable per-event source key for vector_index_text idempotency.
    `case-<case_id>-<visitor_id>-<ts>-<kind>` — unique per (visitor, moment,
    kind) so identical re-observations dedupe in the index."""
    safe_v = "".join(c for c in (visitor_id or "anon") if c.isalnum() or c in "-_")[:32] or "anon"
    return f"case-{case_id}-{safe_v}-{int(ts)}-{kind}"


# ─── insight card id ──────────────────────────────────────────────────────

def _card_id(case_id: str, detector: str, salient: str) -> str:
    """Deterministic card_id so re-emits UPDATE rather than stack.
    Hash of (detector, salient feature) — same field/region/referrer always
    yields same id."""
    h = hashlib.sha256(f"{detector}|{salient}".encode("utf-8")).hexdigest()[:10]
    return f"insight-{case_id}-{detector}-{h}"


# ─── core class ───────────────────────────────────────────────────────────

class InsightPump:
    """Observe → aggregate → emit. One instance per process via get_pump()."""

    def __init__(self) -> None:
        self._observe_lock = threading.RLock()

    # ── observe ──────────────────────────────────────────────────────────

    def observe(self, event: dict) -> None:
        """Record one visitor event.

        event = {tenant, case_id, visitor_id, kind, payload, ts}
        kind ∈ VALID_KINDS

        Routed into vector_db scope=chat, scope_id=case-<case_id>-events.
        Silently degrades to in-memory fallback if vector_db is unavailable.
        Never raises on bad input — visitor telemetry must not break.
        """
        if not isinstance(event, dict):
            return
        tenant = (event.get("tenant") or "main").strip() or "main"
        case_id = (event.get("case_id") or "").strip()
        kind = (event.get("kind") or "").strip()
        if not case_id or not kind:
            return
        if kind not in VALID_KINDS:
            # tolerate forward-compat — log but keep going
            pass
        visitor_id = (event.get("visitor_id") or "anon").strip() or "anon"
        payload = event.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {"raw": str(payload)}
        ts = event.get("ts")
        try:
            ts = int(ts) if ts is not None else int(time.time())
        except Exception:
            ts = int(time.time())

        # canonical row — both fallback + indexed text share this shape
        row = {
            "tenant": tenant,
            "case_id": case_id,
            "visitor_id": visitor_id,
            "kind": kind,
            "payload": payload,
            "ts": ts,
        }

        # try vector_db first; fall back to memory queue on any failure
        ok = self._index_via_vector(tenant, case_id, visitor_id, kind, ts, row)
        if not ok:
            _fallback_push(tenant, case_id, row)

    def _index_via_vector(
        self,
        tenant: str,
        case_id: str,
        visitor_id: str,
        kind: str,
        ts: int,
        row: dict,
    ) -> bool:
        """Write event to vector_db chat-tier index. Returns False if the
        write didn't land (caller falls back to memory queue).

        STUB: severity=low — events also kept in fallback queue if vector_db
        is unavailable; aggregate() merges both sources.
        """
        try:
            from vector_db import vector_index_text, SCOPE_CHAT  # deferred
        except Exception:
            return False
        try:
            res = vector_index_text(
                tenant,
                SCOPE_CHAT,
                _scope_id(case_id),
                _event_source_key(case_id, visitor_id, ts, kind),
                json.dumps(row, sort_keys=True),
                source_path=f"insight:{case_id}",
            )
        except Exception:
            return False
        return bool(res and res.get("ok"))

    # ── aggregate ────────────────────────────────────────────────────────

    def aggregate(
        self,
        tenant: str,
        case_id: str,
        window: str = "24h",
    ) -> "list[dict]":
        """Run detectors against the last `window` of events for `case_id`.
        Returns a list of insight-card payload dicts (NOT yet wrapped in
        chat-card envelope — emit_to_operator_chat handles that).

        Empty input → empty output (no spam).
        """
        if not case_id:
            return []
        window_s = _parse_window(window)
        cutoff = int(time.time()) - window_s

        events = self._load_events(tenant, case_id, cutoff)
        if not events:
            return []

        cards: "list[dict]" = []
        for fn in (
            _detector_abandonment_at_field,
            _detector_high_bounce_rate,
            _detector_geo_concentration,
            _detector_off_hours_traffic,
            _detector_referrer_concentration,
        ):
            try:
                more = fn(events) or []
            except Exception:
                more = []
            for c in more:
                # stamp common fields
                c.setdefault("window", window)
                c.setdefault("case_id", case_id)
            cards.extend(more)
        return cards

    def _load_events(
        self,
        tenant: str,
        case_id: str,
        since_ts: int,
    ) -> "list[dict]":
        """Pull events from BOTH the vector_db chat-tier index AND the
        in-memory fallback queue, dedupe by (visitor_id, ts, kind), return
        sorted ascending by ts."""
        seen: "dict[tuple, dict]" = {}

        # 1) vector_db side — read chunk_meta.text directly (no embedding
        # search needed since we just want all rows). vector_query_scope is
        # the public API but it requires a query string; for "all recent",
        # we sidestep into the open connection via vector_open_scope.
        try:
            from vector_db import vector_open_scope, SCOPE_CHAT  # deferred
            con = vector_open_scope(tenant, SCOPE_CHAT, _scope_id(case_id))
        except Exception:
            con = None
        if con is not None:
            try:
                rows = con.execute(
                    "SELECT text, ts FROM chunk_meta WHERE ts >= ?",
                    (since_ts,),
                ).fetchall()
            except Exception:
                rows = []
            for text, _ts in rows:
                try:
                    ev = json.loads(text)
                except Exception:
                    continue
                if not isinstance(ev, dict):
                    continue
                k = (
                    str(ev.get("visitor_id") or ""),
                    int(ev.get("ts") or 0),
                    str(ev.get("kind") or ""),
                )
                seen[k] = ev

        # 2) fallback queue
        for ev in _fallback_drain(tenant, case_id, since_ts):
            k = (
                str(ev.get("visitor_id") or ""),
                int(ev.get("ts") or 0),
                str(ev.get("kind") or ""),
            )
            seen.setdefault(k, ev)

        return sorted(seen.values(), key=lambda e: int(e.get("ts") or 0))

    # ── emit ─────────────────────────────────────────────────────────────

    def emit_to_operator_chat(self, tenant: str, case_id: str) -> int:
        """Aggregate + push cards into the operator's `agency-ops` chat.
        Returns count of cards emitted. Zero if nothing actionable (no spam).

        STUB: severity=medium — Task 17a card-identity fields (card_id, rev,
        visible_to, pinned, collapsed_by_default) aren't yet first-class in
        chat_save_kind. We pass them through inside the payload AND set top-
        level keys; renderer/Task 17a will hoist them. Today they live in
        payload only — operator still sees the insight, just not yet dedup'd
        by card_id.
        """
        cards = self.aggregate(tenant, case_id)
        if not cards:
            return 0

        chat_name = self._operator_chat_name(tenant, case_id)
        emitted = 0

        # Prefer chat_save_kind (structured); fall back to chat_save legacy.
        save_kind = None
        save_legacy = None
        try:
            from server import chat_save_kind as save_kind  # deferred
        except Exception:
            save_kind = None
        if save_kind is None:
            try:
                from server import chat_save as save_legacy  # deferred
            except Exception:
                save_legacy = None

        for c in cards:
            detector = c.get("detector") or "insight"
            salient = c.get("field") or c.get("region") or c.get("referrer") or c.get("window") or "*"
            cid = _card_id(case_id, detector, str(salient))

            payload = {
                "case_id": case_id,
                "detector": detector,
                **{k: v for k, v in c.items() if k not in ("detector", "case_id")},
            }
            card_envelope = {
                "kind": "insight",
                "card_id": cid,
                "rev": 1,
                "tenant": tenant,
                "visible_to": ["operator"],
                "pinned": False,
                "collapsed_by_default": False,
                "payload": payload,
            }

            ok = False
            if save_kind is not None:
                try:
                    # Pass identity + visibility BOTH at top level (for when
                    # 17a lands) and inside payload (so today's renderer can
                    # surface it). Belt + suspenders during transition.
                    save_kind(
                        chat_name,
                        "system",
                        "insight",
                        {
                            **payload,
                            "card_id": cid,
                            "rev": 1,
                            "visible_to": ["operator"],
                            "pinned": False,
                            "collapsed_by_default": False,
                        },
                        lineage_of=None,
                        text=_card_human_text(card_envelope),
                    )
                    ok = True
                except Exception:
                    ok = False
            if not ok and save_legacy is not None:
                try:
                    # Legacy text path — embed JSON so a downstream sweep can
                    # still reconstruct identity. Greppable prefix.
                    save_legacy(
                        chat_name,
                        "system",
                        "INSIGHT " + json.dumps(card_envelope, sort_keys=True),
                    )
                    ok = True
                except Exception:
                    ok = False

            if ok:
                emitted += 1

        return emitted

    def _operator_chat_name(self, tenant: str, case_id: str) -> str:
        """Resolve the operator chat for this tenant's case. Default per
        chat-as-substrate.md is `agency-ops`. Per-tenant override can come
        through case spec metadata; if case_read isn't wired yet we use the
        default."""
        # Default per chat-as-substrate.md
        default_name = "agency-ops"
        try:
            from case_grammar import case_read  # deferred
        except Exception:
            return default_name
        try:
            spec = case_read(tenant, case_id)
        except Exception:
            return default_name
        if not isinstance(spec, dict):
            return default_name
        # spec may carry an `operator_chat` override
        return (
            spec.get("operator_chat")
            or (spec.get("routing") or {}).get("operator_chat")
            or default_name
        )


# ─── human-friendly one-liner for insight cards ───────────────────────────

def _card_human_text(card: dict) -> str:
    """One-line summary for chat clients that haven't shipped the insight
    component yet. The structured payload is the source of truth — this is
    just so the operator sees *something* in the feed."""
    p = card.get("payload") or {}
    det = p.get("detector") or "insight"
    sug = p.get("suggestion") or ""
    if det == "abandonment_at_field":
        return f"insight: {p.get('count')} visitors abandoned at field '{p.get('field')}' — {sug}"
    if det == "high_bounce_rate":
        return f"insight: bounce rate {p.get('rate_pct')}% (>{p.get('threshold_pct')}%) — {sug}"
    if det == "geo_concentration":
        return f"insight: {p.get('share_pct')}% of visitors from {p.get('region')} — {sug}"
    if det == "off_hours_traffic":
        return f"insight: {p.get('share_pct')}% of traffic after {p.get('after_hour')}h local — {sug}"
    if det == "referrer_concentration":
        return f"insight: {p.get('share_pct')}% of visitors from {p.get('referrer')} — {sug}"
    return f"insight: {det} — {sug}"


# ─── detectors ────────────────────────────────────────────────────────────
#
# Pure functions over an event list. Each returns a list of partial card
# payload dicts (caller adds case_id + window). Threshold-based, no ML.

_ABANDON_MIN = 3
_BOUNCE_RATE_THRESHOLD = 0.40       # >40%
_BOUNCE_FAST_MAX_S = 5              # bounced in <5s
_BOUNCE_WINDOW_S = 3600             # 1h rolling window
_BOUNCE_MIN_VISITORS = 5            # don't flag if too small a sample
_GEO_SHARE_THRESHOLD = 0.80
_GEO_MIN_VISITORS = 5
_OFF_HOURS_THRESHOLD = 0.20
_OFF_HOURS_AFTER = 20               # 8pm
_OFF_HOURS_MIN_VISITORS = 5
_REFERRER_SHARE_THRESHOLD = 0.50
_REFERRER_MIN_VISITORS = 5


def _by_visitor(events: "list[dict]") -> "dict[str, list[dict]]":
    """Group events by visitor_id, preserving per-visitor chronological order."""
    out: "dict[str, list[dict]]" = collections.defaultdict(list)
    for e in events:
        v = str(e.get("visitor_id") or "anon")
        out[v].append(e)
    for v in out:
        out[v].sort(key=lambda e: int(e.get("ts") or 0))
    return out


def _detector_abandonment_at_field(events: "list[dict]") -> "list[dict]":
    """3+ visitors typed something in the SAME field but never submitted.

    'Typed' = an `intake_field_typed` event with payload.field set, OR an
    explicit `intake_field_abandoned` event. 'Submitted' = an
    `intake_submitted` event for the visitor.
    """
    by_visitor = _by_visitor(events)
    # field → set(visitor_id)
    abandoned: "dict[str, set]" = collections.defaultdict(set)
    for v, evs in by_visitor.items():
        submitted = any(e.get("kind") == "intake_submitted" for e in evs)
        if submitted:
            continue
        # find the LAST field the visitor touched — that's the abandonment point
        last_field = None
        for e in evs:
            k = e.get("kind")
            f = (e.get("payload") or {}).get("field")
            if k in ("intake_field_typed", "intake_field_abandoned") and f:
                last_field = f
        if last_field:
            abandoned[last_field].add(v)

    cards: "list[dict]" = []
    for field, vset in abandoned.items():
        if len(vset) >= _ABANDON_MIN:
            cards.append({
                "detector": "abandonment_at_field",
                "field": field,
                "count": len(vset),
                "suggestion": f"{len(vset)} visitors abandoned at '{field}' — field label or validation may be unclear",
                "suggested_patch": {
                    "intake": [{"field": field, "label": None, "help_text": None}]
                },
            })
    # stable order for deterministic card_ids
    cards.sort(key=lambda c: c["field"])
    return cards


def _detector_high_bounce_rate(events: "list[dict]") -> "list[dict]":
    """>40% of visitors bounced in <5s within any 1h window.

    A visitor 'bounced fast' if their event timeline shows a `page_view`
    and a `bounced` event within `_BOUNCE_FAST_MAX_S` seconds, with nothing
    in between except passive scroll/page_view.
    """
    by_visitor = _by_visitor(events)
    if not by_visitor:
        return []

    # bucket the first event of each visitor into a 1h window
    buckets: "dict[int, dict]" = collections.defaultdict(
        lambda: {"total": 0, "fast_bounce": 0}
    )
    for v, evs in by_visitor.items():
        if not evs:
            continue
        first_ts = int(evs[0].get("ts") or 0)
        bucket = first_ts - (first_ts % _BOUNCE_WINDOW_S)
        buckets[bucket]["total"] += 1
        # detect fast bounce
        view_ts = None
        for e in evs:
            if view_ts is None and e.get("kind") == "page_view":
                view_ts = int(e.get("ts") or 0)
            if e.get("kind") == "bounced":
                bts = int(e.get("ts") or 0)
                if view_ts is not None and (bts - view_ts) < _BOUNCE_FAST_MAX_S:
                    buckets[bucket]["fast_bounce"] += 1
                break

    cards: "list[dict]" = []
    for bucket, c in sorted(buckets.items()):
        total = c["total"]
        fast = c["fast_bounce"]
        if total < _BOUNCE_MIN_VISITORS:
            continue
        rate = fast / total if total else 0.0
        if rate > _BOUNCE_RATE_THRESHOLD:
            cards.append({
                "detector": "high_bounce_rate",
                "window_start_ts": bucket,
                "window_end_ts": bucket + _BOUNCE_WINDOW_S,
                "rate_pct": round(rate * 100, 1),
                "threshold_pct": int(_BOUNCE_RATE_THRESHOLD * 100),
                "total_visitors": total,
                "fast_bounces": fast,
                "suggestion": (
                    "Hero / above-the-fold may not match referrer intent — "
                    "test a shorter headline or skip animation"
                ),
                "suggested_patch": {
                    "composition": {"hero": {"strategy": "fast_skim"}}
                },
            })
    return cards


def _detector_geo_concentration(events: "list[dict]") -> "list[dict]":
    """80%+ of visitors from one region → suggest geo targeting."""
    by_visitor = _by_visitor(events)
    if len(by_visitor) < _GEO_MIN_VISITORS:
        return []
    region_count: "dict[str, int]" = collections.Counter()
    for v, evs in by_visitor.items():
        region = None
        for e in evs:
            r = (e.get("payload") or {}).get("region") or (e.get("payload") or {}).get("geo")
            if r:
                region = str(r)
                break
        if region:
            region_count[region] += 1
    total = sum(region_count.values())
    if total < _GEO_MIN_VISITORS:
        return []
    top_region, top_n = region_count.most_common(1)[0]
    share = top_n / total
    if share >= _GEO_SHARE_THRESHOLD:
        return [{
            "detector": "geo_concentration",
            "region": top_region,
            "share_pct": round(share * 100, 1),
            "threshold_pct": int(_GEO_SHARE_THRESHOLD * 100),
            "total_visitors": total,
            "suggestion": (
                f"{round(share*100)}% of visitors are from {top_region} — "
                "lean into geo-specific copy / consider geo-targeted ad spend"
            ),
            "suggested_patch": {
                "composition": {"hero": {"geo_hint": top_region}}
            },
        }]
    return []


def _detector_off_hours_traffic(events: "list[dict]") -> "list[dict]":
    """20%+ of visitors arrive after 8pm visitor-local → suggest off-hours CTA.

    'Visitor-local' is taken from `payload.tz_offset_min` if present (browser
    JS reports `new Date().getTimezoneOffset()` — negative for east of UTC).
    Falls back to UTC if absent."""
    by_visitor = _by_visitor(events)
    if len(by_visitor) < _OFF_HOURS_MIN_VISITORS:
        return []
    total = 0
    off_hours = 0
    for v, evs in by_visitor.items():
        first = evs[0]
        ts = int(first.get("ts") or 0)
        # JS getTimezoneOffset() is minutes WEST of UTC (e.g. EST = +300).
        # Local time = UTC - offset_min.
        offset_min = (first.get("payload") or {}).get("tz_offset_min")
        try:
            offset_min = int(offset_min) if offset_min is not None else 0
        except Exception:
            offset_min = 0
        local_ts = ts - (offset_min * 60)
        local_dt = datetime.datetime.utcfromtimestamp(local_ts)
        hour = local_dt.hour
        total += 1
        if hour >= _OFF_HOURS_AFTER or hour < 6:
            # after 8pm OR before 6am — both qualify as "off-hours"
            off_hours += 1
    if total < _OFF_HOURS_MIN_VISITORS:
        return []
    share = off_hours / total
    if share >= _OFF_HOURS_THRESHOLD:
        return [{
            "detector": "off_hours_traffic",
            "after_hour": _OFF_HOURS_AFTER,
            "share_pct": round(share * 100, 1),
            "threshold_pct": int(_OFF_HOURS_THRESHOLD * 100),
            "total_visitors": total,
            "off_hours_visitors": off_hours,
            "suggestion": (
                f"{round(share*100)}% of visitors arrive off-hours — add "
                "an 'after-hours: we'll call you tomorrow morning' CTA"
            ),
            "suggested_patch": {
                "composition": {"cta": {"variant": "after_hours_callback"}}
            },
        }]
    return []


def _detector_referrer_concentration(events: "list[dict]") -> "list[dict]":
    """50%+ of visitors from one referrer → suggest partnership / dedicated landing."""
    by_visitor = _by_visitor(events)
    if len(by_visitor) < _REFERRER_MIN_VISITORS:
        return []
    ref_count: "dict[str, int]" = collections.Counter()
    for v, evs in by_visitor.items():
        ref = None
        for e in evs:
            r = (e.get("payload") or {}).get("referrer")
            if r:
                ref = str(r)
                break
        if ref:
            ref_count[ref] += 1
    total = sum(ref_count.values())
    if total < _REFERRER_MIN_VISITORS:
        return []
    top_ref, top_n = ref_count.most_common(1)[0]
    share = top_n / total
    if share >= _REFERRER_SHARE_THRESHOLD:
        return [{
            "detector": "referrer_concentration",
            "referrer": top_ref,
            "share_pct": round(share * 100, 1),
            "threshold_pct": int(_REFERRER_SHARE_THRESHOLD * 100),
            "total_visitors": total,
            "suggestion": (
                f"{round(share*100)}% of visitors come from {top_ref} — "
                "consider a co-branded landing page or partnership outreach"
            ),
            "suggested_patch": {
                "composition": {"hero": {"referrer_hint": top_ref}}
            },
        }]
    return []


# ─── singleton ────────────────────────────────────────────────────────────

_pump_singleton: "Optional[InsightPump]" = None
_singleton_lock = threading.Lock()


def get_pump() -> InsightPump:
    """Process-wide InsightPump. Created lazily; subsequent calls return
    the same instance. Tests can monkey-patch `_pump_singleton` to None to
    force a rebuild."""
    global _pump_singleton
    if _pump_singleton is None:
        with _singleton_lock:
            if _pump_singleton is None:
                _pump_singleton = InsightPump()
    return _pump_singleton
