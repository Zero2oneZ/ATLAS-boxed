"""HomeRender3D hub server · ArchViz + Realtor + E-commerce
Port :7815
"""

import json, os, sys, time, uuid
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import archviz_store as store

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization",
}

PORT = int(os.environ.get("HR3D_PORT", "7815"))

def _json(data, status=200):
    body = json.dumps(data, default=str).encode("utf-8")
    return body, status, {**CORS_HEADERS, "Content-Type": "application/json"}

def _read_body(handler):
    length = int(handler.headers.get("Content-Length", 0))
    return json.loads(handler.rfile.read(length)) if length else {}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {self.command} {self.path} — {fmt%args}")

    def do_OPTIONS(self):
        body, status, hdrs = _json({"ok": True})
        self.send_response(status)
        for k, v in hdrs.items(): self.send_header(k, v)
        self.send_header("Content-Length", len(body))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = urlparse(self.path)
        q = parse_qs(p.query)
        def qv(key, default=None):
            return q.get(key, [default])[0]

        # Health
        if p.path == "/" or p.path == "/health":
            self._reply({"ok": True, "hub": "homerender3d", "port": PORT}); return

        # ── Render Jobs ──────────────────────
        if p.path == "/api/renders":
            rows = store.list_render_jobs(
                status=qv("status"), kind=qv("kind"), property_slug=qv("property_slug"),
                limit=int(qv("limit","50")), offset=int(qv("offset","0"))
            )
            self._reply({"ok": True, "renders": rows}); return
        if p.path.startswith("/api/renders/"):
            jid = p.path.split("/")[-1]
            rows = store.list_render_jobs()
            row = next((r for r in rows if r["job_id"]==jid), None)
            if row: self._reply({"ok": True, "render": row})
            else:   self._reply({"ok": False, "error": "not found"}, 404)
            return

        # ── Properties ───────────────────────
        if p.path == "/api/properties":
            rows = store.list_properties(
                q=qv("q"), city=qv("city"), status=qv("status","active"),
                min_price=int(qv("min_price")) if qv("min_price") else None,
                max_price=int(qv("max_price")) if qv("max_price") else None,
                beds=int(qv("beds")) if qv("beds") else None,
                limit=int(qv("limit","50")), offset=int(qv("offset","0"))
            )
            self._reply({"ok": True, "properties": rows, "count": len(rows)}); return
        if p.path.startswith("/api/properties/"):
            slug = p.path.split("/")[-1]
            row = store.get_property(slug)
            if row: self._reply({"ok": True, "property": row})
            else:   self._reply({"ok": False, "error": "not found"}, 404)
            return

        # ── Products ─────────────────────────
        if p.path == "/api/products":
            rows = store.list_products(
                category=qv("category"), q=qv("q"), status=qv("status","active"),
                limit=int(qv("limit","50")), offset=int(qv("offset","0"))
            )
            self._reply({"ok": True, "products": rows}); return
        if p.path.startswith("/api/products/"):
            sku = p.path.split("/")[-1]
            rows = store.list_products()
            row = next((r for r in rows if r["sku"]==sku), None)
            if row: self._reply({"ok": True, "product": row})
            else:   self._reply({"ok": False, "error": "not found"}, 404)
            return

        # ── Cart ─────────────────────────────
        if p.path == "/api/cart":
            sid = qv("session","anonymous")
            cart = store.get_cart(sid)
            self._reply({"ok": True, **cart}); return

        # ── Orders ───────────────────────────
        if p.path == "/api/orders":
            # simplistic: return all for a session
            sid = qv("session","anonymous")
            # fetch via raw SQL or just filter in memory for demo
            self._reply({"ok": True, "orders": []}); return

        # ── Leads ────────────────────────────
        if p.path == "/api/leads":
            rows = store.list_leads(status=qv("status"), assigned_agent=qv("agent"), limit=int(qv("limit","50")), offset=int(qv("offset","0")))
            self._reply({"ok": True, "leads": rows}); return

        # ── Templates ────────────────────────
        if p.path == "/api/templates":
            rows = store.list_templates(room_type=qv("room_type"), q=qv("q"), limit=int(qv("limit","50")), offset=int(qv("offset","0")))
            self._reply({"ok": True, "templates": rows}); return
        if p.path.startswith("/api/templates/"):
            tid = p.path.split("/")[-1]
            rows = store.list_templates()
            row = next((r for r in rows if r["template_id"]==tid), None)
            if row: self._reply({"ok": True, "template": row})
            else:   self._reply({"ok": False, "error": "not found"}, 404)
            return

        # ── Furnishings ──────────────────────
        if p.path == "/api/furnishings":
            rows = store.list_furnishings(category=qv("category"), room_type=qv("room_type"), q=qv("q"), limit=int(qv("limit","50")), offset=int(qv("offset","0")))
            self._reply({"ok": True, "furnishings": rows}); return
        if p.path.startswith("/api/furnishings/"):
            fid = p.path.split("/")[-1]
            rows = store.list_furnishings()
            row = next((r for r in rows if r["furn_id"]==fid), None)
            if row: self._reply({"ok": True, "furnishing": row})
            else:   self._reply({"ok": False, "error": "not found"}, 404)
            return

        # ── Room Designs ─────────────────────
        if p.path == "/api/room_designs":
            rows = store.list_room_designs(user_email=qv("user"), room_type=qv("room_type"), status=qv("status"), limit=int(qv("limit","50")), offset=int(qv("offset","0")))
            self._reply({"ok": True, "designs": rows}); return
        if p.path.startswith("/api/room_designs/"):
            did = p.path.split("/")[-1]
            row = store.get_room_design(did)
            if row: self._reply({"ok": True, "design": row})
            else:   self._reply({"ok": False, "error": "not found"}, 404)
            return

        self._reply({"ok": False, "error": "not found"}, 404)

    def do_POST(self):
        p = urlparse(self.path)
        body = _read_body(self) if self.headers.get("Content-Type","").startswith("application/json") else {}
        q = parse_qs(p.query)
        def qv(key, default=None):
            return q.get(key, [default])[0]

        # ── Render Jobs ──────────────────────
        if p.path == "/api/renders":
            jid = store.create_render_job(
                kind=body.get("kind","archviz"),
                title=body.get("title","Untitled"),
                description=body.get("description",""),
                property_slug=body.get("property_slug"),
                dag_ref=body.get("dag_ref"),
                input_urls=body.get("input_urls"),
                resolution=body.get("resolution","1920x1080"),
                priority=body.get("priority",0)
            )
            self._reply({"ok": True, "job_id": jid}); return
        if p.path.startswith("/api/renders/") and p.path.endswith("/update"):
            jid = p.path.split("/")[-2]
            ok = store.update_render_job(jid, **{k:v for k,v in body.items() if k in {"status","output_urls","preview_url","error_msg","priority"}})
            self._reply({"ok": ok}); return

        # ── Properties ───────────────────────
        if p.path == "/api/properties":
            store.upsert_property(
                slug=body.get("slug"), address=body.get("address"), city=body.get("city"),
                state=body.get("state","MA"), zip=body.get("zip"), price=body.get("price",0),
                beds=body.get("beds",0), baths=body.get("baths",0), sqft=body.get("sqft",0),
                status=body.get("status","active"), description=body.get("description",""),
                tags=body.get("tags",[]), photos=body.get("photos",[]), ar_url=body.get("ar_url",""),
                listing_agent=body.get("listing_agent",""), agent_phone=body.get("agent_phone",""), agent_email=body.get("agent_email","")
            )
            self._reply({"ok": True, "slug": body.get("slug")}); return

        # ── Products ─────────────────────────
        if p.path == "/api/products":
            store.upsert_product(
                sku=body.get("sku"), name=body.get("name"), category=body.get("category"), price_cents=body.get("price_cents",0),
                description=body.get("description",""), image_url=body.get("image_url",""),
                file_formats=body.get("file_formats",[]), tags=body.get("tags",[]), stock=body.get("stock",999)
            )
            self._reply({"ok": True, "sku": body.get("sku")}); return

        # ── Cart ─────────────────────────────
        if p.path == "/api/cart":
            sid = body.get("session_key","anonymous")
            store.add_cart_item(sid, body.get("sku"), body.get("qty",1))
            cart = store.get_cart(sid)
            self._reply({"ok": True, **cart}); return
        if p.path == "/api/cart/clear":
            sid = body.get("session_key","anonymous")
            store.clear_cart(sid)
            self._reply({"ok": True}); return

        # ── Orders ───────────────────────────
        if p.path == "/api/orders":
            sid = body.get("session_key","anonymous")
            cart = store.get_cart(sid)
            if not cart["items"]:
                self._reply({"ok": False, "error": "cart empty"}, 400); return
            oid = store.create_order(sid, body.get("email",""), cart["items"], cart["total_cents"])
            store.clear_cart(sid)
            self._reply({"ok": True, "order_id": oid, "total_cents": cart["total_cents"]}); return

        # ── Leads ────────────────────────────
        if p.path == "/api/leads":
            lid = store.create_lead(
                property_slug=body.get("property_slug"), name=body.get("name"), email=body.get("email"),
                phone=body.get("phone"), message=body.get("message"),
                urgency=body.get("urgency","normal"), source=body.get("source","website"),
                assigned_agent=body.get("assigned_agent","")
            )
            self._reply({"ok": True, "lead_id": lid}); return

        # ── Templates ────────────────────────
        if p.path == "/api/templates":
            store.upsert_template(
                body.get("template_id"), body.get("name"), body.get("room_type"),
                description=body.get("description",""), style_tags=body.get("style_tags",[]),
                thumbnail_url=body.get("thumbnail_url",""), layout_json=body.get("layout_json",{}),
                default_furniture=body.get("default_furniture",[]), source_property_slug=body.get("source_property_slug","")
            )
            self._reply({"ok": True, "template_id": body.get("template_id")}); return

        # ── Furnishings ──────────────────────
        if p.path == "/api/furnishings":
            store.upsert_furnishing(
                body.get("furn_id"), body.get("name"), body.get("category"),
                room_types=body.get("room_types",[]), dimensions=body.get("dimensions",{}),
                colors=body.get("colors",[]), style_tags=body.get("style_tags",[]),
                price_cents=body.get("price_cents",0), model_url=body.get("model_url",""),
                image_url=body.get("image_url",""), ar_compatible=body.get("ar_compatible",0)
            )
            self._reply({"ok": True, "furn_id": body.get("furn_id")}); return

        # ── Room Designs ─────────────────────
        if p.path == "/api/room_designs":
            did = store.create_room_design(
                body.get("user_email",""), body.get("room_type"), body.get("title"),
                template_id=body.get("template_id"), description=body.get("description",""),
                layout_json=body.get("layout_json",{}), furniture_json=body.get("furniture_json",[])
            )
            self._reply({"ok": True, "design_id": did}); return

        self._reply({"ok": False, "error": "not found"}, 404)

    def do_PATCH(self):
        p = urlparse(self.path)
        body = _read_body(self) if self.headers.get("Content-Type","").startswith("application/json") else {}
        if p.path.startswith("/api/renders/"):
            jid = p.path.split("/")[-1]
            ok = store.update_render_job(jid, **{k:v for k,v in body.items() if k in {"status","output_urls","preview_url","error_msg","priority"}})
            self._reply({"ok": ok}); return
        if p.path.startswith("/api/room_designs/"):
            did = p.path.split("/")[-1]
            ok = store.update_room_design(did, **{k:v for k,v in body.items() if k in {"title","description","layout_json","furniture_json","status"}})
            self._reply({"ok": ok}); return
        self._reply({"ok": False, "error": "not found"}, 404)

    def do_DELETE(self):
        p = urlparse(self.path)
        self._reply({"ok": True, "note": "delete not implemented in store"})

    def _reply(self, data, status=200):
        body, _, hdrs = _json(data, status)
        self.send_response(status)
        for k, v in hdrs.items(): self.send_header(k, v)
        self.send_header("Content-Length", len(body))
        self.end_headers()
        self.wfile.write(body)

if __name__ == "__main__":
    print(f"[HomeRender3D] Starting on :{PORT}")
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
