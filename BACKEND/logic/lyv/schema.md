# Lyv Realty Listing Schema
*Canonical ATLAS lyv_properties table + API contract*

## SQLite table: `lyv_properties`

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `slug` | `TEXT` | `PRIMARY KEY` | URL-safe unique id. Auto-generated from title if omitted. |
| `title` | `TEXT` | `NOT NULL` | Display headline (e.g. "50 Main Street") |
| `description` | `TEXT` | nullable | Full listing prose |
| `address` | `TEXT` | nullable | Street address |
| `city` | `TEXT` | nullable | e.g. "Wakefield" |
| `state` | `TEXT` | nullable | e.g. "MA" |
| `zip` | `TEXT` | nullable | e.g. "01880" |
| `price` | `INTEGER` | nullable | USD cents or whole dollars (UI formats with `$`) |
| `beds` | `INTEGER` | nullable | Bedroom count |
| `baths` | `REAL` | nullable | Bathroom count (allows `.5`) |
| `sqft` | `INTEGER` | nullable | Square footage |
| `lot_size` | `TEXT` | nullable | Free-form, e.g. "0.25 acre" |
| `year_built` | `INTEGER` | nullable | Construction year |
| `property_type` | `TEXT` | default `'house'` | `house`, `condo`, `townhouse`, `commercial`, `land` |
| `status` | `TEXT` | default `'draft'` | `draft`, `active`, `pending`, `sold`, `withdrawn` |
| `agent_email` | `TEXT` | nullable | Listing agent email |
| `agent_name` | `TEXT` | nullable | Listing agent display name |
| `featured` | `INTEGER` | default `0` | `1` = featured / pinned |
| `lat` | `REAL` | nullable | Latitude (WGS84) |
| `lon` | `REAL` | nullable | Longitude (WGS84) |
| `created_at` | `TEXT` | nullable | ISO-8601 UTC (`2026-07-27T12:00:00Z`) |
| `updated_at` | `TEXT` | nullable | ISO-8601 UTC |

## Child table: `lyv_property_media`

| Column | Type | Constraints |
|--------|------|-------------|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `slug` | `TEXT` | `NOT NULL`, FK → `lyv_properties(slug)` ON DELETE CASCADE |
| `kind` | `TEXT` | e.g. `photo`, `video`, `3d_model`, `floorplan` |
| `url` | `TEXT` | public or signed URL |
| `cid` | `TEXT` | content-addressed hash (optional) |
| `caption` | `TEXT` | nullable |
| `sort_order` | `INTEGER` | default `0` |
| `created_at` | `TEXT` | ISO-8601 UTC |

## API Contract

### `GET /lyv/api/properties`
Query params (all optional):
- `q` — text search across `title`, `description`, `address`, `city`
- `city` — exact city match
- `status` — exact status match
- `min_price`, `max_price` — inclusive integer bounds
- `beds` — minimum beds (`>=`)
- `baths` — minimum baths (`>=`)
- `property_type` — exact match
- `featured` — `1` to filter featured only
- `sort` — one of `price`, `beds`, `baths`, `sqft`, `created_at`, `updated_at`, `title`
- `order` — `asc` or `desc` (default `desc`)
- `limit` — max 100, default 20
- `offset` — default 0

Response:
```json
{
  "ok": true,
  "count": 5,
  "properties": [
    {
      "slug": "...",
      "title": "...",
      "description": "...",
      "address": "...",
      "city": "...",
      "state": "...",
      "zip": "...",
      "price": 899000,
      "beds": 4,
      "baths": 2.5,
      "sqft": 2400,
      "lot_size": "0.25 acre",
      "year_built": 1920,
      "property_type": "house",
      "status": "active",
      "agent_email": "social@lyvrealty.com",
      "agent_name": "Lyv Realty",
      "featured": 1,
      "lat": 42.5039,
      "lon": -71.0723,
      "created_at": "2026-07-27T07:00:00Z",
      "updated_at": "2026-07-27T07:00:00Z"
    }
  ]
}
```

### `GET /lyv/api/properties/{slug}`
Returns single property with `media` array embedded.

### `POST /lyv/api/properties`
Create. Required body: `{ "slug", "title" }` (or omit `slug` to auto-generate from `title`).

### `PATCH /lyv/api/properties/{slug}`
Update any subset of writable fields.

### `DELETE /lyv/api/properties/{slug}`

### `GET /lyv/api/facets`
Returns unique cities, property types, and price min/max for filter UI.

## Mapping from Brivity cached profile → lyv_properties

The Brivity `get_agent.php` cache you showed contains **agent profile**, not listings. To get *listings* from Brivity you'd hit their IDX search API. But if you want to map that agent info into ATLAS:

| Brivity field | ATLAS field | Note |
|---------------|-------------|------|
| `agent_fname` + `agent_lname` | `agent_name` | Concatenate |
| `agent_email` | `agent_email` | Direct |
| `agent_phone` | — | Add `agent_phone` column if needed |
| `agent_address` + `agent_city` + `agent_state` + `agent_zip` | — | Office address, not listing address |
| `company_name` | — | Not stored per-listing |
| `brokerage` | — | "Brivity Platform" |
| `uuid` | — | External reference; store in `lyv_leads.source` or add `external_id` |

If you want to pull **actual MLS listings** from Brivity, the endpoint is typically:
```
GET https://search.brivityidx.com/api/v1/properties?agent_id=129766707&status=active
```
Map those fields onto the schema above.

## Extending

To add a field:
1. Add column to `lyv_properties` schema in `property_store.py::init_schema()` (idempotent, safe to re-run)
2. Add to `allowed` set in `update_property()`
3. Add to INSERT in `create_property()`
4. Optionally expose in search filters in `search_properties()`
