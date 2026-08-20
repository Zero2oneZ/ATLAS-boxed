"""guild_hub/guild_store.py · Tenant federation + click events + SEO ingestion

Tables:
- guilds              — tenant guilds (Lyv, Lennox, 3xonnel, HomeRender3D, satellites)
- guild_links         — cross-tenant referral / partner / affiliate links
- guild_members       — members of guilds with roles
- guild_events        — public click events, leads, views, routed to beneficiaries
- event_routing_rules — who gets notified of what event types
- seo_mentions        — ingested blogs, news, social mentions
- legal_entities      — business umbrellas (Lennox Insurance Group LLC)
- entity_guild_bindings — which guilds operate under which legal entity
"""

import sqlite3, json, os, uuid, time, re

DB_PATH = os.environ.get("GUILD_DB", "/data/Projects/ATLAS/stores/guild_hub.sqlite")

def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    return sqlite3.connect(DB_PATH)

def _migrate_products_v2(db):
    """Add nixing / fulfillment columns to existing guild_products table."""
    cols = {r[1] for r in db.execute("PRAGMA table_info(guild_products)").fetchall()}
    new_cols = {
        "nix_percent": "INTEGER DEFAULT 0",
        "original_score": "INTEGER DEFAULT 100",
        "nixed_count": "INTEGER DEFAULT 0",
        "source_platform": "TEXT",
        "source_product_id": "TEXT",
        "dropship_payload": "TEXT",
        "fulfillment_status": "TEXT DEFAULT 'manual'",
    }
    for col, dtype in new_cols.items():
        if col not in cols:
            db.execute(f"ALTER TABLE guild_products ADD COLUMN {col} {dtype}")
    db.commit()


def _migrate_bazaar_v3(db):
    """Clip-to-sell (2026-08-18) — finders fees, clips attribution, order splits."""
    cols = {r[1] for r in db.execute("PRAGMA table_info(guild_products)").fetchall()}
    if "finders_fee_pct" not in cols:
        db.execute("ALTER TABLE guild_products ADD COLUMN finders_fee_pct INTEGER DEFAULT 0")
    cols = {r[1] for r in db.execute("PRAGMA table_info(guild_orders)").fetchall()}
    for col, dtype in {"clipper_id": "TEXT", "fee_pct_snapshot": "INTEGER", "split_json": "TEXT"}.items():
        if col not in cols:
            db.execute(f"ALTER TABLE guild_orders ADD COLUMN {col} {dtype}")
    db.execute("""CREATE TABLE IF NOT EXISTS product_clips (
        clip_id      TEXT PRIMARY KEY,
        product_id   TEXT NOT NULL,
        clipper_id   TEXT NOT NULL,
        fee_pct      INTEGER DEFAULT 0,
        created_at   INTEGER,
        UNIQUE(product_id, clipper_id)
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_clips_clipper ON product_clips(clipper_id)")
    db.commit()


def _ensure_schema():
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS guilds (
            guild_id      TEXT PRIMARY KEY,
            slug          TEXT UNIQUE NOT NULL,
            name          TEXT NOT NULL,
            domain        TEXT,
            tenant_type   TEXT NOT NULL,  -- lyv | lennox | xonnel | homerender3d | satellite | custom
            status        TEXT DEFAULT 'active', -- active | paused | archived
            owner_email   TEXT,
            seo_tags      TEXT,           -- JSON array
            description   TEXT,
            logo_url      TEXT,
            referral_cut_percent INTEGER DEFAULT 0,
            click_endpoint TEXT,          -- webhook URL for event delivery
            created_at    INTEGER,
            updated_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_guilds_slug ON guilds(slug);
        CREATE INDEX IF NOT EXISTS idx_guilds_type ON guilds(tenant_type);
        CREATE INDEX IF NOT EXISTS idx_guilds_status ON guilds(status);

        CREATE TABLE IF NOT EXISTS guild_links (
            link_id       TEXT PRIMARY KEY,
            from_guild_id TEXT NOT NULL,
            to_guild_id   TEXT NOT NULL,
            link_type     TEXT NOT NULL,  -- referral | partner | affiliate | sibling | parent | child
            terms_json    TEXT,           -- JSON {cut_percent, exclusive, duration_months}
            status        TEXT DEFAULT 'active',
            created_at    INTEGER,
            updated_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_links_from ON guild_links(from_guild_id);
        CREATE INDEX IF NOT EXISTS idx_links_to ON guild_links(to_guild_id);

        CREATE TABLE IF NOT EXISTS guild_members (
            member_id     TEXT PRIMARY KEY,
            guild_id      TEXT NOT NULL,
            email         TEXT NOT NULL,
            role          TEXT DEFAULT 'member', -- owner | admin | moderator | member
            permissions   TEXT,           -- JSON array
            display_name  TEXT,
            status        TEXT DEFAULT 'active',
            joined_at     INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_members_guild ON guild_members(guild_id);
        CREATE INDEX IF NOT EXISTS idx_members_email ON guild_members(email);

        CREATE TABLE IF NOT EXISTS guild_events (
            event_id      TEXT PRIMARY KEY,
            guild_id      TEXT NOT NULL,  -- source guild
            event_type    TEXT NOT NULL,  -- click | lead | sale | view | signup | quote | share
            payload_json  TEXT NOT NULL,  -- JSON {url, ip, ua, fingerprint, value_cents, tags}
            source_url    TEXT,
            referrer_url  TEXT,
            beneficiary_guild_ids TEXT,   -- JSON array of guilds who get this event
            ip_hash       TEXT,           -- privacy-preserving identifier
            fingerprint   TEXT,           -- browser fingerprint
            routed_at     INTEGER,        -- when beneficiaries were determined
            status        TEXT DEFAULT 'pending', -- pending | routed | delivered | expired
            created_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_events_guild ON guild_events(guild_id);
        CREATE INDEX IF NOT EXISTS idx_events_type ON guild_events(event_type);
        CREATE INDEX IF NOT EXISTS idx_events_status ON guild_events(status);
        CREATE INDEX IF NOT EXISTS idx_events_created ON guild_events(created_at);

        CREATE TABLE IF NOT EXISTS event_routing_rules (
            rule_id       TEXT PRIMARY KEY,
            source_guild_id TEXT,
            event_type    TEXT NOT NULL,
            beneficiary_guild_id TEXT NOT NULL,
            condition_json TEXT,          -- JSON {min_value_cents, tags_include, url_pattern}
            priority      INTEGER DEFAULT 0,
            status        TEXT DEFAULT 'active',
            created_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_rules_src ON event_routing_rules(source_guild_id);
        CREATE INDEX IF NOT EXISTS idx_rules_type ON event_routing_rules(event_type);

        CREATE TABLE IF NOT EXISTS seo_mentions (
            mention_id    TEXT PRIMARY KEY,
            url           TEXT NOT NULL,
            title         TEXT,
            content_snippet TEXT,
            source_domain TEXT,
            guild_tags    TEXT,           -- JSON array of guild slugs mentioned
            keywords      TEXT,           -- JSON array extracted
            sentiment     TEXT,           -- positive | neutral | negative
            ingest_method TEXT,           -- rss | api | manual | webhook
            raw_html      TEXT,
            processed     INTEGER DEFAULT 0,
            created_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_seo_guilds ON seo_mentions(guild_tags);
        CREATE INDEX IF NOT EXISTS idx_seo_domain ON seo_mentions(source_domain);
        CREATE INDEX IF NOT EXISTS idx_seo_processed ON seo_mentions(processed);

        CREATE TABLE IF NOT EXISTS legal_entities (
            entity_id     TEXT PRIMARY KEY,
            slug          TEXT UNIQUE NOT NULL,
            legal_name    TEXT NOT NULL,
            dba_name      TEXT,
            ein           TEXT,
            entity_type   TEXT DEFAULT 'llc', -- llc | corp | partnership | sole_proprietorship
            address       TEXT,
            city          TEXT,
            state         TEXT DEFAULT 'MA',
            zip           TEXT,
            phone         TEXT,
            email         TEXT,
            website       TEXT,
            registered_agent TEXT,
            status        TEXT DEFAULT 'active',
            created_at    INTEGER
        );

        CREATE TABLE IF NOT EXISTS entity_guild_bindings (
            binding_id    TEXT PRIMARY KEY,
            entity_id     TEXT NOT NULL,
            guild_id      TEXT NOT NULL,
            binding_type  TEXT DEFAULT 'operates_under', -- operates_under | subsidiary | affiliate | dba
            effective_date INTEGER,
            status        TEXT DEFAULT 'active'
        );
        CREATE INDEX IF NOT EXISTS idx_bind_entity ON entity_guild_bindings(entity_id);
        CREATE INDEX IF NOT EXISTS idx_bind_guild ON entity_guild_bindings(guild_id);

        CREATE TABLE IF NOT EXISTS guild_content_posts (
            post_id       TEXT PRIMARY KEY,
            guild_id      TEXT NOT NULL,
            content_type  TEXT DEFAULT 'blog',   -- blog | partner_page | description | landing | seo_article
            title         TEXT NOT NULL,
            slug          TEXT,
            excerpt       TEXT,
            body          TEXT,
            url           TEXT,
            image_url     TEXT,
            tags          TEXT,                   -- JSON array
            target_guild_ids TEXT,                -- JSON array of guilds who should surface this
            seo_score     REAL DEFAULT 0,
            status        TEXT DEFAULT 'published', -- draft | published | archived
            published_at  INTEGER,
            created_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_content_guild ON guild_content_posts(guild_id);
        CREATE INDEX IF NOT EXISTS idx_content_type  ON guild_content_posts(content_type);
        CREATE INDEX IF NOT EXISTS idx_content_status ON guild_content_posts(status);

        CREATE TABLE IF NOT EXISTS guild_offers (
            offer_id      TEXT PRIMARY KEY,
            guild_id      TEXT NOT NULL,
            title         TEXT NOT NULL,
            description   TEXT,
            code          TEXT,
            discount_percent INTEGER DEFAULT 0,
            discount_cents   INTEGER DEFAULT 0,
            minimum_cents    INTEGER DEFAULT 0,
            target_guild_ids TEXT,                -- JSON array
            valid_from    INTEGER,
            valid_until   INTEGER,
            redemption_url TEXT,
            status        TEXT DEFAULT 'active',  -- active | paused | expired
            created_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_offers_guild ON guild_offers(guild_id);
        CREATE INDEX IF NOT EXISTS idx_offers_status ON guild_offers(status);

        CREATE TABLE IF NOT EXISTS guild_newsletters (
            newsletter_id TEXT PRIMARY KEY,
            guild_id      TEXT NOT NULL,
            subject       TEXT NOT NULL,
            body_html     TEXT,
            body_text     TEXT,
            offer_refs    TEXT,                   -- JSON array of offer_ids
            target_guild_ids TEXT,                -- JSON array
            sent_at       INTEGER,
            open_count    INTEGER DEFAULT 0,
            click_count   INTEGER DEFAULT 0,
            status        TEXT DEFAULT 'draft', -- draft | sent | archived
            created_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_news_guild ON guild_newsletters(guild_id);
        CREATE INDEX IF NOT EXISTS idx_news_status ON guild_newsletters(status);

        CREATE TABLE IF NOT EXISTS guild_products (
            product_id    TEXT PRIMARY KEY,
            guild_id      TEXT NOT NULL,
            sku           TEXT,
            name          TEXT NOT NULL,
            description   TEXT,
            price_cents   INTEGER DEFAULT 0,
            cost_cents    INTEGER DEFAULT 0,
            image_url     TEXT,
            tags          TEXT,                   -- JSON array
            inventory_count INTEGER DEFAULT 0,
            status        TEXT DEFAULT 'active',  -- active | paused | discontinued
            created_at    INTEGER,
            updated_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_products_guild ON guild_products(guild_id);
        CREATE INDEX IF NOT EXISTS idx_products_status ON guild_products(status);
        CREATE INDEX IF NOT EXISTS idx_products_sku ON guild_products(sku);

        CREATE TABLE IF NOT EXISTS product_taxonomy (
            taxonomy_id  TEXT PRIMARY KEY,
            category     TEXT NOT NULL,      -- apparel | prints | digital | etc
            subcategory  TEXT,
            name         TEXT NOT NULL,
            description  TEXT,
            provider     TEXT,               -- printful | printify | shopify | self | tiktok | temu
            provider_url TEXT,
            designable   INTEGER DEFAULT 1,  -- agent can design artwork
            example_products TEXT,           -- JSON array of example strings
            tags         TEXT,               -- JSON array
            sort_order   INTEGER DEFAULT 0,
            status       TEXT DEFAULT 'active',
            created_at   INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_taxonomy_category ON product_taxonomy(category);
        CREATE INDEX IF NOT EXISTS idx_taxonomy_provider ON product_taxonomy(provider);

        CREATE TABLE IF NOT EXISTS guild_orders (
            order_id      TEXT PRIMARY KEY,
            product_id    TEXT NOT NULL,
            guild_id      TEXT NOT NULL,
            buyer_email   TEXT,
            quantity      INTEGER DEFAULT 1,
            unit_price_cents INTEGER DEFAULT 0,
            total_cents   INTEGER DEFAULT 0,
            commission_cents INTEGER DEFAULT 0,   -- nix% cut
            referrer_guild_id TEXT,                -- who referred the sale
            status        TEXT DEFAULT 'pending', -- pending | paid | shipped | refunded | cancelled
            stripe_payment_intent_id TEXT,
            metadata_json TEXT,                   -- JSON
            created_at    INTEGER,
            updated_at    INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_orders_guild ON guild_orders(guild_id);
        CREATE INDEX IF NOT EXISTS idx_orders_status ON guild_orders(status);
        CREATE INDEX IF NOT EXISTS idx_orders_buyer ON guild_orders(buyer_email);
        """)
        _migrate_products_v2(db)
        _migrate_bazaar_v3(db)
        db.commit()

# ── Guilds ─────────────────────────────────

def create_guild(slug, name, tenant_type, **kwargs):
    _ensure_schema()
    now = int(time.time())
    gid = "guild-" + uuid.uuid4().hex[:10]
    defaults = dict(domain="", status="active", owner_email="", seo_tags="[]", description="", logo_url="",
                    referral_cut_percent=0, click_endpoint="", updated_at=now, created_at=now)
    defaults.update(kwargs)
    if isinstance(defaults.get("seo_tags"), list): defaults["seo_tags"] = json.dumps(defaults["seo_tags"])
    keys = ["guild_id","slug","name","tenant_type"] + list(defaults.keys())
    vals = [gid, slug, name, tenant_type] + [defaults[k] for k in keys[4:]]
    with _conn() as db:
        db.execute(f"INSERT INTO guilds ({','.join(keys)}) VALUES ({','.join(['?']*len(keys))})", vals)
        db.commit()
    return gid

def list_guilds(tenant_type=None, status="active", limit=50, offset=0):
    _ensure_schema()
    clauses, params = ["status=?"], [status]
    if tenant_type: clauses.append("tenant_type=?"); params.append(tenant_type)
    where = "WHERE " + " AND ".join(clauses)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM guilds {where} ORDER BY updated_at DESC LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
        return [_rowdict(r) for r in rows]

def get_guild(guild_id):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM guilds WHERE guild_id=?", (guild_id,)).fetchone()
        return _rowdict(r) if r else None

def get_guild_by_slug(slug):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM guilds WHERE slug=?", (slug,)).fetchone()
        return _rowdict(r) if r else None

# ── Links ──────────────────────────────────

def create_link(from_guild_id, to_guild_id, link_type="referral", **kwargs):
    _ensure_schema()
    now = int(time.time())
    lid = "link-" + uuid.uuid4().hex[:10]
    defaults = dict(terms_json="{}", status="active", updated_at=now, created_at=now)
    defaults.update(kwargs)
    if isinstance(defaults.get("terms_json"), dict): defaults["terms_json"] = json.dumps(defaults["terms_json"])
    with _conn() as db:
        db.execute("INSERT INTO guild_links (link_id, from_guild_id, to_guild_id, link_type, terms_json, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                   (lid, from_guild_id, to_guild_id, link_type, defaults["terms_json"], defaults["status"], now, now))
        db.commit()
    return lid

def list_links(from_guild_id=None, to_guild_id=None, link_type=None, status="active"):
    _ensure_schema()
    clauses, params = ["status=?"], [status]
    if from_guild_id: clauses.append("from_guild_id=?"); params.append(from_guild_id)
    if to_guild_id:   clauses.append("to_guild_id=?"); params.append(to_guild_id)
    if link_type:     clauses.append("link_type=?"); params.append(link_type)
    where = "WHERE " + " AND ".join(clauses)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM guild_links {where} ORDER BY updated_at DESC", params).fetchall()
        return [_rowdict(r) for r in rows]

def get_linked_guilds(guild_id, link_type=None):
    """Get all guilds linked FROM this guild (outbound)."""
    links = list_links(from_guild_id=guild_id, link_type=link_type)
    return [get_guild(l["to_guild_id"]) for l in links]

# ── Events ─────────────────────────────────

def record_event(guild_id, event_type, payload, source_url="", referrer_url="", ip_hash="", fingerprint=""):
    _ensure_schema()
    now = int(time.time())
    eid = "evt-" + uuid.uuid4().hex[:12]
    if isinstance(payload, dict): payload = json.dumps(payload)
    with _conn() as db:
        db.execute("""
            INSERT INTO guild_events (event_id, guild_id, event_type, payload_json, source_url, referrer_url, beneficiary_guild_ids, ip_hash, fingerprint, routed_at, status, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """, (eid, guild_id, event_type, payload, source_url, referrer_url, json.dumps([]), ip_hash, fingerprint, None, "pending", now))
        db.commit()
    return eid

def list_events(guild_id=None, event_type=None, status=None, limit=50, offset=0):
    _ensure_schema()
    clauses, params = [], []
    if guild_id:  clauses.append("guild_id=?"); params.append(guild_id)
    if event_type: clauses.append("event_type=?"); params.append(event_type)
    if status:    clauses.append("status=?"); params.append(status)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM guild_events {where} ORDER BY created_at DESC LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
        return [_rowdict(r) for r in rows]

def route_event(event_id):
    """Determine beneficiary guilds for an event and update row."""
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        evt = db.execute("SELECT * FROM guild_events WHERE event_id=?", (event_id,)).fetchone()
        if not evt:
            return {"ok": False, "error": "not found"}
        evt = _rowdict(evt)
        # Find matching routing rules
        rules = db.execute("""
            SELECT * FROM event_routing_rules
            WHERE (source_guild_id=? OR source_guild_id IS NULL) AND event_type=? AND status='active'
            ORDER BY priority DESC
        """, (evt["guild_id"], evt["event_type"])).fetchall()
        beneficiaries = []
        payload = evt.get("payload_json") or {}
        if isinstance(payload, str):
            try: payload = json.loads(payload)
            except Exception: payload = {}
        for rule in rules:
            r = _rowdict(rule)
            cond = r.get("condition_json") or {}
            if isinstance(cond, str):
                try: cond = json.loads(cond)
                except Exception: cond = {}
            match = True
            if "min_value_cents" in cond and payload.get("value_cents", 0) < cond["min_value_cents"]:
                match = False
            if "tags_include" in cond:
                evt_tags = set(payload.get("tags", []))
                if not any(t in evt_tags for t in cond["tags_include"]):
                    match = False
            if "url_pattern" in cond:
                if not re.search(cond["url_pattern"], evt.get("source_url", "")):
                    match = False
            if match:
                beneficiaries.append(r["beneficiary_guild_id"])
        now = int(time.time())
        db.execute("UPDATE guild_events SET beneficiary_guild_ids=?, routed_at=?, status='routed' WHERE event_id=?",
                   (json.dumps(list(dict.fromkeys(beneficiaries))), now, event_id))
        db.commit()
        return {"ok": True, "beneficiaries": beneficiaries}

# ── Routing Rules ──────────────────────────

def create_routing_rule(source_guild_id, event_type, beneficiary_guild_id, condition=None, priority=0):
    _ensure_schema()
    now = int(time.time())
    rid = "rule-" + uuid.uuid4().hex[:10]
    cond = json.dumps(condition or {})
    with _conn() as db:
        db.execute("""
            INSERT INTO event_routing_rules (rule_id, source_guild_id, event_type, beneficiary_guild_id, condition_json, priority, status, created_at)
            VALUES (?,?,?,?,?,?,?,?)
        """, (rid, source_guild_id, event_type, beneficiary_guild_id, cond, priority, "active", now))
        db.commit()
    return rid

def list_routing_rules(source_guild_id=None, event_type=None):
    _ensure_schema()
    clauses, params = ["status='active'"], []
    if source_guild_id: clauses.append("source_guild_id=?"); params.append(source_guild_id)
    if event_type:      clauses.append("event_type=?"); params.append(event_type)
    where = "WHERE " + " AND ".join(clauses)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM event_routing_rules {where} ORDER BY priority DESC, created_at DESC", params).fetchall()
        return [_rowdict(r) for r in rows]

# ── SEO Mentions ───────────────────────────

def ingest_mention(url, title="", content_snippet="", source_domain="", guild_tags=None, keywords=None, sentiment="neutral", ingest_method="manual", raw_html=""):
    _ensure_schema()
    now = int(time.time())
    mid = "seo-" + uuid.uuid4().hex[:10]
    guild_tags = json.dumps(guild_tags or [])
    keywords = json.dumps(keywords or [])
    with _conn() as db:
        db.execute("""
            INSERT INTO seo_mentions (mention_id, url, title, content_snippet, source_domain, guild_tags, keywords, sentiment, ingest_method, raw_html, processed, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """, (mid, url, title, content_snippet, source_domain, guild_tags, keywords, sentiment, ingest_method, raw_html, 0, now))
        db.commit()
    return mid

def list_mentions(guild_tag=None, processed=None, sentiment=None, limit=50, offset=0):
    _ensure_schema()
    clauses, params = [], []
    if guild_tag: clauses.append("guild_tags LIKE ?"); params.append(f'%{guild_tag}%')
    if processed is not None: clauses.append("processed=?"); params.append(int(processed))
    if sentiment: clauses.append("sentiment=?"); params.append(sentiment)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM seo_mentions {where} ORDER BY created_at DESC LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
        return [_rowdict(r) for r in rows]

def mark_mention_processed(mention_id):
    _ensure_schema()
    with _conn() as db:
        db.execute("UPDATE seo_mentions SET processed=1 WHERE mention_id=?", (mention_id,))
        db.commit()
    return True

# ── Legal Entities ─────────────────────────

def create_legal_entity(slug, legal_name, **kwargs):
    _ensure_schema()
    now = int(time.time())
    eid = "ent-" + uuid.uuid4().hex[:10]
    defaults = dict(dba_name="", ein="", entity_type="llc", address="", city="", state="MA", zip="", phone="", email="", website="", registered_agent="", status="active", created_at=now)
    defaults.update(kwargs)
    keys = ["entity_id","slug","legal_name"] + list(defaults.keys())
    vals = [eid, slug, legal_name] + [defaults[k] for k in keys[3:]]
    with _conn() as db:
        db.execute(f"INSERT INTO legal_entities ({','.join(keys)}) VALUES ({','.join(['?']*len(keys))})", vals)
        db.commit()
    return eid

def list_entities(status="active"):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT * FROM legal_entities WHERE status=? ORDER BY created_at DESC", (status,)).fetchall()
        return [_rowdict(r) for r in rows]

def get_entity(entity_id):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM legal_entities WHERE entity_id=?", (entity_id,)).fetchone()
        return _rowdict(r) if r else None

def bind_guild_to_entity(entity_id, guild_id, binding_type="operates_under"):
    _ensure_schema()
    now = int(time.time())
    bid = "bind-" + uuid.uuid4().hex[:10]
    with _conn() as db:
        db.execute("INSERT INTO entity_guild_bindings (binding_id, entity_id, guild_id, binding_type, effective_date, status) VALUES (?,?,?,?,?,?)",
                   (bid, entity_id, guild_id, binding_type, now, "active"))
        db.commit()
    return bid

def get_guild_bindings(guild_id):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""
            SELECT b.*, e.legal_name, e.slug as entity_slug FROM entity_guild_bindings b
            JOIN legal_entities e ON b.entity_id=e.entity_id
            WHERE b.guild_id=? AND b.status='active'
        """, (guild_id,)).fetchall()
        return [_rowdict(r) for r in rows]

def get_entity_guilds(entity_id):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""
            SELECT g.* FROM entity_guild_bindings b
            JOIN guilds g ON b.guild_id=g.guild_id
            WHERE b.entity_id=? AND b.status='active'
        """, (entity_id,)).fetchall()
        return [_rowdict(r) for r in rows]

# ── Utilities ──────────────────────────────

def _rowdict(r):
    d = dict(r)
    for k in ("seo_tags","terms_json","payload_json","beneficiary_guild_ids","condition_json","guild_tags","keywords","permissions","tags","target_guild_ids","offer_refs"):
        if k in d and isinstance(d[k], str):
            try: d[k] = json.loads(d[k])
            except Exception: pass
    return d

# ── Content Posts ──────────────────────────

def create_content_post(guild_id, title, content_type="blog", **kwargs):
    _ensure_schema()
    now = int(time.time())
    pid = "post-" + uuid.uuid4().hex[:10]
    defaults = dict(slug="", excerpt="", body="", url="", image_url="", tags="[]",
                    target_guild_ids="[]", seo_score=0, status="published", published_at=now)
    defaults.update(kwargs)
    if isinstance(defaults.get("tags"), list): defaults["tags"] = json.dumps(defaults["tags"])
    if isinstance(defaults.get("target_guild_ids"), list): defaults["target_guild_ids"] = json.dumps(defaults["target_guild_ids"])
    keys = ["post_id","guild_id","content_type","title"] + [k for k in defaults.keys() if k not in ("post_id","guild_id","content_type","title")]
    vals = [pid, guild_id, content_type, title] + [defaults[k] for k in keys[4:]]
    with _conn() as db:
        db.execute(f"INSERT INTO guild_content_posts ({','.join(keys)}) VALUES ({','.join(['?']*len(keys))})", vals)
        db.commit()
    return pid

def list_content_posts(guild_id=None, content_type=None, status="published", target_guild_id=None, limit=50, offset=0):
    _ensure_schema()
    clauses, params = ["status=?"], [status]
    if guild_id: clauses.append("guild_id=?"); params.append(guild_id)
    if content_type: clauses.append("content_type=?"); params.append(content_type)
    where = "WHERE " + " AND ".join(clauses)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM guild_content_posts {where} ORDER BY published_at DESC LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
        out = [_rowdict(r) for r in rows]
    if target_guild_id:
        out = [p for p in out if target_guild_id in (p.get("target_guild_ids") or []) or not p.get("target_guild_ids")]
    return out

def get_content_post(post_id):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM guild_content_posts WHERE post_id=?", (post_id,)).fetchone()
        return _rowdict(r) if r else None

# ── Offers ─────────────────────────────────

def create_offer(guild_id, title, **kwargs):
    _ensure_schema()
    now = int(time.time())
    oid = "offer-" + uuid.uuid4().hex[:10]
    defaults = dict(description="", code="", discount_percent=0, discount_cents=0, minimum_cents=0,
                    target_guild_ids="[]", valid_from=now, valid_until=now+2592000,
                    redemption_url="", status="active", created_at=now)
    defaults.update(kwargs)
    if isinstance(defaults.get("target_guild_ids"), list): defaults["target_guild_ids"] = json.dumps(defaults["target_guild_ids"])
    keys = ["offer_id","guild_id","title"] + [k for k in defaults.keys() if k not in ("offer_id","guild_id","title")]
    vals = [oid, guild_id, title] + [defaults[k] for k in keys[3:]]
    with _conn() as db:
        db.execute(f"INSERT INTO guild_offers ({','.join(keys)}) VALUES ({','.join(['?']*len(keys))})", vals)
        db.commit()
    return oid

def list_offers(guild_id=None, status="active", target_guild_id=None, limit=50, offset=0):
    _ensure_schema()
    clauses, params = ["status=?"], [status]
    now = int(time.time())
    clauses.append("(valid_until IS NULL OR valid_until >= ?)"); params.append(now)
    if guild_id: clauses.append("guild_id=?"); params.append(guild_id)
    where = "WHERE " + " AND ".join(clauses)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM guild_offers {where} ORDER BY created_at DESC LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
        out = [_rowdict(r) for r in rows]
    if target_guild_id:
        out = [o for o in out if target_guild_id in (o.get("target_guild_ids") or []) or not o.get("target_guild_ids")]
    return out

def get_offer(offer_id):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM guild_offers WHERE offer_id=?", (offer_id,)).fetchone()
        return _rowdict(r) if r else None

# ── Newsletters ────────────────────────────

def create_newsletter(guild_id, subject, **kwargs):
    _ensure_schema()
    now = int(time.time())
    nid = "news-" + uuid.uuid4().hex[:10]
    defaults = dict(body_html="", body_text="", offer_refs="[]", target_guild_ids="[]",
                    sent_at=None, open_count=0, click_count=0, status="draft", created_at=now)
    defaults.update(kwargs)
    if isinstance(defaults.get("offer_refs"), list): defaults["offer_refs"] = json.dumps(defaults["offer_refs"])
    if isinstance(defaults.get("target_guild_ids"), list): defaults["target_guild_ids"] = json.dumps(defaults["target_guild_ids"])
    keys = ["newsletter_id","guild_id","subject"] + [k for k in defaults.keys() if k not in ("newsletter_id","guild_id","subject")]
    vals = [nid, guild_id, subject] + [defaults[k] for k in keys[3:]]
    with _conn() as db:
        db.execute(f"INSERT INTO guild_newsletters ({','.join(keys)}) VALUES ({','.join(['?']*len(keys))})", vals)
        db.commit()
    return nid

def list_newsletters(guild_id=None, status=None, target_guild_id=None, limit=50, offset=0):
    _ensure_schema()
    clauses, params = [], []
    if guild_id: clauses.append("guild_id=?"); params.append(guild_id)
    if status:    clauses.append("status=?"); params.append(status)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM guild_newsletters {where} ORDER BY sent_at DESC, created_at DESC LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
        out = [_rowdict(r) for r in rows]
    if target_guild_id:
        out = [n for n in out if target_guild_id in (n.get("target_guild_ids") or []) or not n.get("target_guild_ids")]
    return out

def get_newsletter(newsletter_id):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM guild_newsletters WHERE newsletter_id=?", (newsletter_id,)).fetchone()
        return _rowdict(r) if r else None

# ── Products ───────────────────────────────

def create_product(guild_id, name, **kwargs):
    _ensure_schema()
    now = int(time.time())
    pid = "prod-" + uuid.uuid4().hex[:10]
    defaults = dict(sku="", description="", price_cents=0, cost_cents=0, image_url="",
                    tags="[]", inventory_count=0, status="active",
                    nix_percent=0, original_score=100, nixed_count=0,
                    source_platform="original", source_product_id="", dropship_payload="{}",
                    fulfillment_status="manual", updated_at=now, created_at=now)
    defaults.update(kwargs)
    for json_key in ("tags", "dropship_payload"):
        if isinstance(defaults.get(json_key), (list, dict)):
            defaults[json_key] = json.dumps(defaults[json_key])
    keys = ["product_id","guild_id","name"] + list(defaults.keys())
    vals = [pid, guild_id, name] + [defaults[k] for k in list(defaults.keys())]
    with _conn() as db:
        db.execute("INSERT INTO guild_products (" + ",".join(keys) + ") VALUES (" + ",".join(["?"]*len(keys)) + ")", vals)
        db.commit()
    return pid

def list_products(guild_id=None, status="active", limit=50, offset=0):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        q = "SELECT * FROM guild_products WHERE 1=1"
        args = []
        if guild_id:
            q += " AND guild_id=?"; args.append(guild_id)
        if status:
            q += " AND status=?"; args.append(status)
        q += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        args.extend([limit, offset])
        rows = db.execute(q, args).fetchall()
        return [_rowdict(r) for r in rows]

def get_product(product_id):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM guild_products WHERE product_id=?", (product_id,)).fetchone()
        return _rowdict(r) if r else None


# ── Product Taxonomy ───────────────────────

PRODUCT_TAXONOMY = [
    ("apparel", "tops", "T-Shirts", "Cotton/poly blend tees in sizes XS-5XL. The canonical agent-designed product.", "printful", "https://developers.printful.com/docs/", 1, ["Unisex Tee", "V-Neck", "Long Sleeve"], ["clothing", "apparel", "tee"]),
    ("apparel", "tops", "Hoodies", "Pullover and zip-up hoodies. High-margin, high-virality dropshipping staple.", "printful", "https://developers.printful.com/docs/", 1, ["Pullover Hoodie", "Zip Hoodie"], ["clothing", "apparel", "hoodie"]),
    ("apparel", "bottoms", "Sweatpants & Joggers", "Comfort-fit joggers and sweatpants.", "printful", "https://developers.printful.com/docs/", 1, ["Unisex Joggers"], ["clothing", "apparel", "pants"]),
    ("apparel", "headwear", "Hats & Beanies", "Dad hats, snapbacks, beanies, trucker hats.", "printful", "https://developers.printful.com/docs/", 1, ["Dad Hat", "Beanie", "Trucker Cap"], ["clothing", "apparel", "hat"]),
    ("apparel", "socks", "Socks", "Crew and ankle socks with all-over print.", "printify", "https://developers.printify.com/", 1, ["Crew Socks", "Ankle Socks"], ["clothing", "apparel", "socks"]),
    ("accessories", "bags", "Tote Bags", "Canvas totes, drawstring bags, fanny packs.", "printful", "https://developers.printful.com/docs/", 1, ["Canvas Tote", "Drawstring Bag"], ["accessories", "bag"]),
    ("accessories", "drinkware", "Mugs & Bottles", "Coffee mugs, travel mugs, water bottles.", "printful", "https://developers.printful.com/docs/", 1, ["11oz Mug", "Travel Mug", "Water Bottle"], ["accessories", "drinkware", "mug"]),
    ("accessories", "phone", "Phone Cases", "iPhone, Samsung, Google Pixel cases.", "printful", "https://developers.printful.com/docs/", 1, ["iPhone Case", "Samsung Case"], ["accessories", "phone", "case"]),
    ("home", "decor", "Posters & Prints", "Matte, glossy, framed, and canvas prints.", "printful", "https://developers.printful.com/docs/", 1, ["Poster 18x24", "Framed Print", "Canvas Wrap"], ["home", "decor", "print"]),
    ("home", "decor", "Pillows & Blankets", "Throw pillows, pillowcases, blankets, tapestries.", "printful", "https://developers.printful.com/docs/", 1, ["Throw Pillow", "Fleece Blanket", "Tapestry"], ["home", "decor", "comfort"]),
    ("stickers", "paper", "Stickers & Decals", "Die-cut stickers, bumper stickers, laptop decals.", "printful", "https://developers.printful.com/docs/", 1, ["Die-Cut Sticker", "Bumper Sticker"], ["stickers", "decal"]),
    ("digital", "download", "Digital Downloads", "Wallpapers, presets, LUTs, .bb recipes, prompt packs, e-books.", "self", "", 1, ["Wallpaper Pack", "Prompt Pack", "LUT Bundle"], ["digital", "download"]),
    ("digital", "3d", "3D Models & Assets", "GLB avatars, VRM models, game props, architecture fixtures.", "self", "", 1, ["VRM Avatar", "Game Prop Pack", "Architecture Fixture"], ["digital", "3d", "asset"]),
    ("digital", "audio", "Music & Audio", "Loops, sound packs, podcast intros, AI vocals.", "self", "", 1, ["Loop Kit", "Sound Pack", "Intro Sting"], ["digital", "audio", "music"]),
    ("crypto", "token", "Crypto Art / Sui Objects", "Digital collectibles, Move contracts, burnable action items.", "bitwisex", "", 1, ["BitwiseX Badge", "zNix Token Art"], ["crypto", "nft", "sui"]),
    ("saas", "template", "SaaS Add-ons", "zNix templates, automation graphs, GUI behavior boards.", "nixportal", "", 1, ["Automation Graph", "GUI Behavior Board"], ["saas", "template", "automation"]),
    ("services", "gig", "Services", "Custom renders, social management, bot setup, design gigs.", "nixportal", "", 0, ["Social Setup", "Render Job", "Bot Calibration"], ["services", "gig"]),
    ("classifieds", "local", "Classifieds", "Local goods, tickets, event slots, help wanted.", "nixportal", "", 0, ["Help Wanted", "Event Ticket", "Local Item"], ["classifieds", "local"]),
    ("import", "csv", "CSV Product Import", "Bulk upload via Shopify-style CSV.", "shopify", "https://shopify.dev/docs/api/admin", 0, [], ["import", "csv", "bulk"]),
    ("import", "tiktok", "TikTok Shop", "Sync products to TikTok Shop seller account.", "tiktok", "https://partner.tiktokshop.com/docv2/page/main", 0, [], ["import", "tiktok", "shop"]),
    ("import", "temu", "Temu Seller", "List products on Temu (manual/API where available).", "temu", "https://seller.temu.com", 0, [], ["import", "temu", "shop"]),
]


def seed_taxonomy():
    """Idempotent seed of the product taxonomy table."""
    _ensure_schema()
    now = int(time.time())
    with _conn() as db:
        for i, (category, subcategory, name, description, provider, provider_url, designable, examples, tags) in enumerate(PRODUCT_TAXONOMY):
            tid = f"tax-{category[:3]}-{i:03d}"
            db.execute("""
                INSERT OR IGNORE INTO product_taxonomy
                (taxonomy_id, category, subcategory, name, description, provider, provider_url,
                 designable, example_products, tags, sort_order, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            """, (tid, category, subcategory, name, description, provider, provider_url,
                  designable, json.dumps(examples), json.dumps(tags), i, now))
        db.commit()
    return len(PRODUCT_TAXONOMY)


def list_taxonomy(category=None, provider=None, designable=None):
    """Return taxonomy rows, optionally filtered."""
    _ensure_schema()
    clauses, params = [], []
    if category:
        clauses.append("category=?"); params.append(category)
    if provider:
        clauses.append("provider=?"); params.append(provider)
    if designable is not None:
        clauses.append("designable=?"); params.append(int(designable))
    where_sql = "WHERE " + " AND ".join(clauses) if clauses else ""
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            f"SELECT * FROM product_taxonomy {where_sql} ORDER BY sort_order",
            params
        ).fetchall()
        out = []
        for r in rows:
            d = _rowdict(r)
            for k in ("example_products", "tags"):
                if d.get(k) and isinstance(d[k], str):
                    try:
                        d[k] = json.loads(d[k])
                    except Exception:
                        d[k] = []
            out.append(d)
        return out


# ── Orders ─────────────────────────────────

def create_order(product_id, guild_id, buyer_email, quantity=1, unit_price_cents=0, referrer_guild_id=None, **kwargs):
    _ensure_schema()
    now = int(time.time())
    oid = "ord-" + uuid.uuid4().hex[:10]
    total = quantity * unit_price_cents
    # nix% commission: read guild referral_cut_percent
    cut = 0
    with _conn() as db:
        db.row_factory = sqlite3.Row
        g = db.execute("SELECT referral_cut_percent FROM guilds WHERE guild_id=?", (guild_id,)).fetchone()
        if g and g["referral_cut_percent"]:
            cut = int(total * g["referral_cut_percent"] / 100)
    defaults = dict(status="pending", stripe_payment_intent_id="", metadata_json="{}", updated_at=now, created_at=now)
    defaults.update(kwargs)
    keys = ["order_id","product_id","guild_id","buyer_email","quantity","unit_price_cents","total_cents","commission_cents","referrer_guild_id"] + list(defaults.keys())
    vals = [oid, product_id, guild_id, buyer_email, quantity, unit_price_cents, total, cut, referrer_guild_id or ""] + [defaults[k] for k in list(defaults.keys())]
    with _conn() as db:
        db.execute("INSERT INTO guild_orders (" + ",".join(keys) + ") VALUES (" + ",".join(["?"]*len(keys)) + ")", vals)
        db.commit()
    return oid

def list_orders(guild_id=None, status=None, buyer_email=None, limit=50, offset=0):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        q = "SELECT * FROM guild_orders WHERE 1=1"
        args = []
        if guild_id:
            q += " AND guild_id=?"; args.append(guild_id)
        if status:
            q += " AND status=?"; args.append(status)
        if buyer_email:
            q += " AND buyer_email=?"; args.append(buyer_email)
        q += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        args.extend([limit, offset])
        rows = db.execute(q, args).fetchall()
        return [_rowdict(r) for r in rows]

def get_order(order_id):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM guild_orders WHERE order_id=?", (order_id,)).fetchone()
        return _rowdict(r) if r else None

# ── Network Feed ───────────────────────────

def network_feed(guild_id, limit=20):
    """Fetch content_posts, offers, and newsletters from linked guilds for surfacing on a given guild."""
    _ensure_schema()
    # Find linked guilds
    with _conn() as db:
        db.row_factory = sqlite3.Row
        linked = db.execute("""
            SELECT DISTINCT to_guild_id AS gid FROM guild_links WHERE from_guild_id=? AND status='active'
            UNION
            SELECT DISTINCT from_guild_id AS gid FROM guild_links WHERE to_guild_id=? AND status='active'
        """, (guild_id, guild_id)).fetchall()
        linked_ids = [r["gid"] for r in linked]
    if not linked_ids:
        return {"posts":[], "offers":[], "newsletters":[]}
    posts = []
    offers = []
    newsletters = []
    for gid in linked_ids:
        posts.extend(list_content_posts(guild_id=gid, status="published", target_guild_id=guild_id, limit=5))
        offers.extend(list_offers(guild_id=gid, status="active", target_guild_id=guild_id, limit=5))
        newsletters.extend(list_newsletters(guild_id=gid, status="sent", target_guild_id=guild_id, limit=3))
    posts.sort(key=lambda x: x.get("published_at") or 0, reverse=True)
    offers.sort(key=lambda x: (x.get("created_at") or 0), reverse=True)
    newsletters.sort(key=lambda x: (x.get("sent_at") or x.get("created_at") or 0), reverse=True)
    return {"posts": posts[:limit], "offers": offers[:limit], "newsletters": newsletters[:limit], "linked_guilds": linked_ids}

def seed_demo():
    _ensure_schema()
    # Legal entity
    ent_id = create_legal_entity("lennox-insurance-group-llc", "Lennox Insurance Group LLC",
                                  dba_name="Lennox Insurance Group",
                                  ein="XX-XXXXXXX",
                                  entity_type="llc",
                                  address="100 Main St", city="Wakefield", state="MA", zip="01880",
                                  phone="617-555-0100", email="legal@lennoxinsurancegroup.com",
                                  website="https://lennoxinsurancegroup.com",
                                  registered_agent="Thomas Lee")
    # Guilds
    g_lyv = create_guild("lyv", "Lyv Realty", "lyv",
                         domain="lyv-realty-ai.com",
                         description="AI-powered real estate listings and property visualization.",
                         seo_tags=["real estate","homes","listings","MA","Boston","Wakefield"],
                         referral_cut_percent=15,
                         click_endpoint="http://localhost:7812/api/lyv/events")
    g_len = create_guild("lennox", "Lennox Insurance Group", "lennox",
                         domain="lennoxinsurancegroup.com",
                         description="Full-service insurance brokerage — auto, home, life, commercial.",
                         seo_tags=["insurance","auto","home","life","commercial","EZLynx","MA"],
                         referral_cut_percent=10,
                         click_endpoint="http://localhost:7813/api/lennox/events")
    g_3x = create_guild("3xonnel", "3xonnel Decision Graphs", "xonnel",
                        domain="3xonnel.com",
                        description="Non-linear agentic reasoning platform for teams.",
                        seo_tags=["AI","workflow","graphs","agents","reasoning"],
                        referral_cut_percent=5)
    g_hr = create_guild("homerender3d", "HomeRender3D", "homerender3d",
                        domain="homerender3d.com",
                        description="ArchViz, furnishing, and interior design for real estate.",
                        seo_tags=["3D","render","furniture","interior design","real estate"],
                        referral_cut_percent=12,
                        click_endpoint="http://localhost:7815/api/homerender3d/events")
    g_nix = create_guild("nixstring", "Nixstring Platform", "satellite",
                         domain="nixstring.com",
                         description="Universal SaaS platform and browser ecosystem.",
                         seo_tags=["SaaS","platform","browser","tools"],
                         referral_cut_percent=0)
    # Bind Lennox guild to legal entity
    bind_guild_to_entity(ent_id, g_len, "operates_under")
    # Cross-links
    create_link(g_lyv, g_len, "referral",
                terms_json={"cut_percent":10, "exclusive":False, "duration_months":12, "trigger":"property_view_homeowner"})
    create_link(g_len, g_lyv, "referral",
                terms_json={"cut_percent":15, "exclusive":False, "duration_months":12, "trigger":"policy_home_purchase"})
    create_link(g_hr, g_lyv, "sibling",
                terms_json={"cut_percent":5, "trigger":"render_completed_listing"})
    create_link(g_lyv, g_hr, "referral",
                terms_json={"cut_percent":8, "trigger":"listing_created_archviz"})
    create_link(g_len, g_3x, "partner",
                terms_json={"cut_percent":3, "trigger":"onboarding_dag_complete"})
    # Routing rules
    create_routing_rule(g_lyv, "click", g_len,
                        condition={"tags_include":["homeowner","property_view"],"min_value_cents":0})
    create_routing_rule(g_lyv, "lead", g_len,
                        condition={"tags_include":["home_buyer","mortgage"],"min_value_cents":10000})
    create_routing_rule(g_len, "quote", g_lyv,
                        condition={"tags_include":["home_policy","new_home"],"min_value_cents":50000})
    create_routing_rule(g_hr, "click", g_lyv,
                        condition={"tags_include":["template_view","room_design"],"min_value_cents":0})
    create_routing_rule(g_lyv, "click", g_hr,
                        condition={"tags_include":["listing_view","needs_render"],"min_value_cents":0})

    # ── Demo Content Posts (cross-tenant SEO blog network) ──
    create_content_post(g_len, "First-Time Home Buyer's Insurance Guide",
        content_type="blog",
        slug="first-time-homebuyers-insurance",
        excerpt="Everything you need to know about homeowners insurance when buying your first home in Massachusetts.",
        body="Buying your first home is exciting... [full article body]",
        url="https://lennoxinsurancegroup.com/blog/first-time-homebuyers-insurance",
        tags=["insurance","home","first-time buyer","MA","guide"],
        target_guild_ids=[g_lyv, g_hr],
        seo_score=85)
    create_content_post(g_lyv, "5 Properties with Stunning Architectural Renderings",
        content_type="blog",
        slug="top-rendered-properties",
        excerpt="See how 3D visualization helps buyers envision their future home before stepping inside.",
        body="Architectural visualization has transformed real estate...",
        url="https://lyv-realty-ai.com/blog/top-rendered-properties",
        tags=["real estate","3D","rendering","architecture","buyer"],
        target_guild_ids=[g_hr, g_len],
        seo_score=92)
    create_content_post(g_hr, "Interior Design Trends 2026",
        content_type="blog",
        slug="interior-design-trends-2026",
        excerpt="From biophilic design to smart home integration — what's shaping interiors this year.",
        body="The world of interior design continues to evolve...",
        url="https://homerender3d.com/blog/interior-design-trends-2026",
        tags=["interior design","trends","2026","smart home"],
        target_guild_ids=[g_lyv, g_len],
        seo_score=78)
    create_content_post(g_3x, "How Decision Graphs Reduce Insurance Claim Complexity",
        content_type="partner_page",
        slug="insurance-claims-decision-graphs",
        excerpt="3xonnel's non-linear reasoning platform helps insurance teams route claims efficiently.",
        body="Insurance claims processing involves dozens of decision points...",
        url="https://3xonnel.com/case-studies/insurance-claims",
        tags=["insurance","workflow","AI","claims","efficiency"],
        target_guild_ids=[g_len],
        seo_score=88)

    # ── Demo Offers (cross-tenant discounts) ──
    create_offer(g_len, "10% Off Homeowners Insurance for Lyv Clients",
        description="Show your Lyv Realty closing documents and receive 10% off your first year of homeowners insurance with Lennox Insurance Group.",
        code="LYVHOME10",
        discount_percent=10,
        target_guild_ids=[g_lyv],
        valid_until=int(time.time())+7776000,
        redemption_url="https://lennoxinsurancegroup.com/redeem/lyvhome10")
    create_offer(g_hr, "Free Room Design Consultation for New Homeowners",
        description="Just closed on a home through Lyv Realty? Get a complimentary 30-minute interior design consultation with HomeRender3D.",
        code="LYVDESIGNFREE",
        discount_cents=15000,
        target_guild_ids=[g_lyv],
        valid_until=int(time.time())+5184000,
        redemption_url="https://homerender3d.com/redeem/lyvdesignfree")
    create_offer(g_3x, "3xonnel Team License — 20% Off for Insurance Partners",
        description="Lennox Insurance Group team members get 20% off 3xonnel Pro workspace licenses.",
        code="LENNOXPRO20",
        discount_percent=20,
        target_guild_ids=[g_len],
        valid_until=int(time.time())+15552000,
        redemption_url="https://3xonnel.com/redeem/lennoxpro20")

    # ── Demo Newsletters (cross-promotion) ──
    create_newsletter(g_len, "[EMOJI] Lennox Monthly: Home Insurance Tips + Lyv Listings",
        body_html="<h2>Protect What Matters</h2><p>This month we cover storm prep for MA homeowners...</p><h3>Featured Properties</h3><p>Check out these new listings from Lyv Realty...</p>",
        body_text="Protect What Matters. This month: storm prep for MA homeowners. Featured listings from Lyv Realty.",
        target_guild_ids=[g_lyv, g_hr],
        status="sent", sent_at=int(time.time())-604800)
    create_newsletter(g_lyv, "[EMOJI] Lyv Weekly: New Listings + Insurance Discount Inside",
        body_html="<h2>Fresh Listings This Week</h2><p>5 new homes in Wakefield and Lynnfield...</p><h3>Partner Offer</h3><p>Lennox Insurance Group is offering 10% off for Lyv clients. Use code LYVHOME10.</p>",
        body_text="Fresh Listings: 5 new homes in Wakefield and Lynnfield. Partner Offer: 10% off insurance with code LYVHOME10.",
        target_guild_ids=[g_len, g_hr],
        status="sent", sent_at=int(time.time())-345600)

    # ── Demo Products (store catalog) ──
    create_product(g_len, "Homeowners Insurance Policy — Annual",
        sku="LIG-HOME-001", description="Comprehensive homeowners insurance for Massachusetts residents. Includes storm, fire, and liability coverage.",
        price_cents=120000, cost_cents=90000, image_url="https://lennoxinsurancegroup.com/assets/home-policy.jpg",
        tags=["insurance","home","annual","MA"], inventory_count=9999)
    create_product(g_len, "Auto Insurance Bundle — 6 Month",
        sku="LIG-AUTO-001", description="Multi-vehicle auto insurance with roadside assistance and accident forgiveness.",
        price_cents=45000, cost_cents=32000, image_url="https://lennoxinsurancegroup.com/assets/auto-bundle.jpg",
        tags=["insurance","auto","bundle"], inventory_count=9999)
    create_product(g_hr, "3D Architectural Rendering — Single Room",
        sku="HR3D-RENDER-1", description="Photorealistic 3D render of one room from blueprints or photos. 48-hour turnaround.",
        price_cents=29900, cost_cents=15000, image_url="https://homerender3d.com/assets/render-single.jpg",
        tags=["3D","render","architecture","interior"], inventory_count=50)
    create_product(g_hr, "Full Property Virtual Tour",
        sku="HR3D-TOUR-1", description="Interactive 360° virtual tour of an entire property. Embed on any listing site.",
        price_cents=79900, cost_cents=40000, image_url="https://homerender3d.com/assets/virtual-tour.jpg",
        tags=["3D","tour","virtual","real estate"], inventory_count=20)
    create_product(g_3x, "3xonnel Pro Workspace — Monthly",
        sku="3X-PRO-001", description="Unlimited decision graphs, team collaboration, and API access for professional teams.",
        price_cents=4900, cost_cents=2000, image_url="https://3xonnel.com/assets/pro-workspace.jpg",
        tags=["SaaS","workflow","AI","team"], inventory_count=9999)
    create_product(g_nix, "Nixstring Pro Account — Annual",
        sku="NX-PRO-001", description="Unlimited zNix deployments, GPU pool access, priority support, and white-label options.",
        price_cents=9900, cost_cents=5000, image_url="https://nixstring.com/assets/pro-account.jpg",
        tags=["SaaS","platform","pro","GPU"], inventory_count=9999)

    seed_taxonomy()
    print("Seeded guild hub:", len(list_guilds()), "guilds,", len(list_links()), "links,", len(list_routing_rules()), "rules,",
          len(list_content_posts()), "posts,", len(list_offers()), "offers,", len(list_newsletters()), "newsletters,",
          len(list_products()), "products,", len(list_taxonomy()), "taxonomy rows.")

if __name__ == "__main__":
    seed_demo()


# ── Clip-to-sell (the bazaar, 2026-08-18) ───────────────────────────────────

def set_finders_fee(product_id, pct):
    _ensure_schema()
    pct = max(0, min(90, int(pct or 0)))
    with _conn() as db:
        db.execute("UPDATE guild_products SET finders_fee_pct=?, updated_at=? WHERE product_id=?",
                   (pct, int(time.time()), product_id))
        db.commit()
    return {"ok": True, "product_id": product_id, "finders_fee_pct": pct}


def clip_product(product_id, clipper_id):
    """Clip a product onto a clipper's store — attribution + fee snapshot."""
    _ensure_schema()
    if not product_id or not clipper_id:
        return {"ok": False, "error": "product_id and clipper_id required"}
    src = get_product(product_id)
    if not src:
        return {"ok": False, "error": "product not found"}
    cid = "clip-" + uuid.uuid4().hex[:10]
    with _conn() as db:
        db.execute("""INSERT INTO product_clips (clip_id, product_id, clipper_id, fee_pct, created_at)
                      VALUES (?,?,?,?,?)
                      ON CONFLICT(product_id, clipper_id) DO UPDATE SET fee_pct=excluded.fee_pct""",
                   (cid, product_id, clipper_id, src.get("finders_fee_pct") or 0, int(time.time())))
        db.commit()
    return {"ok": True, "clip_id": cid, "fee_pct": src.get("finders_fee_pct") or 0}


def list_clips(clipper_id):
    """A clipper's store: their clips joined to the live source products."""
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""SELECT c.clip_id, c.fee_pct, c.created_at AS clipped_at, p.*
                             FROM product_clips c JOIN guild_products p ON p.product_id = c.product_id
                             WHERE c.clipper_id=? AND p.status='active'
                             ORDER BY c.created_at DESC""", (clipper_id,)).fetchall()
        return [dict(r) for r in rows]


def bazaar_feed(guild_id=None, limit=50):
    """Discovery ranked fee × (1 + sales momentum) — never fee alone."""
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        sql = """SELECT p.*, (SELECT count(*) FROM guild_orders o WHERE o.product_id = p.product_id) AS sales
                 FROM guild_products p WHERE p.status='active'"""
        args = []
        if guild_id:
            sql += " AND p.guild_id=?"
            args.append(guild_id)
        sql += " ORDER BY (p.finders_fee_pct * (1 + (SELECT count(*) FROM guild_orders o WHERE o.product_id = p.product_id))) DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in db.execute(sql, args).fetchall()]


def order_split(order_id, clipper_id=None):
    """Compute + record the three-way split (seller / clipper / rail) on an order."""
    _ensure_schema()
    order = get_order(order_id)
    if not order:
        return None
    total = order.get("total_cents") or 0
    rail = order.get("commission_cents") or 0
    clipper_fee = 0
    clip = None
    if clipper_id:
        # cart orders carry items in metadata; the clip lookup uses the first item's product
        pid = order.get("product_id")
        if not pid:
            try:
                meta = json.loads(order.get("metadata_json") or "{}")
                pid = ((meta.get("items") or [{}])[0]).get("product_id")
            except Exception:
                pid = None
        with _conn() as db:
            db.row_factory = sqlite3.Row
            clip = db.execute("SELECT fee_pct FROM product_clips WHERE product_id=? AND clipper_id=?",
                              (pid, clipper_id)).fetchone()
        if clip:
            clipper_fee = int(total * (clip["fee_pct"] or 0) / 100)
    split = {"seller_cents": total - rail - clipper_fee, "clipper_cents": clipper_fee,
             "rail_cents": rail, "clipper_id": clipper_id or ""}
    with _conn() as db:
        db.execute("UPDATE guild_orders SET clipper_id=?, fee_pct_snapshot=?, split_json=?, updated_at=? WHERE order_id=?",
                   (clipper_id or "", clip["fee_pct"] if clipper_id and clip else 0,
                    json.dumps(split), int(time.time()), order_id))
        db.commit()
    return split
