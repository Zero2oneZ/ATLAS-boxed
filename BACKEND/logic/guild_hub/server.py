"""guild_hub/server.py · Tenant federation + click events + SEO ingestion
Port :7816
"""

import json, os, sys, time
sys.dont_write_bytecode = True
import shutil; shutil.rmtree(os.path.join(os.path.dirname(__file__), '__pycache__'), ignore_errors=True)
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import guild_store as store
import importlib
importlib.reload(store)  # force reload from disk, skip pycache
import seo_ingest as seoi

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization",
}

PORT = int(os.environ.get("GUILD_PORT", "7816"))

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

        if p.path == "/" or p.path == "/health":
            self._reply({"ok": True, "hub": "guild_hub", "port": PORT}); return

        # ── Guilds ───────────────────────────
        if p.path == "/api/guilds":
            rows = store.list_guilds(tenant_type=qv("tenant_type"), status=qv("status","active"),
                                       limit=int(qv("limit","50")), offset=int(qv("offset","0")))
            self._reply({"ok": True, "guilds": rows, "count": len(rows)}); return
        if p.path.startswith("/api/guilds/") and len(p.path.split("/")) == 4:
            gid = p.path.split("/")[-1]
            row = store.get_guild(gid) or store.get_guild_by_slug(gid)
            if row: self._reply({"ok": True, "guild": row})
            else:   self._reply({"ok": False, "error": "not found"}, 404)
            return

        # ── Links ──────────────────────────────
        if p.path == "/api/links":
            rows = store.list_links(from_guild_id=qv("from"), to_guild_id=qv("to"),
                                    link_type=qv("type"), status=qv("status","active"))
            self._reply({"ok": True, "links": rows}); return

        # ── Events ─────────────────────────────
        if p.path == "/api/events":
            rows = store.list_events(guild_id=qv("guild"), event_type=qv("type"),
                                     status=qv("status"), limit=int(qv("limit","50")), offset=int(qv("offset","0")))
            self._reply({"ok": True, "events": rows}); return

        # ── Routing Rules ──────────────────────
        if p.path == "/api/routing_rules":
            rows = store.list_routing_rules(source_guild_id=qv("source"), event_type=qv("type"))
            self._reply({"ok": True, "rules": rows}); return

        # ── SEO Mentions ───────────────────────
        if p.path == "/api/seo_mentions":
            rows = store.list_mentions(guild_tag=qv("guild_tag"), processed=int(qv("processed")) if qv("processed") else None,
                                       sentiment=qv("sentiment"), limit=int(qv("limit","50")), offset=int(qv("offset","0")))
            self._reply({"ok": True, "mentions": rows}); return

        # ── Legal Entities ─────────────────────
        if p.path == "/api/legal_entities":
            rows = store.list_entities(status=qv("status","active"))
            self._reply({"ok": True, "entities": rows}); return
        if p.path.startswith("/api/legal_entities/") and len(p.path.split("/")) == 4:
            eid = p.path.split("/")[-1]
            row = store.get_entity(eid)
            if row:
                row["guilds"] = store.get_entity_guilds(eid)
                self._reply({"ok": True, "entity": row})
            else:
                self._reply({"ok": False, "error": "not found"}, 404)
            return

        # ── Bindings ───────────────────────────
        if p.path.startswith("/api/guilds/") and p.path.endswith("/bindings"):
            gid = p.path.split("/")[-2]
            rows = store.get_guild_bindings(gid)
            self._reply({"ok": True, "bindings": rows}); return

        # ── Content Posts ──────────────────────
        if p.path == "/api/content_posts":
            rows = store.list_content_posts(guild_id=qv("guild"), content_type=qv("type"),
                status=qv("status","published"), target_guild_id=qv("target"),
                limit=int(qv("limit","50")), offset=int(qv("offset","0")))
            self._reply({"ok": True, "posts": rows}); return
        if p.path.startswith("/api/content_posts/") and len(p.path.split("/")) == 4:
            pid = p.path.split("/")[-1]
            row = store.get_content_post(pid)
            if row: self._reply({"ok": True, "post": row})
            else:   self._reply({"ok": False, "error": "not found"}, 404)
            return

        # ── Offers ─────────────────────────────
        if p.path == "/api/offers":
            rows = store.list_offers(guild_id=qv("guild"), status=qv("status","active"),
                target_guild_id=qv("target"), limit=int(qv("limit","50")), offset=int(qv("offset","0")))
            self._reply({"ok": True, "offers": rows}); return
        if p.path.startswith("/api/offers/") and len(p.path.split("/")) == 4:
            oid = p.path.split("/")[-1]
            row = store.get_offer(oid)
            if row: self._reply({"ok": True, "offer": row})
            else:   self._reply({"ok": False, "error": "not found"}, 404)
            return

        # ── Newsletters ────────────────────────
        if p.path == "/api/newsletters":
            rows = store.list_newsletters(guild_id=qv("guild"), status=qv("status"),
                target_guild_id=qv("target"), limit=int(qv("limit","50")), offset=int(qv("offset","0")))
            self._reply({"ok": True, "newsletters": rows}); return
        if p.path.startswith("/api/newsletters/") and len(p.path.split("/")) == 4:
            nid = p.path.split("/")[-1]
            row = store.get_newsletter(nid)
            if row: self._reply({"ok": True, "newsletter": row})
            else:   self._reply({"ok": False, "error": "not found"}, 404)
            return

        # ── Products ───────────────────────────
        if p.path == "/api/products":
            rows = store.list_products(guild_id=qv("guild"), status=qv("status","active"),
                                       limit=int(qv("limit","50")), offset=int(qv("offset","0")))
            self._reply({"ok": True, "products": rows}); return
        if p.path.startswith("/api/products/") and len(p.path.split("/")) == 4:
            pid = p.path.split("/")[-1]
            row = store.get_product(pid)
            if row: self._reply({"ok": True, "product": row})
            else:   self._reply({"ok": False, "error": "not found"}, 404)
            return
        if p.path == "/api/taxonomy":
            rows = store.list_taxonomy(category=qv("category"), provider=qv("provider"),
                                       designable=qv("designable"))
            self._reply({"ok": True, "taxonomy": rows}); return

        # ── the bazaar (read) ──
        if p.path == "/api/clips":
            self._reply({"ok": True, "clips": store.list_clips(qv("clipper"))}); return
        if p.path == "/api/bazaar":
            rows = store.bazaar_feed(guild_id=qv("guild"), limit=int(qv("limit","50")))
            self._reply({"ok": True, "products": rows}); return

        # ── Orders ─────────────────────────────
        if p.path == "/api/orders":
            rows = store.list_orders(guild_id=qv("guild"), status=qv("status"),
                                     buyer_email=qv("buyer"), limit=int(qv("limit","50")), offset=int(qv("offset","0")))
            self._reply({"ok": True, "orders": rows}); return
        if p.path.startswith("/api/orders/") and len(p.path.split("/")) == 4:
            oid = p.path.split("/")[-1]
            row = store.get_order(oid)
            if row: self._reply({"ok": True, "order": row})
            else:   self._reply({"ok": False, "error": "not found"}, 404)
            return

        # ── Network Feed ───────────────────────
        if p.path == "/api/network_feed":
            if not qv("guild"):
                self._reply({"ok": False, "error": "guild query param required"}, 400); return
            feed = store.network_feed(qv("guild"), limit=int(qv("limit","20")))
            self._reply({"ok": True, **feed}); return

        self._reply({"ok": False, "error": "not found"}, 404)

    def do_POST(self):
        p = urlparse(self.path)
        body = _read_body(self) if self.headers.get("Content-Type","").startswith("application/json") else {}

        # ── Guilds ───────────────────────────
        if p.path == "/api/guilds":
            gid = store.create_guild(body.get("slug"), body.get("name"), body.get("tenant_type","custom"),
                                     domain=body.get("domain",""), owner_email=body.get("owner_email",""),
                                     description=body.get("description",""), seo_tags=body.get("seo_tags",[]),
                                     referral_cut_percent=body.get("referral_cut_percent",0),
                                     click_endpoint=body.get("click_endpoint",""))
            self._reply({"ok": True, "guild_id": gid}); return

        # ── Links ──────────────────────────────
        if p.path == "/api/links":
            lid = store.create_link(body.get("from_guild_id"), body.get("to_guild_id"),
                                    body.get("link_type","referral"), terms_json=body.get("terms_json",{}))
            self._reply({"ok": True, "link_id": lid}); return

        # ── Events ─────────────────────────────
        if p.path == "/api/events":
            eid = store.record_event(body.get("guild_id"), body.get("event_type","click"),
                                     body.get("payload",{}), source_url=body.get("source_url",""),
                                     referrer_url=body.get("referrer_url",""),
                                     ip_hash=body.get("ip_hash",""), fingerprint=body.get("fingerprint",""))
            # Auto-route
            routed = store.route_event(eid)
            self._reply({"ok": True, "event_id": eid, **routed}); return

        # ── Routing Rules ──────────────────────
        if p.path == "/api/routing_rules":
            rid = store.create_routing_rule(body.get("source_guild_id"), body.get("event_type"),
                                            body.get("beneficiary_guild_id"), condition=body.get("condition",{}),
                                            priority=body.get("priority",0))
            self._reply({"ok": True, "rule_id": rid}); return

        # ── SEO Mentions ───────────────────────
        if p.path == "/api/seo_mentions":
            mid = store.ingest_mention(body.get("url"), body.get("title",""), body.get("content_snippet",""),
                                       body.get("source_domain",""), guild_tags=body.get("guild_tags",[]),
                                       keywords=body.get("keywords",[]), sentiment=body.get("sentiment","neutral"),
                                       ingest_method=body.get("ingest_method","manual"), raw_html=body.get("raw_html",""))
            self._reply({"ok": True, "mention_id": mid}); return

        # ── SEO Ingestion (RSS / API / Webhook) ─
        if p.path == "/api/seo/ingest":
            r = seoi.process_webhook(body, body.get("guild_id",""), store)
            self._reply(r); return
        if p.path == "/api/seo/rss":
            r = seoi.ingest_rss(body.get("feed_url",""), body.get("guild_id",""), store)
            self._reply(r); return
        if p.path == "/api/seo/api":
            r = seoi.ingest_api(body.get("endpoint",""), body.get("guild_id",""), store,
                                headers=body.get("headers"), method=body.get("method","GET"), body=body.get("body"))
            self._reply(r); return

        # ── Legal Entities ─────────────────────
        if p.path == "/api/legal_entities":
            eid = store.create_legal_entity(body.get("slug"), body.get("legal_name"),
                                            dba_name=body.get("dba_name",""), ein=body.get("ein",""),
                                            entity_type=body.get("entity_type","llc"),
                                            address=body.get("address",""), city=body.get("city",""),
                                            state=body.get("state","MA"), zip=body.get("zip",""),
                                            phone=body.get("phone",""), email=body.get("email",""),
                                            website=body.get("website",""), registered_agent=body.get("registered_agent",""))
            self._reply({"ok": True, "entity_id": eid}); return

        # ── Bindings ───────────────────────────
        if p.path == "/api/bindings":
            bid = store.bind_guild_to_entity(body.get("entity_id"), body.get("guild_id"),
                                             body.get("binding_type","operates_under"))
            self._reply({"ok": True, "binding_id": bid}); return

        # ── Content Posts ──────────────────────
        if p.path == "/api/content_posts":
            pid = store.create_content_post(body.get("guild_id"), body.get("title"),
                content_type=body.get("content_type","blog"), slug=body.get("slug",""),
                excerpt=body.get("excerpt",""), body=body.get("body",""),
                url=body.get("url",""), image_url=body.get("image_url",""),
                tags=body.get("tags",[]), target_guild_ids=body.get("target_guild_ids",[]),
                seo_score=body.get("seo_score",0))
            self._reply({"ok": True, "post_id": pid}); return

        # ── Offers ─────────────────────────────
        if p.path == "/api/offers":
            oid = store.create_offer(body.get("guild_id"), body.get("title"),
                description=body.get("description",""), code=body.get("code",""),
                discount_percent=body.get("discount_percent",0), discount_cents=body.get("discount_cents",0),
                minimum_cents=body.get("minimum_cents",0), target_guild_ids=body.get("target_guild_ids",[]),
                valid_from=body.get("valid_from"), valid_until=body.get("valid_until"),
                redemption_url=body.get("redemption_url",""))
            self._reply({"ok": True, "offer_id": oid}); return

        # ── Newsletters ────────────────────────
        if p.path == "/api/newsletters":
            nid = store.create_newsletter(body.get("guild_id"), body.get("subject"),
                body_html=body.get("body_html",""), body_text=body.get("body_text",""),
                offer_refs=body.get("offer_refs",[]), target_guild_ids=body.get("target_guild_ids",[]),
                status=body.get("status","draft"), sent_at=body.get("sent_at"))
            self._reply({"ok": True, "newsletter_id": nid}); return

        # ── Products ───────────────────────────
        if p.path == "/api/products":
            pid = store.create_product(body.get("guild_id"), body.get("name"),
                sku=body.get("sku",""), description=body.get("description",""),
                price_cents=body.get("price_cents",0), cost_cents=body.get("cost_cents",0),
                image_url=body.get("image_url",""), tags=body.get("tags",[]),
                inventory_count=body.get("inventory_count",0),
                # digital goods (2026-08-18): the deliverable manifest — {files:[...]}
                dropship_payload=body.get("dropship_payload"),
                fulfillment_status=body.get("fulfillment_status", "digital" if body.get("dropship_payload") else "manual"),
                finders_fee_pct=body.get("finders_fee_pct"))
            if body.get("finders_fee_pct") is not None:
                store.set_finders_fee(pid, body.get("finders_fee_pct"))
            self._reply({"ok": True, "product_id": pid}); return

        # ── the bazaar: clip-to-sell (2026-08-18) ──
        if p.path == "/api/clip":
            self._reply(store.clip_product(body.get("product_id"), body.get("clipper_id"))); return
        if p.path == "/api/products/fee":
            self._reply(store.set_finders_fee(body.get("product_id"), body.get("fee_pct"))); return

        # ── Orders ─────────────────────────────
        if p.path == "/api/orders":
            oid = store.create_order(body.get("product_id"), body.get("guild_id"), body.get("buyer_email",""),
                quantity=body.get("quantity",1), unit_price_cents=body.get("unit_price_cents",0),
                referrer_guild_id=body.get("referrer_guild_id"), metadata_json=json.dumps(body.get("metadata",{})))
            # bazaar: record the three-way split when a clip drove the sale
            split = store.order_split(oid, body.get("clipper_id")) if body.get("clipper_id") else None
            self._reply({"ok": True, "order_id": oid, "split": split}); return

        self._reply({"ok": False, "error": "not found"}, 404)

    def do_PATCH(self):
        p = urlparse(self.path)
        body = _read_body(self) if self.headers.get("Content-Type","").startswith("application/json") else {}

        if p.path.startswith("/api/seo_mentions/"):
            mid = p.path.split("/")[-1]
            store.mark_mention_processed(mid)
            self._reply({"ok": True}); return

        self._reply({"ok": False, "error": "not found"}, 404)

    def do_DELETE(self):
        p = urlparse(self.path)
        self._reply({"ok": True, "note": "delete not implemented"})

    def _reply(self, data, status=200):
        body, _, hdrs = _json(data, status)
        self.send_response(status)
        for k, v in hdrs.items(): self.send_header(k, v)
        self.send_header("Content-Length", len(body))
        self.end_headers()
        self.wfile.write(body)

if __name__ == "__main__":
    print(f"[guild_hub] Starting on :{PORT}")
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
