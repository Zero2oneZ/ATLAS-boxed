"""HomeRender3D · ArchViz + Realtor + E-commerce SQLite store

Tables:
- hr3d_render_jobs      — 3D / floorplan / tour / splat pipeline jobs
- hr3d_properties       — realtor-ready listings (linked to renders)
- hr3d_products         — ecommerce catalog (digital assets, prints, models)
- hr3d_cart_items       — session-based cart
- hr3d_orders           — completed checkouts
- hr3d_leads            — realtor contact requests
"""

import sqlite3, json, os, uuid, time

DB_PATH = os.environ.get("HR3D_DB", "/data/Projects/ATLAS/stores/homerender3d.sqlite")

def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    return sqlite3.connect(DB_PATH)

def _ensure_schema():
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS hr3d_render_jobs (
            job_id        TEXT PRIMARY KEY,
            kind          TEXT NOT NULL,   -- archviz | floorplan | virtual_tour | gaussian_splat | video_walkthrough
            property_slug TEXT,
            title         TEXT,
            description   TEXT,
            status        TEXT DEFAULT 'queued', -- queued | processing | done | failed
            dag_ref       TEXT,             -- reference to MEDIA/comfyui_dags/*.json
            input_urls    TEXT,             -- JSON array of source images
            output_urls   TEXT,             -- JSON array of result paths
            preview_url   TEXT,
            resolution    TEXT DEFAULT '1920x1080',
            priority      INTEGER DEFAULT 0,
            error_msg     TEXT,
            created_at    INTEGER,
            updated_at    INTEGER
        );

        CREATE TABLE IF NOT EXISTS hr3d_properties (
            slug          TEXT PRIMARY KEY,
            address       TEXT NOT NULL,
            city          TEXT NOT NULL,
            state         TEXT DEFAULT 'MA',
            zip           TEXT,
            price         INTEGER,
            beds          INTEGER,
            baths         REAL,
            sqft          INTEGER,
            status        TEXT DEFAULT 'active', -- active | pending | sold | off_market
            description   TEXT,
            tags          TEXT,             -- JSON array
            render_job_ids TEXT,            -- JSON array of linked job_ids
            listing_agent TEXT,
            agent_phone   TEXT,
            agent_email   TEXT,
            photos        TEXT,             -- JSON array
            ar_url        TEXT,             -- AR walkthrough link
            created_at    INTEGER,
            updated_at    INTEGER
        );

        CREATE TABLE IF NOT EXISTS hr3d_products (
            sku           TEXT PRIMARY KEY,
            name          TEXT NOT NULL,
            category      TEXT NOT NULL,   -- digital_asset | print | model | service
            description   TEXT,
            price_cents   INTEGER NOT NULL,
            image_url     TEXT,
            preview_urls  TEXT,             -- JSON array
            file_formats  TEXT,             -- JSON array [obj, fbx, gltf, ...]
            tags          TEXT,             -- JSON array
            stock         INTEGER DEFAULT 999,
            status        TEXT DEFAULT 'active',
            created_at    INTEGER
        );

        CREATE TABLE IF NOT EXISTS hr3d_cart_items (
            cart_id       INTEGER PRIMARY KEY AUTOINCREMENT,
            session_key   TEXT NOT NULL,
            sku           TEXT NOT NULL,
            qty           INTEGER DEFAULT 1,
            added_at      INTEGER
        );

        CREATE TABLE IF NOT EXISTS hr3d_orders (
            order_id      TEXT PRIMARY KEY,
            session_key   TEXT NOT NULL,
            items_json    TEXT NOT NULL,    -- [{sku,qty,price_cents}]
            total_cents   INTEGER NOT NULL,
            currency      TEXT DEFAULT 'USD',
            email         TEXT,
            status        TEXT DEFAULT 'pending', -- pending | paid | fulfilled | refunded
            stripe_intent TEXT,
            created_at    INTEGER
        );

        CREATE TABLE IF NOT EXISTS hr3d_leads (
            lead_id       TEXT PRIMARY KEY,
            property_slug TEXT,
            name          TEXT,
            email         TEXT,
            phone         TEXT,
            message       TEXT,
            urgency       TEXT DEFAULT 'normal', -- low | normal | high
            source        TEXT DEFAULT 'website',
            status        TEXT DEFAULT 'new',   -- new | contacted | qualified | converted | lost
            assigned_agent TEXT,
            created_at    INTEGER
        );
        """)
        db.commit()

# ── Render Jobs ──────────────────────────

def create_render_job(kind, title, description="", property_slug=None, dag_ref=None, input_urls=None, resolution="1920x1080", priority=0):
    _ensure_schema()
    now = int(time.time())
    job_id = "hr3d-" + uuid.uuid4().hex[:12]
    with _conn() as db:
        db.execute("""
            INSERT INTO hr3d_render_jobs (job_id, kind, property_slug, title, description, status, dag_ref, input_urls, output_urls, resolution, priority, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (job_id, kind, property_slug, title, description, "queued", dag_ref, json.dumps(input_urls or []), json.dumps([]), resolution, priority, now, now))
        db.commit()
    return job_id

def list_render_jobs(status=None, kind=None, property_slug=None, limit=50, offset=0):
    _ensure_schema()
    clauses, params = [], []
    if status:   clauses.append("status=?");   params.append(status)
    if kind:     clauses.append("kind=?");     params.append(kind)
    if property_slug: clauses.append("property_slug=?"); params.append(property_slug)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"""
            SELECT * FROM hr3d_render_jobs {where} ORDER BY priority DESC, created_at DESC LIMIT ? OFFSET ?
        """, params + [limit, offset]).fetchall()
        return [_rowdict(r) for r in rows]

def update_render_job(job_id, **fields):
    _ensure_schema()
    now = int(time.time())
    allowed = {"status","output_urls","preview_url","error_msg","priority"}
    cols = {k:v for k,v in fields.items() if k in allowed}
    if not cols: return False
    if "output_urls" in cols and isinstance(cols["output_urls"], list):
        cols["output_urls"] = json.dumps(cols["output_urls"])
    sets = ", ".join([f"{k}=?" for k in cols]) + ", updated_at=?"
    vals = list(cols.values()) + [now, job_id]
    with _conn() as db:
        db.execute(f"UPDATE hr3d_render_jobs SET {sets} WHERE job_id=?", vals)
        db.commit()
    return True

# ── Properties (Realtor) ───────────────────

def upsert_property(slug, address, city, **kwargs):
    _ensure_schema()
    now = int(time.time())
    defaults = dict(state="MA", zip=None, price=0, beds=0, baths=0, sqft=0, status="active",
                    description="", tags="[]", render_job_ids="[]", listing_agent="", agent_phone="", agent_email="", photos="[]", ar_url="", updated_at=now, created_at=now)
    defaults.update(kwargs)
    # merge json fields
    for jf in ("tags","render_job_ids","photos"):
        if isinstance(defaults.get(jf), list):
            defaults[jf] = json.dumps(defaults[jf])
    keys = ["slug","address","city"] + list(defaults.keys())
    cols = ", ".join(keys)
    placeholders = ", ".join(["?"]*len(keys))
    vals = [slug, address, city] + [defaults[k] for k in keys[3:]]
    with _conn() as db:
        db.execute(f"""
            INSERT INTO hr3d_properties ({cols}) VALUES ({placeholders})
            ON CONFLICT(slug) DO UPDATE SET
                address=excluded.address, city=excluded.city, state=excluded.state, zip=excluded.zip,
                price=excluded.price, beds=excluded.beds, baths=excluded.baths, sqft=excluded.sqft,
                status=excluded.status, description=excluded.description, tags=excluded.tags,
                render_job_ids=excluded.render_job_ids, listing_agent=excluded.listing_agent,
                agent_phone=excluded.agent_phone, agent_email=excluded.agent_email,
                photos=excluded.photos, ar_url=excluded.ar_url, updated_at=excluded.updated_at
        """, vals)
        db.commit()

def list_properties(q=None, city=None, status="active", min_price=None, max_price=None, beds=None, limit=50, offset=0):
    _ensure_schema()
    clauses, params = ["status=?"], [status]
    if q:       clauses.append("(address LIKE ? OR city LIKE ? OR description LIKE ?)"); params += [f"%{q}%"]*3
    if city:    clauses.append("city=?"); params.append(city)
    if min_price: clauses.append("price>=?"); params.append(min_price)
    if max_price: clauses.append("price<=?"); params.append(max_price)
    if beds:    clauses.append("beds>=?"); params.append(beds)
    where = "WHERE " + " AND ".join(clauses)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"""
            SELECT * FROM hr3d_properties {where} ORDER BY price DESC LIMIT ? OFFSET ?
        """, params + [limit, offset]).fetchall()
        return [_rowdict(r) for r in rows]

def get_property(slug):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM hr3d_properties WHERE slug=?", (slug,)).fetchone()
        return _rowdict(r) if r else None

# ── Products (E-commerce) ──────────────────

def upsert_product(sku, name, category, price_cents, **kwargs):
    _ensure_schema()
    now = int(time.time())
    defaults = dict(description="", image_url="", preview_urls="[]", file_formats="[]", tags="[]", stock=999, status="active", created_at=now)
    defaults.update(kwargs)
    for jf in ("preview_urls","file_formats","tags"):
        if isinstance(defaults.get(jf), list):
            defaults[jf] = json.dumps(defaults[jf])
    keys = ["sku","name","category","price_cents"] + list(defaults.keys())
    cols = ", ".join(keys)
    placeholders = ", ".join(["?"]*len(keys))
    vals = [sku, name, category, price_cents] + [defaults[k] for k in keys[4:]]
    with _conn() as db:
        db.execute(f"""
            INSERT INTO hr3d_products ({cols}) VALUES ({placeholders})
            ON CONFLICT(sku) DO UPDATE SET
                name=excluded.name, category=excluded.category, price_cents=excluded.price_cents,
                description=excluded.description, image_url=excluded.image_url,
                preview_urls=excluded.preview_urls, file_formats=excluded.file_formats,
                tags=excluded.tags, stock=excluded.stock, status=excluded.status
        """, vals)
        db.commit()

def list_products(category=None, q=None, status="active", limit=50, offset=0):
    _ensure_schema()
    clauses, params = ["status=?"], [status]
    if category: clauses.append("category=?"); params.append(category)
    if q:        clauses.append("(name LIKE ? OR description LIKE ? OR tags LIKE ?)"); params += [f"%{q}%"]*3
    where = "WHERE " + " AND ".join(clauses)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM hr3d_products {where} ORDER BY created_at DESC LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
        return [_rowdict(r) for r in rows]

# ── Cart / Orders ──────────────────────────

def add_cart_item(session_key, sku, qty=1):
    _ensure_schema()
    now = int(time.time())
    with _conn() as db:
        db.execute("INSERT INTO hr3d_cart_items (session_key, sku, qty, added_at) VALUES (?,?,?,?)", (session_key, sku, qty, now))
        db.commit()

def get_cart(session_key):
    _ensure_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""
            SELECT c.*, p.name, p.price_cents, p.image_url FROM hr3d_cart_items c
            JOIN hr3d_products p ON c.sku=p.sku WHERE c.session_key=? ORDER BY c.added_at DESC
        """, (session_key,)).fetchall()
        items = [_rowdict(r) for r in rows]
        total = sum(i["price_cents"]*i["qty"] for i in items)
        return {"items": items, "total_cents": total}

def clear_cart(session_key):
    _ensure_schema()
    with _conn() as db:
        db.execute("DELETE FROM hr3d_cart_items WHERE session_key=?", (session_key,))
        db.commit()

def create_order(session_key, email, items_json, total_cents):
    _ensure_schema()
    now = int(time.time())
    oid = "hr3d-ord-" + uuid.uuid4().hex[:10]
    with _conn() as db:
        db.execute("""
            INSERT INTO hr3d_orders (order_id, session_key, items_json, total_cents, email, status, created_at)
            VALUES (?,?,?,?,?,?,?)
        """, (oid, session_key, json.dumps(items_json), total_cents, email, "pending", now))
        db.commit()
    return oid

# ── Leads ──────────────────────────────────

def create_lead(property_slug=None, name="", email="", phone="", message="", urgency="normal", source="website", assigned_agent=""):
    _ensure_schema()
    now = int(time.time())
    lid = "hr3d-lead-" + uuid.uuid4().hex[:10]
    with _conn() as db:
        db.execute("""
            INSERT INTO hr3d_leads (lead_id, property_slug, name, email, phone, message, urgency, source, status, assigned_agent, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, (lid, property_slug, name, email, phone, message, urgency, source, "new", assigned_agent, now))
        db.commit()
    return lid

def list_leads(status=None, assigned_agent=None, limit=50, offset=0):
    _ensure_schema()
    clauses, params = [], []
    if status:   clauses.append("status=?"); params.append(status)
    if assigned_agent: clauses.append("assigned_agent=?"); params.append(assigned_agent)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM hr3d_leads {where} ORDER BY created_at DESC LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
        return [_rowdict(r) for r in rows]

# ── Utilities ──────────────────────────────

def _rowdict(r):
    d = dict(r)
    for k in ("input_urls","output_urls","preview_urls","file_formats","tags","photos","render_job_ids","items_json","room_json","furniture_json","items","layout_json","style_tags"):
        if k in d and isinstance(d[k], str):
            try: d[k] = json.loads(d[k])
            except Exception: pass
    return d


# ── Interior Design: Templates, Furnishings, Room Designs ───────────

def _ensure_design_schema():
    _ensure_schema()
    with _conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS hr3d_templates (
            template_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            room_type TEXT NOT NULL,  -- living_room | bedroom | kitchen | bathroom | office | dining
            description TEXT,
            style_tags TEXT,          -- JSON array ["modern", "minimalist", "cozy"]
            thumbnail_url TEXT,
            layout_json TEXT,         -- JSON {walls:[], windows:[], doors:[]}
            default_furniture TEXT,   -- JSON array of sku references
            source_property_slug TEXT,
            status TEXT DEFAULT 'active',
            created_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_hr3d_templates_room ON hr3d_templates(room_type);

        CREATE TABLE IF NOT EXISTS hr3d_furnishings (
            furn_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,   -- sofa | table | chair | bed | lamp | rug | art | shelf | cabinet
            room_types TEXT,          -- JSON array of compatible room types
            dimensions TEXT,          -- JSON {w:cm, h:cm, d:cm}
            colors TEXT,              -- JSON array
            style_tags TEXT,          -- JSON array
            price_cents INTEGER DEFAULT 0,
            model_url TEXT,           -- 3D model path
            image_url TEXT,
            ar_compatible INTEGER DEFAULT 0,
            status TEXT DEFAULT 'active',
            created_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_hr3d_furn_cat ON hr3d_furnishings(category);

        CREATE TABLE IF NOT EXISTS hr3d_room_designs (
            design_id TEXT PRIMARY KEY,
            user_email TEXT,
            room_type TEXT,
            template_id TEXT,
            title TEXT,
            description TEXT,
            layout_json TEXT,         -- JSON {walls, items: [{furn_id, x, y, rotation, scale}]}
            furniture_json TEXT,      -- JSON array of placed items
            render_job_ids TEXT,      -- JSON array
            status TEXT DEFAULT 'draft',  -- draft | published | archived
            created_at INTEGER,
            updated_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_hr3d_designs_user ON hr3d_room_designs(user_email);
        """)
        db.commit()


def upsert_template(template_id, name, room_type, **kwargs):
    _ensure_design_schema()
    now = int(time.time())
    defaults = dict(description="", style_tags="[]", thumbnail_url="", layout_json="{}", default_furniture="[]", source_property_slug="", status="active", created_at=now)
    defaults.update(kwargs)
    for jf in ("style_tags","default_furniture"):
        if isinstance(defaults.get(jf), list): defaults[jf] = json.dumps(defaults[jf])
    if isinstance(defaults.get("layout_json"), dict): defaults["layout_json"] = json.dumps(defaults["layout_json"])
    keys = ["template_id","name","room_type"] + list(defaults.keys())
    vals = [template_id, name, room_type] + [defaults[k] for k in keys[3:]]
    with _conn() as db:
        db.execute(f"""
            INSERT INTO hr3d_templates ({','.join(keys)}) VALUES ({','.join(['?']*len(keys))})
            ON CONFLICT(template_id) DO UPDATE SET
                name=excluded.name, room_type=excluded.room_type, description=excluded.description,
                style_tags=excluded.style_tags, thumbnail_url=excluded.thumbnail_url,
                layout_json=excluded.layout_json, default_furniture=excluded.default_furniture,
                source_property_slug=excluded.source_property_slug, status=excluded.status
        """, vals)
        db.commit()

def list_templates(room_type=None, q=None, limit=50, offset=0):
    _ensure_design_schema()
    clauses, params = ["status='active'"], []
    if room_type: clauses.append("room_type=?"); params.append(room_type)
    if q:         clauses.append("(name LIKE ? OR description LIKE ?)"); params += [f"%{q}%"]*2
    where = "WHERE " + " AND ".join(clauses)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM hr3d_templates {where} ORDER BY created_at DESC LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
        return [_rowdict(r) for r in rows]


def upsert_furnishing(furn_id, name, category, **kwargs):
    _ensure_design_schema()
    now = int(time.time())
    defaults = dict(room_types="[]", dimensions="{}", colors="[]", style_tags="[]", price_cents=0, model_url="", image_url="", ar_compatible=0, status="active", created_at=now)
    defaults.update(kwargs)
    for jf in ("room_types","colors","style_tags"):
        if isinstance(defaults.get(jf), list): defaults[jf] = json.dumps(defaults[jf])
    if isinstance(defaults.get("dimensions"), dict): defaults["dimensions"] = json.dumps(defaults["dimensions"])
    keys = ["furn_id","name","category"] + list(defaults.keys())
    vals = [furn_id, name, category] + [defaults[k] for k in keys[3:]]
    with _conn() as db:
        db.execute(f"""
            INSERT INTO hr3d_furnishings ({','.join(keys)}) VALUES ({','.join(['?']*len(keys))})
            ON CONFLICT(furn_id) DO UPDATE SET
                name=excluded.name, category=excluded.category, room_types=excluded.room_types,
                dimensions=excluded.dimensions, colors=excluded.colors, style_tags=excluded.style_tags,
                price_cents=excluded.price_cents, model_url=excluded.model_url, image_url=excluded.image_url,
                ar_compatible=excluded.ar_compatible, status=excluded.status
        """, vals)
        db.commit()

def list_furnishings(category=None, room_type=None, q=None, limit=50, offset=0):
    _ensure_design_schema()
    clauses, params = ["status='active'"], []
    if category:  clauses.append("category=?"); params.append(category)
    if room_type: clauses.append("room_types LIKE ?"); params.append(f'%"{room_type}"%')
    if q:         clauses.append("(name LIKE ? OR description LIKE ?)"); params += [f"%{q}%"]*2
    where = "WHERE " + " AND ".join(clauses)
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM hr3d_furnishings {where} ORDER BY created_at DESC LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
        return [_rowdict(r) for r in rows]


def create_room_design(user_email, room_type, title, template_id=None, **kwargs):
    _ensure_design_schema()
    now = int(time.time())
    did = "hr3d-des-" + uuid.uuid4().hex[:10]
    defaults = dict(description="", layout_json="{}", furniture_json="[]", render_job_ids="[]", status="draft", updated_at=now, created_at=now)
    defaults.update(kwargs)
    for jf in ("render_job_ids",):
        if isinstance(defaults.get(jf), list): defaults[jf] = json.dumps(defaults[jf])
    keys = ["design_id","user_email","room_type","template_id","title"] + list(defaults.keys())
    vals = [did, user_email, room_type, template_id or "", title] + [defaults[k] for k in keys[5:]]
    with _conn() as db:
        db.execute(f"INSERT INTO hr3d_room_designs ({','.join(keys)}) VALUES ({','.join(['?']*len(keys))})", vals)
        db.commit()
    return did

def list_room_designs(user_email=None, room_type=None, status=None, limit=50, offset=0):
    _ensure_design_schema()
    clauses, params = [], []
    if user_email: clauses.append("user_email=?"); params.append(user_email)
    if room_type:  clauses.append("room_type=?"); params.append(room_type)
    if status:     clauses.append("status=?"); params.append(status)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with _conn() as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"SELECT * FROM hr3d_room_designs {where} ORDER BY updated_at DESC LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
        return [_rowdict(r) for r in rows]

def get_room_design(design_id):
    _ensure_design_schema()
    with _conn() as db:
        db.row_factory = sqlite3.Row
        r = db.execute("SELECT * FROM hr3d_room_designs WHERE design_id=?", (design_id,)).fetchone()
        return _rowdict(r) if r else None

def update_room_design(design_id, **fields):
    _ensure_design_schema()
    allowed = {"title","description","layout_json","furniture_json","status"}
    cols = {k:v for k,v in fields.items() if k in allowed}
    if not cols: return False
    cols["updated_at"] = int(time.time())
    sets = ", ".join([f"{k}=?" for k in cols])
    vals = list(cols.values()) + [design_id]
    with _conn() as db:
        db.execute(f"UPDATE hr3d_room_designs SET {sets} WHERE design_id=?", vals)
        db.commit()
    return True

def seed_demo():
    _ensure_schema()
    # Properties
    for i, addr in enumerate([
        ("24 Maple St, Wakefield, MA","Wakefield",749000,4,2.5,2100),
        ("8 Lakeview Rd, Wakefield, MA","Wakefield",925000,5,3,2800),
        ("101 Beacon St, Boston, MA","Boston",2100000,3,2,1650),
        ("445 Ocean Ave, Revere, MA","Revere",589000,3,1.5,1400),
        ("77 Harvard St, Cambridge, MA","Cambridge",1750000,4,2,1900),
    ], start=1):
        slug = f"prop-{i:03d}"
        upsert_property(slug, addr[0], addr[1], price=addr[2], beds=addr[3], baths=addr[4], sqft=addr[5],
                        state="MA", zip="0"+str(1800+i), status="active",
                        description=f"Beautiful {addr[3]}BR/{addr[4]}BA in {addr[1]}. Ready for 3D render visualization.",
                        tags=["family","modern","render-ready"],
                        photos=[f"/media/pool/{slug}_01.jpg","/media/pool/{slug}_02.jpg"],
                        listing_agent="Thomas Lee", agent_phone="617-555-0199", agent_email="thomas@homerender3d.com")
    # Products
    upsert_product("model-001", "Modern Loft Interior 3D Model", "digital_asset", 4900,
                   description="High-poly modern loft interior. OBJ + FBX + glTF.",
                   image_url="/media/pool/product_loft.jpg", file_formats=["obj","fbx","gltf"], tags=["interior","loft"])
    upsert_product("model-002", "Suburban Family Home 3D Model", "digital_asset", 6900,
                   description="Complete suburban home exterior + interior. Ready for Unreal/Unity.",
                   image_url="/media/pool/product_suburban.jpg", file_formats=["obj","fbx","gltf","blend"], tags=["exterior","family"])
    upsert_product("print-001", "Architectural Art Print — Glass House", "print", 2900,
                   description="12x18\" museum-quality print on archival paper.",
                   image_url="/media/pool/product_print_glass.jpg", tags=["print","modernism"])
    upsert_product("svc-001", "Custom 3D Render (1 scene)", "service", 14900,
                   description="Professional photorealistic render. 48hr turnaround.",
                   image_url="/media/pool/product_svc_render.jpg", tags=["service","render"])
    # Templates
    upsert_template("tmpl-living-001", "Modern Open Living Room", "living_room",
                    description="Open-concept living room with large windows and neutral palette.",
                    style_tags=["modern","minimalist","bright"],
                    thumbnail_url="/media/pool/tmpl_living_001.jpg",
                    layout_json={"walls":[{"x":0,"y":0,"w":600,"h":400}],"windows":[{"x":100,"y":0,"w":200,"h":20}]},
                    default_furniture=["furn-sofa-001","furn-lamp-001"])
    upsert_template("tmpl-bedroom-001", "Cozy Master Bedroom", "bedroom",
                    description="Warm wood tones, king bed, reading nook.",
                    style_tags=["cozy","scandinavian","warm"],
                    thumbnail_url="/media/pool/tmpl_bedroom_001.jpg",
                    layout_json={"walls":[{"x":0,"y":0,"w":500,"h":500}]},
                    default_furniture=["furn-bed-001","furn-lamp-001"])
    upsert_template("tmpl-kitchen-001", "Chef's Kitchen", "kitchen",
                    description="Professional-grade appliances, island, pendant lighting.",
                    style_tags=["modern","industrial","chef"],
                    thumbnail_url="/media/pool/tmpl_kitchen_001.jpg",
                    layout_json={"walls":[{"x":0,"y":0,"w":400,"h":600}]},
                    default_furniture=["furn-table-001","furn-chair-001"])
    # Furnishings
    upsert_furnishing("furn-sofa-001", "Linen Sectional Sofa", "sofa",
                      room_types=["living_room","office"], dimensions={"w":280,"h":80,"d":160},
                      colors=["oatmeal","charcoal","sage"], style_tags=["modern","minimalist"],
                      price_cents=129900, image_url="/media/pool/furn_sofa_001.jpg", ar_compatible=1)
    upsert_furnishing("furn-bed-001", "Platform Bed Frame", "bed",
                      room_types=["bedroom"], dimensions={"w":200,"h":35,"d":210},
                      colors=["walnut","white","black"], style_tags=["scandinavian","modern"],
                      price_cents=59900, image_url="/media/pool/furn_bed_001.jpg", ar_compatible=1)
    upsert_furnishing("furn-table-001", "Oak Dining Table", "table",
                      room_types=["kitchen","dining"], dimensions={"w":180,"h":75,"d":90},
                      colors=["oak","walnut"], style_tags=["rustic","modern"],
                      price_cents=89900, image_url="/media/pool/furn_table_001.jpg", ar_compatible=1)
    upsert_furnishing("furn-chair-001", "Eames-style Chair", "chair",
                      room_types=["kitchen","dining","office"], dimensions={"w":55,"h":82,"d":55},
                      colors=["black","white","tan"], style_tags=["mid-century","classic"],
                      price_cents=24900, image_url="/media/pool/furn_chair_001.jpg", ar_compatible=1)
    upsert_furnishing("furn-lamp-001", "Arc Floor Lamp", "lamp",
                      room_types=["living_room","bedroom","office"], dimensions={"w":40,"h":180,"d":40},
                      colors=["brass","black"], style_tags=["modern","statement"],
                      price_cents=18900, image_url="/media/pool/furn_lamp_001.jpg", ar_compatible=0)

if __name__ == "__main__":
    seed_demo()
    print("Seeded", len(list_properties()), "properties and", len(list_products()), "products and", len(list_templates()), "templates and", len(list_furnishings()), "furnishings.")
