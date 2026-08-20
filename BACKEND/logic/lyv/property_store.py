"""property_store.py — SQLite-backed property / listing / media / lead / capture store.

Tables:
  lyv_properties          listing records
  lyv_property_media      photos, thumbs, glb, usdz, splat, video
  lyv_leads               inbound leads
  lyv_capture_jobs        3D capture/render jobs
  lyv_assessor_parcels    MassGIS-style parcel intelligence (R0 crystal)
  lyv_towns               MA municipality registry
  lyv_blueprints          floor plans / blueprints linked to a property
  lyv_insurance_canary    home-insurance cross-sell signals from listing price/query
"""
from __future__ import annotations

import datetime
import json
import sqlite3
from pathlib import Path
from typing import Any

ATLAS = Path("/data/Projects/ATLAS")
DB_DIR = ATLAS / "stores"
DB_PATH = DB_DIR / "lyv.sqlite"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conn(row_factory: bool = True) -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=15)
    if row_factory:
        c.row_factory = sqlite3.Row
    return c


def _column_exists(c: sqlite3.Connection, table: str, column: str) -> bool:
    try:
        c.execute(f"SELECT {column} FROM {table} LIMIT 0")
        return True
    except sqlite3.OperationalError:
        return False


def init_schema():
    """Idempotent schema creation."""
    c = _conn(row_factory=False)
    # Migrate older lyv_properties that lack loc_id
    if not _column_exists(c, "lyv_properties", "loc_id"):
        c.execute("ALTER TABLE lyv_properties ADD COLUMN loc_id TEXT")
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS lyv_properties (
            slug TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT,
            address TEXT,
            city TEXT,
            state TEXT,
            zip TEXT,
            price INTEGER,
            beds INTEGER,
            baths REAL,
            sqft INTEGER,
            lot_size TEXT,
            year_built INTEGER,
            property_type TEXT,
            status TEXT DEFAULT 'draft',
            agent_email TEXT,
            agent_name TEXT,
            featured INTEGER DEFAULT 0,
            lat REAL,
            lon REAL,
            loc_id TEXT,                          -- canonical assessor LOC_ID join key
            created_at TEXT,
            updated_at TEXT,
            FOREIGN KEY (loc_id) REFERENCES lyv_assessor_parcels(loc_id) ON DELETE SET NULL
        );
        CREATE INDEX IF NOT EXISTS idx_lyv_props_city ON lyv_properties(city);
        CREATE INDEX IF NOT EXISTS idx_lyv_props_status ON lyv_properties(status);
        CREATE INDEX IF NOT EXISTS idx_lyv_props_featured ON lyv_properties(featured);
        CREATE INDEX IF NOT EXISTS idx_lyv_props_loc_id ON lyv_properties(loc_id);

        CREATE TABLE IF NOT EXISTS lyv_property_media (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT NOT NULL,
            kind TEXT,
            url TEXT,
            cid TEXT,
            caption TEXT,
            sort_order INTEGER DEFAULT 0,
            created_at TEXT,
            FOREIGN KEY (slug) REFERENCES lyv_properties(slug) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_lyv_media_slug ON lyv_property_media(slug);

        CREATE TABLE IF NOT EXISTS lyv_leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT,
            name TEXT,
            email TEXT,
            phone TEXT,
            message TEXT,
            source TEXT,
            status TEXT DEFAULT 'new',
            created_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_lyv_leads_slug ON lyv_leads(slug);
        CREATE INDEX IF NOT EXISTS idx_lyv_leads_status ON lyv_leads(status);

        CREATE TABLE IF NOT EXISTS lyv_capture_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT,
            status TEXT DEFAULT 'queued',
            input_paths TEXT,
            output_media TEXT,
            recipe_cid TEXT,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_lyv_jobs_slug ON lyv_capture_jobs(slug);
        CREATE INDEX IF NOT EXISTS idx_lyv_jobs_status ON lyv_capture_jobs(status);

        -- Assessor / parcel intelligence (R0 crystal seed)
        CREATE TABLE IF NOT EXISTS lyv_towns (
            muni_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            county TEXT,
            state TEXT DEFAULT 'MA',
            fips_code TEXT,
            assessor_url TEXT,
            data_status TEXT DEFAULT 'pending',
            parcel_count INTEGER DEFAULT 0,
            created_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_lyv_towns_state ON lyv_towns(state);
        CREATE INDEX IF NOT EXISTS idx_lyv_towns_county ON lyv_towns(county);

        CREATE TABLE IF NOT EXISTS lyv_assessor_parcels (
            loc_id TEXT PRIMARY KEY,              -- MassGIS LOC_ID (state-unique)
            muni_id TEXT,
            prop_id TEXT,
            map_no TEXT,
            lot_no TEXT,
            site_addr TEXT,
            site_city TEXT,
            site_state TEXT DEFAULT 'MA',
            site_zip TEXT,
            lot_size_acres REAL,
            lot_size_sqft REAL,
            centroid_lat REAL,
            centroid_lng REAL,
            use_code TEXT,
            use_desc TEXT,
            zoning TEXT,
            is_residential INTEGER DEFAULT 1,
            bldg_type TEXT,
            stories REAL,
            total_rooms INTEGER,
            bedrooms INTEGER,
            full_baths INTEGER,
            half_baths INTEGER,
            total_sqft INTEGER,
            above_grade_sqft INTEGER,
            basement_sqft INTEGER,
            basement_type TEXT,
            garage_type TEXT,
            garage_spaces INTEGER,
            year_built INTEGER,
            year_renovated INTEGER,
            exterior_wall TEXT,
            roof_type TEXT,
            roof_material TEXT,
            heat_type TEXT,
            heat_fuel TEXT,
            ac_type TEXT,
            foundation_type TEXT,
            condition TEXT,
            grade TEXT,
            land_value INTEGER,
            bldg_value INTEGER,
            total_value INTEGER,
            fy_year INTEGER,
            last_sale_date TEXT,
            last_sale_price INTEGER,
            raw_attrs TEXT DEFAULT '{}',
            created_at TEXT,
            updated_at TEXT,
            FOREIGN KEY (muni_id) REFERENCES lyv_towns(muni_id) ON DELETE SET NULL
        );
        CREATE INDEX IF NOT EXISTS idx_lyv_parcels_muni ON lyv_assessor_parcels(muni_id);
        CREATE INDEX IF NOT EXISTS idx_lyv_parcels_zip ON lyv_assessor_parcels(site_zip);
        CREATE INDEX IF NOT EXISTS idx_lyv_parcels_city ON lyv_assessor_parcels(site_city);
        CREATE INDEX IF NOT EXISTS idx_lyv_parcels_geo ON lyv_assessor_parcels(centroid_lat, centroid_lng);
        CREATE INDEX IF NOT EXISTS idx_lyv_parcels_use ON lyv_assessor_parcels(use_code, is_residential);

        -- Blueprint / floor plan records linked to a property slug
        CREATE TABLE IF NOT EXISTS lyv_blueprints (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT NOT NULL,
            name TEXT,
            kind TEXT DEFAULT 'floor_plan',       -- floor_plan | site_plan | elevation | section
            source TEXT DEFAULT 'manual',         -- manual | assessor_predict | scan | upload
            room_layout TEXT DEFAULT '{}',        -- JSON {rooms:[], adjacencies:[], total_sqft}
            svg_url TEXT,
            pdf_url TEXT,
            image_url TEXT,
            cid TEXT,
            confidence REAL DEFAULT 0,
            validated INTEGER DEFAULT 0,
            notes TEXT,
            created_at TEXT,
            updated_at TEXT,
            FOREIGN KEY (slug) REFERENCES lyv_properties(slug) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_lyv_blueprints_slug ON lyv_blueprints(slug);
        CREATE INDEX IF NOT EXISTS idx_lyv_blueprints_kind ON lyv_blueprints(kind);

        -- Insurance canary signals: listing price + query context → cross-sell offer
        CREATE TABLE IF NOT EXISTS lyv_insurance_canary (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT,                            -- property slug if known
            query TEXT,                           -- search query that triggered the canary
            listing_price INTEGER,                -- price that triggered the canary
            replacement_cost INTEGER,             -- estimated rebuild cost
            premium_estimate REAL,                -- estimated annual premium
            discount_pct REAL DEFAULT 0,          -- account-owner discount percentage
            carrier TEXT,                         -- carrier code (lennox, etc.)
            policy_type TEXT DEFAULT 'ho3',       -- ho3 | ho5 | condo | landlord
            status TEXT DEFAULT 'pending',        -- pending | offered | bound | declined
            account_owner_email TEXT,             -- who owns the account seeing the offer
            offer_payload TEXT DEFAULT '{}',      -- JSON with coverage limits / deductible options
            expires_at TEXT,
            created_at TEXT,
            updated_at TEXT,
            FOREIGN KEY (slug) REFERENCES lyv_properties(slug) ON DELETE SET NULL
        );
        CREATE INDEX IF NOT EXISTS idx_lyv_canary_slug ON lyv_insurance_canary(slug);
        CREATE INDEX IF NOT EXISTS idx_lyv_canary_status ON lyv_insurance_canary(status);
        CREATE INDEX IF NOT EXISTS idx_lyv_canary_owner ON lyv_insurance_canary(account_owner_email);
        """
    )
    c.commit()
    c.close()


def row_to_dict(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in row.keys()}


# ── properties ─────────────────────────────────────────────────────────

def create_property(data: dict) -> dict:
    init_schema()
    c = _conn()
    now = _now()
    required = {"slug", "title"}
    missing = required - set(data.keys())
    if missing:
        return {"ok": False, "error": f"missing: {sorted(missing)}"}

    try:
        c.execute(
            """
            INSERT INTO lyv_properties
            (slug, title, description, address, city, state, zip, price, beds, baths,
             sqft, lot_size, year_built, property_type, status, agent_email, agent_name,
             featured, lat, lon, loc_id, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                data["slug"], data["title"], data.get("description"), data.get("address"),
                data.get("city"), data.get("state"), data.get("zip"), data.get("price"),
                data.get("beds"), data.get("baths"), data.get("sqft"), data.get("lot_size"),
                data.get("year_built"), data.get("property_type", "house"),
                data.get("status", "draft"), data.get("agent_email"), data.get("agent_name"),
                1 if data.get("featured") else 0, data.get("lat"), data.get("lon"),
                data.get("loc_id"), now, now,
            ),
        )
        c.commit()
        return {"ok": True, "slug": data["slug"]}
    except sqlite3.IntegrityError as e:
        return {"ok": False, "error": f"duplicate slug: {e}"}
    finally:
        c.close()


def update_property(slug: str, data: dict) -> dict:
    init_schema()
    c = _conn()
    allowed = {
        "title", "description", "address", "city", "state", "zip", "price", "beds",
        "baths", "sqft", "lot_size", "year_built", "property_type", "status",
        "agent_email", "agent_name", "featured", "lat", "lon", "loc_id",
    }
    updates = {k: v for k, v in data.items() if k in allowed}
    if not updates:
        c.close()
        return {"ok": False, "error": "no updatable fields"}
    if "featured" in updates:
        updates["featured"] = 1 if updates["featured"] else 0
    updates["updated_at"] = _now()
    cols = ", ".join(f"{k}=?" for k in updates.keys())
    vals = list(updates.values()) + [slug]
    c.execute(f"UPDATE lyv_properties SET {cols} WHERE slug=?", vals)
    c.commit()
    changed = c.total_changes
    c.close()
    return {"ok": True, "updated": changed}


def get_property(slug: str) -> dict | None:
    init_schema()
    c = _conn()
    row = c.execute("SELECT * FROM lyv_properties WHERE slug=?", (slug,)).fetchone()
    if not row:
        c.close()
        return None
    media = [row_to_dict(r) for r in c.execute("SELECT * FROM lyv_property_media WHERE slug=? ORDER BY sort_order, id", (slug,))]
    blueprints = [row_to_dict(r) for r in c.execute("SELECT * FROM lyv_blueprints WHERE slug=? ORDER BY created_at", (slug,))]
    for bp in blueprints:
        bp["room_layout"] = json.loads(bp.get("room_layout") or "{}")
    c.close()
    prop = row_to_dict(row)
    prop["media"] = media
    prop["blueprints"] = blueprints
    prop["assessor_parcel"] = get_assessor_parcel(prop.get("loc_id")) if prop.get("loc_id") else None
    return prop


def delete_property(slug: str) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    c.execute("DELETE FROM lyv_properties WHERE slug=?", (slug,))
    c.commit()
    changed = c.total_changes
    c.close()
    return {"ok": True, "deleted": changed}


def search_properties(filters: dict) -> list[dict]:
    init_schema()
    c = _conn()
    q = "SELECT * FROM lyv_properties WHERE 1=1"
    vals = []
    if filters.get("q"):
        q += " AND (title LIKE ? OR description LIKE ? OR address LIKE ? OR city LIKE ?)"
        like = f"%{filters['q']}%"
        vals.extend([like, like, like, like])
    if filters.get("city"):
        q += " AND city = ?"
        vals.append(filters["city"])
    if filters.get("status"):
        q += " AND status = ?"
        vals.append(filters["status"])
    if filters.get("min_price"):
        q += " AND price >= ?"
        vals.append(int(filters["min_price"]))
    if filters.get("max_price"):
        q += " AND price <= ?"
        vals.append(int(filters["max_price"]))
    if filters.get("beds"):
        q += " AND beds >= ?"
        vals.append(int(filters["beds"]))
    if filters.get("baths"):
        q += " AND baths >= ?"
        vals.append(float(filters["baths"]))
    if filters.get("featured"):
        q += " AND featured = 1"
    if filters.get("property_type"):
        q += " AND property_type = ?"
        vals.append(filters["property_type"])
    if filters.get("loc_id"):
        q += " AND loc_id = ?"
        vals.append(filters["loc_id"])

    sort = filters.get("sort", "updated_at")
    order = "DESC" if filters.get("order", "desc").lower() == "desc" else "ASC"
    allowed_sort = {"price", "beds", "baths", "sqft", "created_at", "updated_at", "title"}
    if sort not in allowed_sort:
        sort = "updated_at"
    q += f" ORDER BY {sort} {order}"

    limit = min(int(filters.get("limit", 20)), 100)
    offset = max(int(filters.get("offset", 0)), 0)
    q += " LIMIT ? OFFSET ?"
    vals.extend([limit, offset])

    rows = c.execute(q, vals).fetchall()
    out = [row_to_dict(r) for r in rows]
    c.close()
    return out


def list_facets() -> dict:
    init_schema()
    c = _conn()
    cities = [r[0] for r in c.execute("SELECT DISTINCT city FROM lyv_properties WHERE city IS NOT NULL ORDER BY city")]
    types = [r[0] for r in c.execute("SELECT DISTINCT property_type FROM lyv_properties WHERE property_type IS NOT NULL ORDER BY property_type")]
    price = c.execute("SELECT MIN(price), MAX(price) FROM lyv_properties").fetchone()
    counts = {
        "total": c.execute("SELECT COUNT(*) FROM lyv_properties").fetchone()[0],
        "active": c.execute("SELECT COUNT(*) FROM lyv_properties WHERE status='active'").fetchone()[0],
    }
    c.close()
    return {"cities": cities, "property_types": types, "price_min": price[0], "price_max": price[1], "counts": counts}


# ── media ──────────────────────────────────────────────────────────────

def add_media(slug: str, media: dict) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    rowid = c.execute(
        "INSERT INTO lyv_property_media (slug, kind, url, cid, caption, sort_order, created_at) VALUES (?,?,?,?,?,?,?) RETURNING id",
        (slug, media.get("kind", "photo"), media.get("url"), media.get("cid"), media.get("caption"), media.get("sort_order", 0), _now()),
    ).fetchone()[0]
    c.commit()
    c.close()
    return {"ok": True, "media_id": rowid}


def list_media(slug: str) -> list[dict]:
    init_schema()
    c = _conn()
    rows = c.execute("SELECT * FROM lyv_property_media WHERE slug=? ORDER BY sort_order, id", (slug,)).fetchall()
    out = [row_to_dict(r) for r in rows]
    c.close()
    return out


def delete_media(media_id: int) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    c.execute("DELETE FROM lyv_property_media WHERE id=?", (media_id,))
    c.commit()
    c.close()
    return {"ok": True}


# ── leads ────────────────────────────────────────────────────────────────

def create_lead(data: dict) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    rowid = c.execute(
        "INSERT INTO lyv_leads (slug, name, email, phone, message, source, status, created_at) VALUES (?,?,?,?,?,?,?,?) RETURNING id",
        (data.get("slug"), data.get("name"), data.get("email"), data.get("phone"),
         data.get("message"), data.get("source"), data.get("status", "new"), _now()),
    ).fetchone()[0]
    c.commit()
    c.close()
    return {"ok": True, "lead_id": rowid}


def list_leads(status: str | None = None, slug: str | None = None) -> list[dict]:
    init_schema()
    c = _conn()
    q = "SELECT * FROM lyv_leads WHERE 1=1"
    vals = []
    if status:
        q += " AND status=?"
        vals.append(status)
    if slug:
        q += " AND slug=?"
        vals.append(slug)
    q += " ORDER BY created_at DESC"
    rows = c.execute(q, vals).fetchall()
    out = [row_to_dict(r) for r in rows]
    c.close()
    return out


def update_lead(lead_id: int, status: str) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    c.execute("UPDATE lyv_leads SET status=? WHERE id=?", (status, lead_id))
    c.commit()
    c.close()
    return {"ok": True}


# ── capture jobs ─────────────────────────────────────────────────────────

def create_capture_job(slug: str, input_paths: list[str]) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    now = _now()
    rowid = c.execute(
        "INSERT INTO lyv_capture_jobs (slug, status, input_paths, created_at, updated_at) VALUES (?,?,?,?,?) RETURNING id",
        (slug, "queued", json.dumps(input_paths), now, now),
    ).fetchone()[0]
    c.commit()
    c.close()
    return {"ok": True, "job_id": rowid}


def get_capture_job(job_id: int) -> dict | None:
    init_schema()
    c = _conn()
    row = c.execute("SELECT * FROM lyv_capture_jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        c.close()
        return None
    out = row_to_dict(row)
    out["input_paths"] = json.loads(out.get("input_paths") or "[]")
    out["output_media"] = json.loads(out.get("output_media") or "[]")
    c.close()
    return out


def update_capture_job(job_id: int, updates: dict) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    allowed = {"status", "output_media", "recipe_cid"}
    cols = []
    vals = []
    for k in allowed:
        if k in updates:
            cols.append(f"{k}=?")
            vals.append(json.dumps(updates[k]) if k == "output_media" else updates[k])
    if not cols:
        c.close()
        return {"ok": False, "error": "no updatable fields"}
    cols.append("updated_at=?")
    vals.append(_now())
    vals.append(job_id)
    c.execute(f"UPDATE lyv_capture_jobs SET {', '.join(cols)} WHERE id=?", vals)
    c.commit()
    c.close()
    return {"ok": True}


# ── dashboard ─────────────────────────────────────────────────────────────

def agent_dashboard(agent_email: str | None = None) -> dict:
    init_schema()
    c = _conn()
    where = "WHERE agent_email=?" if agent_email else ""
    vals = [agent_email] if agent_email else []
    total = c.execute(f"SELECT COUNT(*) FROM lyv_properties {where}", vals).fetchone()[0]
    active = c.execute(f"SELECT COUNT(*) FROM lyv_properties {where} {'AND' if where else 'WHERE'} status='active'", vals).fetchone()[0]
    draft = c.execute(f"SELECT COUNT(*) FROM lyv_properties {where} {'AND' if where else 'WHERE'} status='draft'", vals).fetchone()[0]
    leads = c.execute(f"SELECT COUNT(*) FROM lyv_leads l JOIN lyv_properties p ON l.slug=p.slug {where.replace('agent_email', 'p.agent_email') if where else ''}", vals).fetchone()[0]
    recent_props = [row_to_dict(r) for r in c.execute(
        f"SELECT * FROM lyv_properties {where} ORDER BY updated_at DESC LIMIT 10", vals)]
    recent_leads = [row_to_dict(r) for r in c.execute(
        "SELECT * FROM lyv_leads ORDER BY created_at DESC LIMIT 10")]
    counts = {
        "assessor_parcels": c.execute("SELECT COUNT(*) FROM lyv_assessor_parcels").fetchone()[0],
        "towns": c.execute("SELECT COUNT(*) FROM lyv_towns").fetchone()[0],
        "blueprints": c.execute("SELECT COUNT(*) FROM lyv_blueprints").fetchone()[0],
    }
    c.close()
    return {
        "counts": {"total": total, "active": active, "draft": draft, "leads": leads, **counts},
        "recent_properties": recent_props,
        "recent_leads": recent_leads,
    }


# ── assessor parcels ──────────────────────────────────────────────────────

def create_assessor_parcel(data: dict) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    now = _now()
    loc_id = data.get("loc_id")
    if not loc_id:
        c.close()
        return {"ok": False, "error": "loc_id required"}
    try:
        c.execute(
            """
            INSERT OR REPLACE INTO lyv_assessor_parcels
            (loc_id, muni_id, prop_id, map_no, lot_no, site_addr, site_city, site_state, site_zip,
             lot_size_acres, lot_size_sqft, centroid_lat, centroid_lng, use_code, use_desc, zoning,
             is_residential, bldg_type, stories, total_rooms, bedrooms, full_baths, half_baths,
             total_sqft, above_grade_sqft, basement_sqft, basement_type, garage_type, garage_spaces,
             year_built, year_renovated, exterior_wall, roof_type, roof_material, heat_type, heat_fuel,
             ac_type, foundation_type, condition, grade, land_value, bldg_value, total_value, fy_year,
             last_sale_date, last_sale_price, raw_attrs, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                loc_id, data.get("muni_id"), data.get("prop_id"), data.get("map_no"), data.get("lot_no"),
                data.get("site_addr"), data.get("site_city"), data.get("site_state", "MA"), data.get("site_zip"),
                data.get("lot_size_acres"), data.get("lot_size_sqft"), data.get("centroid_lat"),
                data.get("centroid_lng"), data.get("use_code"), data.get("use_desc"), data.get("zoning"),
                1 if data.get("is_residential", True) else 0, data.get("bldg_type"), data.get("stories"),
                data.get("total_rooms"), data.get("bedrooms"), data.get("full_baths"), data.get("half_baths"),
                data.get("total_sqft"), data.get("above_grade_sqft"), data.get("basement_sqft"),
                data.get("basement_type"), data.get("garage_type"), data.get("garage_spaces"),
                data.get("year_built"), data.get("year_renovated"), data.get("exterior_wall"),
                data.get("roof_type"), data.get("roof_material"), data.get("heat_type"), data.get("heat_fuel"),
                data.get("ac_type"), data.get("foundation_type"), data.get("condition"), data.get("grade"),
                data.get("land_value"), data.get("bldg_value"), data.get("total_value"), data.get("fy_year"),
                data.get("last_sale_date"), data.get("last_sale_price"),
                json.dumps(data.get("raw_attrs") or {}), now, now,
            ),
        )
        c.commit()
        c.close()
        return {"ok": True, "loc_id": loc_id}
    except sqlite3.IntegrityError as e:
        c.close()
        return {"ok": False, "error": str(e)}


def get_assessor_parcel(loc_id: str | None) -> dict | None:
    if not loc_id:
        return None
    init_schema()
    c = _conn()
    row = c.execute("SELECT * FROM lyv_assessor_parcels WHERE loc_id=?", (loc_id,)).fetchone()
    if not row:
        c.close()
        return None
    out = row_to_dict(row)
    out["raw_attrs"] = json.loads(out.get("raw_attrs") or "{}")
    c.close()
    return out


def search_assessor_parcels(filters: dict) -> list[dict]:
    init_schema()
    c = _conn()
    q = "SELECT * FROM lyv_assessor_parcels WHERE 1=1"
    vals = []
    if filters.get("q"):
        q += " AND (site_addr LIKE ? OR site_city LIKE ? OR prop_id LIKE ?)"
        like = f"%{filters['q']}%"
        vals.extend([like, like, like])
    if filters.get("city"):
        q += " AND site_city = ?"
        vals.append(filters["city"])
    if filters.get("zip"):
        q += " AND site_zip = ?"
        vals.append(filters["zip"])
    if filters.get("muni_id"):
        q += " AND muni_id = ?"
        vals.append(filters["muni_id"])
    if filters.get("min_sqft"):
        q += " AND total_sqft >= ?"
        vals.append(int(filters["min_sqft"]))
    if filters.get("max_sqft"):
        q += " AND total_sqft <= ?"
        vals.append(int(filters["max_sqft"]))
    if filters.get("bedrooms"):
        q += " AND bedrooms >= ?"
        vals.append(int(filters["bedrooms"]))
    if filters.get("is_residential"):
        q += " AND is_residential = 1"
    if filters.get("lat") and filters.get("lon") and filters.get("radius_mi"):
        # Simple bounding-box filter; precise haversine left to caller/PostGIS
        lat, lon, radius_mi = float(filters["lat"]), float(filters["lon"]), float(filters["radius_mi"])
        deg = radius_mi / 69.0
        q += " AND centroid_lat BETWEEN ? AND ? AND centroid_lng BETWEEN ? AND ?"
        vals.extend([lat - deg, lat + deg, lon - deg, lon + deg])

    sort = filters.get("sort", "updated_at")
    order = "DESC" if filters.get("order", "desc").lower() == "desc" else "ASC"
    allowed_sort = {"site_addr", "site_city", "total_sqft", "total_value", "year_built", "updated_at"}
    if sort not in allowed_sort:
        sort = "updated_at"
    q += f" ORDER BY {sort} {order}"

    limit = min(int(filters.get("limit", 20)), 100)
    offset = max(int(filters.get("offset", 0)), 0)
    q += " LIMIT ? OFFSET ?"
    vals.extend([limit, offset])

    rows = c.execute(q, vals).fetchall()
    out = []
    for r in rows:
        d = row_to_dict(r)
        d["raw_attrs"] = json.loads(d.get("raw_attrs") or "{}")
        out.append(d)
    c.close()
    return out


def list_towns(filters: dict | None = None) -> list[dict]:
    init_schema()
    c = _conn()
    q = "SELECT * FROM lyv_towns WHERE 1=1"
    vals = []
    if filters:
        if filters.get("county"):
            q += " AND county = ?"
            vals.append(filters["county"])
        if filters.get("state"):
            q += " AND state = ?"
            vals.append(filters["state"])
        if filters.get("q"):
            q += " AND (name LIKE ? OR muni_id LIKE ?)"
            like = f"%{filters['q']}%"
            vals.extend([like, like])
    q += " ORDER BY name"
    limit = min(int((filters or {}).get("limit", 100)), 500)
    q += " LIMIT ?"
    vals.append(limit)
    rows = c.execute(q, vals).fetchall()
    out = [row_to_dict(r) for r in rows]
    c.close()
    return out


# ── blueprints ────────────────────────────────────────────────────────────

def create_blueprint(data: dict) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    slug = data.get("slug")
    if not slug:
        c.close()
        return {"ok": False, "error": "slug required"}
    now = _now()
    rowid = c.execute(
        """
        INSERT INTO lyv_blueprints
        (slug, name, kind, source, room_layout, svg_url, pdf_url, image_url, cid,
         confidence, validated, notes, created_at, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id
        """,
        (
            slug, data.get("name"), data.get("kind", "floor_plan"), data.get("source", "manual"),
            json.dumps(data.get("room_layout") or {}), data.get("svg_url"), data.get("pdf_url"),
            data.get("image_url"), data.get("cid"), data.get("confidence", 0),
            1 if data.get("validated") else 0, data.get("notes"), now, now,
        ),
    ).fetchone()[0]
    c.commit()
    c.close()
    return {"ok": True, "blueprint_id": rowid}


def list_blueprints(slug: str) -> list[dict]:
    init_schema()
    c = _conn()
    rows = c.execute("SELECT * FROM lyv_blueprints WHERE slug=? ORDER BY created_at", (slug,)).fetchall()
    out = []
    for r in rows:
        d = row_to_dict(r)
        d["room_layout"] = json.loads(d.get("room_layout") or "{}")
        out.append(d)
    c.close()
    return out


def get_blueprint(blueprint_id: int) -> dict | None:
    init_schema()
    c = _conn()
    row = c.execute("SELECT * FROM lyv_blueprints WHERE id=?", (blueprint_id,)).fetchone()
    if not row:
        c.close()
        return None
    out = row_to_dict(row)
    out["room_layout"] = json.loads(out.get("room_layout") or "{}")
    c.close()
    return out


def update_blueprint(blueprint_id: int, data: dict) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    allowed = {"name", "kind", "source", "room_layout", "svg_url", "pdf_url", "image_url",
               "cid", "confidence", "validated", "notes"}
    cols = []
    vals = []
    for k in allowed:
        if k in data:
            cols.append(f"{k}=?")
            vals.append(json.dumps(data[k]) if k == "room_layout" else (1 if data[k] else 0 if k == "validated" else data[k]))
    if not cols:
        c.close()
        return {"ok": False, "error": "no updatable fields"}
    cols.append("updated_at=?")
    vals.append(_now())
    vals.append(blueprint_id)
    c.execute(f"UPDATE lyv_blueprints SET {', '.join(cols)} WHERE id=?", vals)
    c.commit()
    changed = c.total_changes
    c.close()
    return {"ok": True, "updated": changed}


def delete_blueprint(blueprint_id: int) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    c.execute("DELETE FROM lyv_blueprints WHERE id=?", (blueprint_id,))
    c.commit()
    changed = c.total_changes
    c.close()
    return {"ok": True, "deleted": changed}


# ── insurance canary signals ────────────────────────────────────────────────

def _compute_insurance_offer(prop: dict | None, query: str | None) -> dict:
    """Compute a home-insurance cross-sell offer from listing price + query context.

    This is a deterministic local estimator. A real bind would call the Lennox/EZLynx
    rating engine; this stub gives the account-owner discount shape immediately.
    """
    if prop:
        listing_price = prop.get("price") or prop.get("total_value") or 500000
        year_built = prop.get("year_built") or 1980
        sqft = prop.get("sqft") or 2000
    else:
        listing_price = 500000
        year_built = 1980
        sqft = 2000

    # Replacement cost ≈ 75% of market value, adjusted for age
    age = max(0, 2026 - year_built)
    age_factor = 1.0 + (age / 100.0) * 0.3
    replacement_cost = int(listing_price * 0.75 * age_factor)

    # Base rate ~ $3.50 per $1k of replacement cost, scaled by sqft density
    base_rate = 3.50 * (replacement_cost / 1000.0)
    density_factor = max(0.8, min(1.4, sqft / 2000.0))
    premium_estimate = round(base_rate * density_factor, 2)

    # Account-owner discount: 10–20% depending on price tier
    if listing_price >= 1000000:
        discount_pct = 0.15
    elif listing_price >= 750000:
        discount_pct = 0.12
    else:
        discount_pct = 0.10

    # Apply a small query-context bonus (e.g., " waterfront" → higher replacement cost)
    if query and any(word in query.lower() for word in ("waterfront", "lake", "water", "dock")):
        premium_estimate = round(premium_estimate * 1.15, 2)

    return {
        "listing_price": listing_price,
        "replacement_cost": replacement_cost,
        "premium_estimate": premium_estimate,
        "discount_pct": discount_pct,
        "discounted_premium": round(premium_estimate * (1 - discount_pct), 2),
        "carrier": "lennox",
        "policy_type": "ho3",
        "offer_payload": {
            "dwelling_coverage": replacement_cost,
            "deductible": 1000,
            "personal_property": int(replacement_cost * 0.5),
            "liability": 300000,
            "loss_of_use": int(replacement_cost * 0.2),
        },
    }


def create_insurance_canary(slug: str | None, query: str | None, account_owner_email: str | None, explicit_price: int | None = None) -> dict:
    init_schema()
    prop = get_property(slug) if slug else None
    if explicit_price:
        prop = {**(prop or {}), "price": explicit_price}
    offer = _compute_insurance_offer(prop, query)

    c = _conn(row_factory=False)
    now = _now()
    # Default expiry 7 days
    expires = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rowid = c.execute(
        """
        INSERT INTO lyv_insurance_canary
        (slug, query, listing_price, replacement_cost, premium_estimate, discount_pct, carrier,
         policy_type, status, account_owner_email, offer_payload, expires_at, created_at, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id
        """,
        (
            slug, query, offer["listing_price"], offer["replacement_cost"], offer["premium_estimate"],
            offer["discount_pct"], offer["carrier"], offer["policy_type"], "pending", account_owner_email,
            json.dumps(offer["offer_payload"]), expires, now, now,
        ),
    ).fetchone()[0]
    c.commit()
    c.close()
    return {"ok": True, "canary_id": rowid, "offer": offer}


def list_insurance_canary(status: str | None = None, slug: str | None = None, owner_email: str | None = None) -> list[dict]:
    init_schema()
    c = _conn()
    q = "SELECT * FROM lyv_insurance_canary WHERE 1=1"
    vals = []
    if status:
        q += " AND status=?"
        vals.append(status)
    if slug:
        q += " AND slug=?"
        vals.append(slug)
    if owner_email:
        q += " AND account_owner_email=?"
        vals.append(owner_email)
    q += " ORDER BY created_at DESC"
    rows = c.execute(q, vals).fetchall()
    out = []
    for r in rows:
        d = row_to_dict(r)
        d["offer_payload"] = json.loads(d.get("offer_payload") or "{}")
        out.append(d)
    c.close()
    return out


def get_insurance_canary(canary_id: int) -> dict | None:
    init_schema()
    c = _conn()
    row = c.execute("SELECT * FROM lyv_insurance_canary WHERE id=?", (canary_id,)).fetchone()
    if not row:
        c.close()
        return None
    out = row_to_dict(row)
    out["offer_payload"] = json.loads(out.get("offer_payload") or "{}")
    c.close()
    return out


def update_insurance_canary(canary_id: int, data: dict) -> dict:
    init_schema()
    c = _conn(row_factory=False)
    allowed = {"status", "carrier", "policy_type", "account_owner_email"}
    cols = []
    vals = []
    for k in allowed:
        if k in data:
            cols.append(f"{k}=?")
            vals.append(data[k])
    if not cols:
        c.close()
        return {"ok": False, "error": "no updatable fields"}
    cols.append("updated_at=?")
    vals.append(_now())
    vals.append(canary_id)
    c.execute(f"UPDATE lyv_insurance_canary SET {', '.join(cols)} WHERE id=?", vals)
    c.commit()
    changed = c.total_changes
    c.close()
    return {"ok": True, "updated": changed}


# ── seed data ─────────────────────────────────────────────────────────────

SEED_TOWNS = [
    ("MIDD011", "Cambridge", "Middlesex", "MA", "25017"),
    ("SUFF001", "Boston", "Suffolk", "MA", "25025"),
    ("MIDD039", "Somerville", "Middlesex", "MA", "25017"),
    ("MIDD023", "Lexington", "Middlesex", "MA", "25017"),
    ("NORF004", "Brookline", "Norfolk", "MA", "25021"),
]

SEED_PARCELS = [
    {
        "loc_id": "MIDD011-0001", "muni_id": "MIDD011", "prop_id": "P-101",
        "site_addr": "1 Main St", "site_city": "Cambridge", "site_state": "MA", "site_zip": "02139",
        "centroid_lat": 42.3736, "centroid_lng": -71.1097,
        "use_code": "101", "use_desc": "Single Family", "is_residential": True,
        "bldg_type": "colonial", "stories": 2.0, "total_rooms": 7, "bedrooms": 3,
        "full_baths": 2, "half_baths": 1, "total_sqft": 2100, "lot_size_acres": 0.12,
        "year_built": 1910, "year_renovated": 2015, "exterior_wall": "Wood Shingle",
        "roof_type": "Gable", "roof_material": "Asphalt Shingle", "heat_type": "Forced Hot Air",
        "heat_fuel": "Natural Gas", "ac_type": "Central", "foundation_type": "Full Basement",
        "condition": "Good", "grade": "B+", "land_value": 450000, "bldg_value": 650000,
        "total_value": 1100000, "fy_year": 2024, "last_sale_date": "2019-06-15",
        "last_sale_price": 980000,
        "raw_attrs": {"assessor_source": "seed", "lot": "1", "block": "A"},
    },
    {
        "loc_id": "MIDD011-0002", "muni_id": "MIDD011", "prop_id": "P-102",
        "site_addr": "42 Brattle St", "site_city": "Cambridge", "site_state": "MA", "site_zip": "02138",
        "centroid_lat": 42.3741, "centroid_lng": -71.1212,
        "use_code": "102", "use_desc": "Two Family", "is_residential": True,
        "bldg_type": "victorian", "stories": 3.0, "total_rooms": 10, "bedrooms": 5,
        "full_baths": 3, "half_baths": 0, "total_sqft": 3400, "lot_size_acres": 0.18,
        "year_built": 1890, "year_renovated": 2008, "exterior_wall": "Brick",
        "roof_type": "Hip", "roof_material": "Slate", "heat_type": "Steam",
        "heat_fuel": "Natural Gas", "ac_type": "None", "foundation_type": "Stone",
        "condition": "Average", "grade": "B", "land_value": 700000, "bldg_value": 900000,
        "total_value": 1600000, "fy_year": 2024, "last_sale_date": "2021-03-22",
        "last_sale_price": 1525000,
        "raw_attrs": {"assessor_source": "seed", "lot": "2", "block": "B"},
    },
    {
        "loc_id": "SUFF001-0001", "muni_id": "SUFF001", "prop_id": "P-201",
        "site_addr": "100 Beacon St", "site_city": "Boston", "site_state": "MA", "site_zip": "02116",
        "centroid_lat": 42.3503, "centroid_lng": -71.0810,
        "use_code": "113", "use_desc": "Condo", "is_residential": True,
        "bldg_type": "condo", "stories": 1.0, "total_rooms": 5, "bedrooms": 2,
        "full_baths": 2, "half_baths": 0, "total_sqft": 1400, "lot_size_acres": 0.0,
        "year_built": 1925, "year_renovated": 2020, "exterior_wall": "Brick",
        "roof_type": "Flat", "roof_material": "Membrane", "heat_type": "Forced Hot Air",
        "heat_fuel": "Natural Gas", "ac_type": "Central", "foundation_type": "Concrete",
        "condition": "Excellent", "grade": "A-", "land_value": 300000, "bldg_value": 900000,
        "total_value": 1200000, "fy_year": 2024, "last_sale_date": "2023-08-10",
        "last_sale_price": 1150000,
        "raw_attrs": {"assessor_source": "seed", "unit": "4B"},
    },
    {
        "loc_id": "MIDD039-0001", "muni_id": "MIDD039", "prop_id": "P-301",
        "site_addr": "17 Prospect St", "site_city": "Somerville", "site_state": "MA", "site_zip": "02143",
        "centroid_lat": 42.3877, "centroid_lng": -71.0995,
        "use_code": "101", "use_desc": "Single Family", "is_residential": True,
        "bldg_type": "cape", "stories": 1.5, "total_rooms": 6, "bedrooms": 3,
        "full_baths": 1, "half_baths": 1, "total_sqft": 1650, "lot_size_acres": 0.10,
        "year_built": 1945, "year_renovated": 2018, "exterior_wall": "Vinyl",
        "roof_type": "Gable", "roof_material": "Asphalt Shingle", "heat_type": "Forced Hot Air",
        "heat_fuel": "Natural Gas", "ac_type": "Window Units", "foundation_type": "Partial Basement",
        "condition": "Good", "grade": "B", "land_value": 250000, "bldg_value": 450000,
        "total_value": 700000, "fy_year": 2024, "last_sale_date": "2020-11-05",
        "last_sale_price": 675000,
        "raw_attrs": {"assessor_source": "seed", "lot": "7", "block": "C"},
    },
]


def seed_assessor_data() -> dict:
    """Idempotently seed MA towns + synthetic assessor parcels."""
    init_schema()
    c = _conn(row_factory=False)
    now = _now()
    seeded_towns = 0
    for muni_id, name, county, state, fips in SEED_TOWNS:
        c.execute(
            "INSERT OR IGNORE INTO lyv_towns (muni_id, name, county, state, fips_code, data_status, created_at) VALUES (?,?,?,?,?,?,?)",
            (muni_id, name, county, state, fips, "loaded", now),
        )
        if c.total_changes > 0:
            seeded_towns += 1
    seeded_parcels = 0
    for p in SEED_PARCELS:
        c.execute(
            """
            INSERT OR IGNORE INTO lyv_assessor_parcels
            (loc_id, muni_id, prop_id, site_addr, site_city, site_state, site_zip, centroid_lat, centroid_lng,
             use_code, use_desc, is_residential, bldg_type, stories, total_rooms, bedrooms, full_baths,
             half_baths, total_sqft, lot_size_acres, year_built, year_renovated, exterior_wall, roof_type,
             roof_material, heat_type, heat_fuel, ac_type, foundation_type, condition, grade, land_value,
             bldg_value, total_value, fy_year, last_sale_date, last_sale_price, raw_attrs, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                p["loc_id"], p["muni_id"], p["prop_id"], p["site_addr"], p["site_city"], p["site_state"],
                p["site_zip"], p["centroid_lat"], p["centroid_lng"], p["use_code"], p["use_desc"],
                1 if p["is_residential"] else 0, p["bldg_type"], p["stories"], p["total_rooms"],
                p["bedrooms"], p["full_baths"], p["half_baths"], p["total_sqft"], p["lot_size_acres"],
                p["year_built"], p["year_renovated"], p["exterior_wall"], p["roof_type"], p["roof_material"],
                p["heat_type"], p["heat_fuel"], p["ac_type"], p["foundation_type"], p["condition"],
                p["grade"], p["land_value"], p["bldg_value"], p["total_value"], p["fy_year"],
                p["last_sale_date"], p["last_sale_price"], json.dumps(p["raw_attrs"]), now, now,
            ),
        )
        if c.total_changes > 0:
            seeded_parcels += 1
    # update town parcel counts
    for muni_id, *_ in SEED_TOWNS:
        count = c.execute(
            "SELECT COUNT(*) FROM lyv_assessor_parcels WHERE muni_id=?", (muni_id,)
        ).fetchone()[0]
        c.execute(
            "UPDATE lyv_towns SET parcel_count=? WHERE muni_id=?", (count, muni_id)
        )
    c.commit()
    c.close()
    return {"ok": True, "seeded_towns": seeded_towns, "seeded_parcels": seeded_parcels}
