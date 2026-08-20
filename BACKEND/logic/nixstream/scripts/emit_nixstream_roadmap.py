#!/data/Projects/ATLAS/.venv/bin/python3
"""emit_nixstream_roadmap.py — push the full guilds/nixstream/insurance/social
hub roadmap to DCC as `kind=intent` (and `kind=checkpoint` for done items).

One claim per planned build item, with full 5W body. Idempotent on rerun.

Per the spec (verbatim):
  - ALL sites are nixstring websites (no apex-domain exceptions)
  - Logged-in dashboards = nixstring-onboarded; each gets `@nixstring.com` email
  - Feed primitive = `nixstream` (full social graph)
  - catfood + catoose + insurance + lennox + 3xonnel all brought together via
    lennox insurance company + 3xonnel.com (insurance → lennoxrisk login)
  - Per-hub: blog, deals, agents database, realtors partnerships, property
    search tools, newsletter — ALL impeccably designed
  - Local insurance agent scrapes local news + police blog + fire blog +
    disaster feeds to ride SEO
  - Data ingestion (real estate, landlord, relator, interior design, archviz,
    3D) is the substrate that makes the process "as social interaction"
  - Brao generalized encompass — north star for all of ATLAS

USAGE:
  BACKEND/logic/nixstream/scripts/emit_nixstream_roadmap.py

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations
import json, os, subprocess, sys
from datetime import datetime, timezone

DCC = "/data/Projects/ATLAS/bin/dcc"
ENV = {**os.environ, "DCC_AGENT": "nixstring_social_builder"}
NOW = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

# ─────────────────────────────────────────────────────────────────────
# Categories
# ─────────────────────────────────────────────────────────────────────
ITEMS = [
    # ──── A. Foundation: "@nixstring.com" email minting + nixstring auth ────
    ("intent", "foundation/email_minting", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "@nixstring.com email minting on signup",
        "why": "every onboarded dashboard = a nixstring-onboarded entity with a @nixstring.com email (per spec)",
        "where_loc": "BACKEND/api/nixstring_intake/server.py + nixstring_webmail/mail_store.py",
        "when_iso": NOW,
        "plan_steps": [
            "on POST /api/tenants → mint <slug>@nixstring.com mailbox via nixstring_webmail",
            "row mailbox_kind='domain_named', tenant_id set",
            "Postmark send-from rewrites to <slug>@nixstring.com",
            "DCC claim kind=signup with body.email",
        ],
        "blocked_by": "needs nixstring_intake :7831 (MEGA-PLAN c2) + per-tenant subdomains (c4)",
    }),
    ("intent", "foundation/oauth_passport", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "nixstring passport — single OAuth surface across all *.nixstring.com sites",
        "why": "logged-in dashboards all share one nixstring identity; pass tokens across subdomains via cookie domain=.nixstring.com",
        "where_loc": "BACKEND/api/nixstring_auth/server.py + BACKEND/auth/passport.py",
        "when_iso": NOW,
        "plan_steps": [
            "mint session_id on POST /api/auth/login",
            "HMAC-signed JWT cookie with sub=<user_id>, aud=<hub>, exp",
            "publish JWKS at /.well-known/jwks.json",
            "all *.nixstring.com backends verify via shared secret",
        ],
    }),

    # ──── B. nixstream — full social graph ────
    ("intent", "nixstream/store", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "nixstream SQLite store: posts, reactions, threads, follows, blocks, recommendations",
        "why": "feed primitive for all sites (the spec calls this 'nixstream')",
        "where_loc": "BACKEND/logic/nixstream/nixstream_store.py → stores/nixstream.sqlite",
        "when_iso": NOW,
        "schema": {
            "posts": "(id, author_email, hub, body, media_json, kind, parent_id, thread_root_id, created_at)",
            "reactions": "(post_id, user_email, kind [like|love|sad|wow|fire|clap], created_at)",
            "follows": "(follower_email, followee_email, kind [follow|mute|block], created_at)",
            "media": "(post_id, src [local|s3|nixstring_assets], url, alt, width, height)",
            "views": "(post_id, user_email, dwell_ms, created_at)",
            "recommendations": "(user_email, post_id, score, reason, computed_at)",
        },
    }),
    ("intent", "nixstream/api_server", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "nixstream HTTP server (port 7850) — full social graph endpoints",
        "why": "all sites POST/GET from this; cross-guild feed aggregator",
        "where_loc": "BACKEND/api/nixstream/server.py",
        "when_iso": NOW,
        "endpoints": [
            "POST /api/nixstream/post {author_email, hub, body, media[], kind}",
            "GET  /api/nixstream/feed?user_email=&hub=&before=&limit= (chronological + rec-blend)",
            "POST /api/nixstream/{post_id}/react {user_email, kind}",
            "POST /api/nixstream/{post_id}/reply {author_email, body}",
            "POST /api/nixstream/follow {follower_email, followee_email}",
            "POST /api/nixstream/block {user_email, blocked_email}",
            "GET  /api/nixstream/recommend?user_email= (top-N by simple co-occurrence + recency)",
            "GET  /api/nixstream/thread/{root_id} (full thread tree)",
            "POST /api/nixstream/upload (multipart media → local + nixstring_assets link)",
        ],
    }),
    ("intent", "nixstream/recommendation_engine", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "nixstream recommendation engine — co-occurrence + dwell time + hub affinity",
        "why": "Full social graph needs ranking; using cheap local heuristics first, free-local default per doctrine",
        "where_loc": "BACKEND/logic/nixstream/recommend.py",
        "when_iso": NOW,
        "algorithms": [
            "v1: score = 0.5*follow_score + 0.3*co_occurrence + 0.2*recency",
            "v2 (later): dwell-time-weighted via views table",
            "v3 (later): LLM rerank via ollama qwen3.5:0.8b on user recent posts",
        ],
    }),
    ("intent", "nixstream/threading", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "nixstream threading — reply tree with parent_id + thread_root_id",
        "why": "posts are discussion threads, not flat list items",
        "where_loc": "BACKEND/logic/nixstream/threads.py",
        "when_iso": NOW,
    }),
    ("intent", "nixstream/moderation", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "nixstream moderation — block/mute + DCC kind=moderation claim on every flag",
        "why": "social graphs decay without moderation; admin dashboard surfaces flagged posts",
        "where_loc": "BACKEND/logic/nixstream/moderation.py + FRONTEND/web/nixstream/admin.html",
        "when_iso": NOW,
    }),

    # ──── C. Guilds + per-hub scaffolds ────
    ("intent", "guilds/membership_model", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Guild membership model — every onboarded site = a guild, member = a user_email",
        "why": "every nixstring site has its own guild; cross-guild feed = the nixstream",
        "where_loc": "BACKEND/logic/guilds/guild_store.py → stores/guilds.sqlite",
        "when_iso": NOW,
        "schema": {
            "guilds": "(slug, owner_email, hub_kind, created_at, branding_json)",
            "memberships": "(guild_slug, user_email, role [owner|admin|agent|customer], tier [free|paid], joined_at)",
            "guild_settings": "(guild_slug, blog_enabled, deals_enabled, agents_enabled, newsletter_enabled, seo_scraper_enabled)",
        },
        "default_guilds": ["lennox", "3xonnel", "homerender3d", "lyv", "catfood", "catoose", "guilds"],
    }),
    ("intent", "guilds/blog_engine", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Guild blog engine — Markdown + media + SEO + RSS",
        "why": "every hub has a blog (per spec); blogs ride SEO + power the local-news scraper",
        "where_loc": "BACKEND/logic/guilds/blog.py + FRONTEND/web/guild/<slug>/blog.html",
        "when_iso": NOW,
        "plan_steps": [
            "posts table: (guild_slug, slug, title, body_md, hero_media, author_email, published_at, seo_meta)",
            "RSS feed at /guild/<slug>/blog/rss.xml",
            "sitemap.xml per guild",
            "OG + Twitter cards auto-generated",
        ],
    }),
    ("intent", "guilds/deals_engine", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Guild deals engine — limited-time offers + cross-guild reposts to nixstream",
        "why": "every hub has deals (per spec); deal created → reposts as a nixstream post (kind=deal)",
        "where_loc": "BACKEND/logic/guilds/deals.py + FRONTEND/web/guild/<slug>/deals.html",
        "when_iso": NOW,
        "plan_steps": [
            "deals table: (guild_slug, slug, title, body, expires_at, terms, cta_url)",
            "on create → POST to nixstream with kind='deal'",
            "on expire → POST to nixstream with kind='deal_expired' (so timeline stays honest)",
        ],
    }),
    ("intent", "guilds/agents_database", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Guild agents database — local insurance agents, realtors, partners",
        "why": "every hub has an agents database (per spec); surfaces in search + blog bylines + deals",
        "where_loc": "BACKEND/logic/guilds/agents.py + stores/guilds_agents.sqlite",
        "when_iso": NOW,
        "schema": {
            "agents": "(id, guild_slug, name, license_no, email, phone, city, state, zip, bio_md, specialties_json, photo_url, source_url, scraped_at)",
            "specialties": "['auto', 'home', 'commercial', 'life', 'rental', 'umbrella', 'cat_food', 'dog_food'] (where applicable per guild)",
        },
    }),
    ("intent", "guilds/property_search", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Guild property search — geo + price + beds/baths + listing_id, with map view",
        "why": "realtor partnerships + property search tools per spec",
        "where_loc": "BACKEND/logic/guilds/property.py + FRONTEND/web/guild/<slug>/search.html",
        "when_iso": NOW,
        "datasource": "Regrid footprint + MLS scraper + lyv_listings existing assets (per ATLAS/CLAUDE.md)",
    }),
    ("intent", "guilds/newsletter", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Guild newsletter engine — weekly digest auto-generated from blog + deals + local news",
        "why": "every hub has a newsletter (per spec); doubles as retention + SEO + nixstream post source",
        "where_loc": "BACKEND/logic/guilds/newsletter.py",
        "when_iso": NOW,
        "plan_steps": [
            "subscribers table: (guild_slug, email, freq [weekly|monthly], since)",
            "weekly job (Sunday 06:00): collect week's posts + deals + 3 local-news items",
            "send via Postmark (nixstring_webmail relay)",
            "post to nixstream as kind='newsletter'",
        ],
    }),

    # ──── D. SEO ingestion: local police + fire + disaster + news ────
    ("intent", "seo/rss_scraper", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Local RSS scraper — police blotter, fire reports, city news, weather alerts",
        "why": "per spec: scrape local police/fire/local news to ride SEO + power blog content",
        "where_loc": "BACKEND/logic/seo/rss_scraper.py + stores/seo_corpus.sqlite",
        "when_iso": NOW,
        "sources": {
            "police": "city/<slug>/police-bulletin.rss + https://spotcrime.com + crimemapping.com",
            "fire": "city/<slug>/fire-dept.rss + nfpa.org regional feeds",
            "disaster": "fema.gov + weather.gov alerts.rss + ready.gov",
            "news": "city/<slug>/news.rss + patch.com/<city> + nextdoor API (if authorized)",
        },
        "rate_limit": "10s per source, jitter ±3s, respect robots.txt",
    }),
    ("intent", "seo/blog_recycler", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Auto-blog generator — turn scraped items into per-city blog posts via ollama",
        "why": "per spec: 'use disaster to ride seo' — local-blog SEO at scale",
        "where_loc": "BACKEND/logic/seo/blog_recycler.py",
        "when_iso": NOW,
        "llm_default": "ollama qwen3.5:0.8b (free-local)",
        "prompt_template": (
            "You are a local news editor. Given these {N} scraped items for "
            "{city}/{state}, write a 600-word blog post that (a) summarizes "
            "the most important, (b) gives 3 actionable safety tips, "
            "(c) cites every source URL. Keep tone professional. "
            "End with: 'Provided by <guild_name> — your local nixstring hub.'"
        ),
    }),
    ("intent", "seo/sitemap_generator", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Per-guild sitemap.xml + sitemap-news.xml auto-generator",
        "why": "SEO + Google News indexing for every guild's blog",
        "where_loc": "BACKEND/logic/seo/sitemap.py",
        "when_iso": NOW,
        "endpoints": ["/guild/<slug>/sitemap.xml", "/guild/<slug>/sitemap-news.xml"],
    }),

    # ──── E. Insurance hub consolidation (lennoxrisk) ────
    ("intent", "lennox/customer_form", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "lennoxrisk.com login form — admin + customer form (per spec: 'this can be a form because its admin into the io with customers')",
        "why": "per spec: all insurance business routes to lennoxrisk login",
        "where_loc": "FRONTEND/web/lennoxrisk/login.html + BACKEND/api/lennoxrisk/auth.py",
        "when_iso": NOW,
        "plan_steps": [
            "form fields: email (any), password (admin only), magic-link (customer)",
            "POST /api/lennoxrisk/login → set httpOnly cookie (nixstring passport)",
            "POST /api/lennoxrisk/customer-inquiry → POST to nixstring_intake (kind=quote_request)",
        ],
    }),
    ("intent", "lennox/cross_hub_addon", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "3xonnel.com addon-on-guild-page — auto-shown when users log in to any nixstring site",
        "why": "per spec: 'this can be a form because its admin into the io with customers' → insurance offerings surface everywhere",
        "where_loc": "FRONTEND/web/guild/<slug>/insurance_addon.html (server-rendered fragment)",
        "when_iso": NOW,
        "plan_steps": [
            "server-side include — every guild page checks if user is logged in",
            "if yes → render insurance addon top-of-page with personalized quote CTA",
            "tracks views → emit DCC kind=state with what=insurance_addon_viewed",
        ],
    }),

    # ──── F. Design system — impeccable + professional standard ────
    ("intent", "design/system_v2", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Design system v2 — every guild page renders impeccably + professionally",
        "why": "per spec: 'designed by the way we interact the data ingestion'",
        "where_loc": "FRONTEND/design_system_v2/{tokens.css, components/, themes/}",
        "when_iso": NOW,
        "principles": [
            "every page = 12-col grid, max 1280px content",
            "system font stack with CMU Serif fallback for blog body",
            "soft frosted-glass navbar (existing theme2077 extended)",
            "no emoji icons — lucide / tabler / heroicons only",
            "every CTA has a real microinteraction",
            "per-page OG image generated from a deterministic SVG template",
        ],
    }),
    ("intent", "design/templates", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Per-hub design templates — lennox, 3xonnel, homerender3d, lyv, catfood, catoose",
        "why": "each hub has its own color accent + hero treatment but shares the same primitives",
        "where_loc": "FRONTEND/templates/<hub>/{hero,cta,footer,blog_card,deal_card,agent_card}.html",
        "when_iso": NOW,
    }),

    # ──── G. Data ingestion as social interaction ────
    # Per spec: 'real estate, landlord, relator, interior design, 3D archviz'
    # is the substrate that 'makes the process as social interaction'.
    ("intent", "ingest/real_estate_to_nixstream", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Real estate ingestion → nixstream posts (kind='listing' or 'open_house')",
        "why": "per spec: real estate data is social substrate; agents post listings via nixstream",
        "where_loc": "BACKEND/logic/ingest/real_estate.py → nixstream API",
        "when_iso": NOW,
        "data_sources": "Regrid footprint + lyv_listings + MLS scraper",
    }),
    ("intent", "ingest/landlord_to_nixstream", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Landlord ingestion → nixstream posts (kind='rental_available')",
        "why": "per spec: landlord data is social substrate",
        "where_loc": "BACKEND/logic/ingest/landlord.py → nixstream API",
        "when_iso": NOW,
    }),
    ("intent", "ingest/realtor_partner_to_nixstream", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Realtor partnership ingestion → nixstream posts (kind='agent_promo' or 'just_listed')",
        "why": "per spec: realtor partnerships",
        "where_loc": "BACKEND/logic/ingest/realtor.py → nixstream API",
        "when_iso": NOW,
    }),
    ("intent", "ingest/interior_design_to_nixstream", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Interior design ingestion → nixstream posts (kind='design_tip' or 'before_after')",
        "why": "per spec: interior design is social substrate",
        "where_loc": "BACKEND/logic/ingest/interior_design.py → nixstream API",
        "when_iso": NOW,
    }),
    ("intent", "ingest/3d_archviz_to_nixstream", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "3D archviz ingestion → nixstream posts (kind='render' or 'walkthrough')",
        "why": "per spec: 3D archviz is social substrate; render_frames.py → recipe_id → walkthrough",
        "where_loc": "BACKEND/logic/ingest/archviz.py → nixstream API",
        "when_iso": NOW,
        "data_sources": "MEGA-PLAN archviz + bin/blender_dispatch + ComfyUI recipes",
    }),
    ("intent", "ingest/brao_generalize", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "brao — generalize the social-ingest pattern across every domain",
        "why": "per spec: 'brao generalized encompass — for all to have north star on'",
        "where_loc": "BACKEND/logic/brao/ (new module)",
        "when_iso": NOW,
        "plan_steps": [
            "define `IngestAdapter` interface: scrape/parse/normalize/post_to_nixstream",
            "ship 6 adapters (real_estate, landlord, realtor, interior_design, 3d_archviz, insurance_news)",
            "bin/brao run --adapter=real_estate --hub=lennox",
            "every adapter emits DCC kind=intake with body=counts",
        ],
    }),

    # ──── H. Hub surface (each is a nixstring site) ────
    ("intent", "hubs/catfood", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "catfood hub — pet supplies as a nixstring site (cat food + supplies)",
        "why": "per spec: catfood is one of the hubs brought together via lennox + 3xonnel",
        "where_loc": "HUBS/catfood/ + FRONTEND/web/guild/catfood/",
        "when_iso": NOW,
    }),
    ("intent", "hubs/catoose", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "catoose hub — bird seed + supplies as a nixstring site",
        "why": "per spec: catoose is one of the hubs brought together via lennox + 3xonnel",
        "where_loc": "HUBS/catoose/ + FRONTEND/web/guild/catoose/",
        "when_iso": NOW,
    }),
    ("intent", "hubs/lennox", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "lennox insurance hub (lennoxrisk.com is the customer-facing apex)",
        "why": "per spec: all insurance business → lennoxrisk login",
        "where_loc": "HUBS/lennox/ (existing) + FRONTEND/web/lennoxrisk/",
        "when_iso": NOW,
        "existing": "BACKEND/logic/lennox/ already has intake_store + form_extract + dag_predict + onboard_store + server",
    }),
    ("intent", "hubs/3xonnel", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "3xonnel hub — cross-domain social/agent/broker layer",
        "why": "per spec: 3xonnel.com is the addon-on-guild-page hub",
        "where_loc": "HUBS/3xonnel/ (existing BACKEND/logic/3xonnel/) + FRONTEND/web/3xonnel/",
        "when_iso": NOW,
    }),
    ("intent", "hubs/homerender3d", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "homerender3d hub — ArchViz + property walkthrough + realtor listings",
        "why": "per spec: 3D archviz + realtor partnerships",
        "where_loc": "HUBS/homerender3d/ + FRONTEND/web/homerender3d/",
        "when_iso": NOW,
        "existing": "BACKEND/api/homerender3d/:7815 + BACKEND/logic/homerender3d/archviz_store.py",
    }),
    ("intent", "hubs/lyv", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "lyv hub — realty / homeowner OS / property search",
        "why": "per spec: real estate + landlord + property search substrate",
        "where_loc": "HUBS/lyv/ + FRONTEND/web/lyv/",
        "when_iso": NOW,
        "existing": "BACKEND/api/lyv_server/:7812 already in proxy_matrix",
    }),

    # ──── I. Per-user dashboards (impeccable design) ────
    ("intent", "dashboards/customer", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Customer dashboard at <slug>.nixstring.com/dashboard",
        "why": "every onboarded customer gets a personal dashboard",
        "where_loc": "FRONTEND/web/dashboard/index.html",
        "when_iso": NOW,
        "widgets": ["saved searches", "active quotes", "nixstream mentions", "deals claimed", "newsletter status"],
    }),
    ("intent", "dashboards/agent", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Agent dashboard — manage listings, blog posts, deals, agents roster",
        "why": "agents need a workspace; spec mentions realtors + insurance agents",
        "where_loc": "FRONTEND/web/dashboard/agent.html",
        "when_iso": NOW,
        "widgets": ["listings pipeline", "post composer", "deal scheduler", "agent roster", "scraper status", "analytics"],
    }),
    ("intent", "dashboards/admin", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Admin dashboard — guild owner view of everything",
        "why": "spec: 'admin into the io with customers'",
        "where_loc": "FRONTEND/web/dashboard/admin.html",
        "when_iso": NOW,
        "widgets": ["guild members", "DCC open conflicts", "scraper health", "nixstream moderation queue", "newsletter stats", "billing"],
    }),

    # ──── J. Dev loop + observability ────
    ("intent", "obs/nixstream_dashboard", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "nixstream health dashboard — counts + DCC stream",
        "why": "north star observability; spot decay early",
        "where_loc": "FRONTEND/web/nixstream/health.html",
        "when_iso": NOW,
    }),
    ("intent", "obs/dcc_archviz_extension", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Extend agent_snake TUI to show nixstream + guild claims",
        "why": "TUI is the operator's view of DCC; needs the new lanes",
        "where_loc": "BACKEND/logic/agent_snake/tui_grid.py",
        "when_iso": NOW,
    }),

    # ──── K. Verification + north star ────
    ("checkpoint", "north_star/documented", {
        "status": "done", "who": "nixstring_social_builder",
        "what": "North star documented — 'brao generalized encompass for all to have north star on'",
        "why": "the brao principle: every domain has a social substrate so ATLAS becomes 'as social interaction'",
        "where_loc": "/home/tom/.claude/plans/starry-booping-koala.md + DCC intent claims below",
        "when_iso": NOW,
        "north_star_principle": "Every byte ingested becomes a nixstream post. Every hub has its own guild. Every guild routes insurance via lennoxrisk. Every customer gets a @nixstring.com email. Every scrape rides SEO.",
    }),

    # ──── L. Chain button — universal pin/grab (added 2026-07-27) ────
    ("intent", "chain/button_primitive", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Chain button — universal top-right-corner pin/grab primitive on every ATLAS app",
        "why": "per spec: 'every app that does not have the chain button — all cards that are passed have a chain top right corner. that chain button is a post grabber and pinning it to your own bucket (place of saved content) or your nix (your posts that go to the feed available to all)'",
        "where_loc": "_NIXSTRING_BROWSER/.nixstring_shell/basement/chain_button.js (new) + injected into every chrome shelf + every FRONTEND/web page",
        "when_iso": NOW,
        "spec": {
            "position": "fixed top-right corner of every app page",
            "icon": "🔗 / chainlink",
            "states": ["idle (gray)", "grabbing (pulse purple)", "pinned (green)", "posting (blue)"],
            "click_behavior": "grab current viewport context (URL + DOM signature + payload) and pin to user bucket",
        },
        "ux_modes": [
            "left-click → pin to bucket (private saved content)",
            "right-click → 'pin + post to nix' (publishes a nixstream post visible to all)",
            "shift-click → pin to bucket + share link",
        ],
    }),
    ("intent", "chain/bucket_store", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "User bucket store — pinned items per @nixstring.com user",
        "why": "every chain-button click saves to the user's bucket; bucket is the 'saved content' primitive",
        "where_loc": "BACKEND/logic/nixstream/bucket_store.py → stores/nixstream_buckets.sqlite",
        "when_iso": NOW,
        "schema": {
            "bucket_items": "(id, user_email, kind [pin|repost|nix_post], source_url, source_payload_json, pinned_at, pinned_via, nixstream_post_id)",
            "shares": "(bucket_item_id, share_token, expires_at, click_count)",
        },
        "endpoints": [
            "POST /api/nixstream/bucket/pin {user_email, url, payload}",
            "GET  /api/nixstream/bucket?user_email=&kind=",
            "DELETE /api/nixstream/bucket/{id}",
            "POST /api/nixstream/bucket/{id}/post-to-nix {user_email}",
            "POST /api/nixstream/bucket/{id}/share",
        ],
        "rows_to_dcc": "every pin → kind=state claim with what=chain_pinned; every post-to-nix → kind=annotation",
    }),
    ("intent", "chain/cross_app_injection", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Cross-app chain button injection — every chrome shelf, every hub page, every /api/* call surface",
        "why": "per spec: 'every app that does not have the chain button' — it must be universal, not opt-in per app",
        "where_loc": "FRONTEND/web/_shared/chain_button.html (new shared partial) + inject into chrome.html + every FRONTEND/web/*.html",
        "when_iso": NOW,
        "injection_points": [
            "_NIXSTRING_BROWSER/.nixstring_shell/chrome.html — top-right corner of chrome frame",
            "every FRONTEND/web/*.html (nixstream.html, nixstring_webmail.html, lennox_*.html, 3xonnel_*.html, homerender3d_*.html, lyv_*.html, nixi_annotate.html)",
            "every BACKEND/api/*/static/ if it serves HTML",
            "every hub page rendered by /guild/<slug>/*",
        ],
        "implementation": "single <script src='/_shared/chain_button.js' async></script> + the JS auto-mounts the button on DOMContentLoaded unless the app calls `chainButton.unmount()`",
    }),

    # ──── M. Existing intent items re-affirmed (no new items, but anchors) ────
    ("intent", "foundation/chain_passport_link", {
        "status": "pending", "who": "nixstring_social_builder",
        "what": "Chain button requires nixstring passport (oauth_passport) for attribution",
        "why": "every pin must be attributed to a @nixstring.com identity; blocked_by oauth_passport",
        "where_loc": "BACKEND/api/nixstream/server.py → middleware checks passport session",
        "when_iso": NOW,
        "blocked_by": "foundation/oauth_passport",
    }),
]


def emit(kind, scope, body):
    r = subprocess.run(
        [DCC, "claim", kind, scope, json.dumps(body)],
        capture_output=True, text=True, env=ENV, timeout=30,
    )
    ok = r.returncode == 0
    last = (r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "") or r.stderr.strip()
    return ok, last[:90]


def main():
    # Register the planning agent (idempotent UPSERT)
    subprocess.run(
        [DCC, "register", "nixstring_social_builder", "system",
         "nixstring social builder — guilds/nixstream/insurance/social hub roadmap"],
        capture_output=True, text=True, env=ENV, timeout=30,
    )

    done = 0
    fail = 0
    for kind, scope, body in ITEMS:
        ok, last = emit(kind, scope, body)
        print(f"  {'OK' if ok else 'XX'}  {kind:11s} {scope:50s} {last}")
        if ok:
            done += 1
        else:
            fail += 1
    print(f"\n{'-' * 78}\n{ITEMS[0][0]} claims: {done} ok, {fail} failed (of {len(ITEMS)} items)")
    print(f"viewable via: bin/dcc claims nixstring_social_builder")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())