#!/data/Projects/ATLAS/.venv/bin/python3
"""lyv/server.py — ARCHVIZ / Lyv Realty hub backend on :7812.

API surface for properties, media, leads, capture jobs, assessor parcels,
blueprints, and XML context compilation for cross-chat/codebase context targeting.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
ATLAS = ROOT.parents[2]

sys.path.insert(0, str(ROOT))
import property_store
import context_compiler
import orch_client
import intake_pipeline
import onboarding_pipeline
import vote_cache
import agent_pages

DEFAULT_PORT = 7812
VERSION = "0.4.0"


def _json(handler, data: Any, status: int = 200):
    body = json.dumps(data, indent=2, default=str).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    handler.wfile.write(body)


def _read_body(handler) -> bytes:
    length = int(handler.headers.get("Content-Length", "0"))
    return handler.rfile.read(length) if length > 0 else b""


def _parse_body(handler) -> dict:
    body = _read_body(handler)
    if not body:
        return {}
    try:
        return json.loads(body.decode("utf-8"))
    except Exception:
        return {}


def _slugify(s: str) -> str:
    s = s.lower().strip()
    s = re.sub(r"[^a-z0-9-]+", "-", s)
    s = re.sub(r"^-+|-+$", "", s)
    s = re.sub(r"-+", "-", s)
    return s[:48]


def _render_agent_page(page: dict) -> str:
    """Render a personalized agent profile page as HTML."""
    name = page.get("agent_name", "") or "Agent"
    title = page.get("title", "REALTOR®")
    team = page.get("team_name", "Lyv Realty")
    bio = page.get("bio", "") or "Dedicated real estate professional serving the Greater Boston area."
    photo = page.get("photo_url", "") or ""
    phone = page.get("phone", "") or ""
    email = page.get("email", "") or ""
    website = page.get("website", "") or ""
    facebook = page.get("facebook", "") or ""
    instagram = page.get("instagram", "") or ""
    linkedin = page.get("linkedin", "") or ""
    custom = page.get("custom_message", "") or ""
    slug = page.get("slug", "")

    share_url = f"https://lyvrealty.com/agent/{slug}" if slug else "#"
    email_subject = f"Check out my Lyv Realty profile"
    email_body = f"Hi! Here's my Lyv Realty profile: {share_url}"

    social_links = ""
    if facebook:
        social_links += f'<a href="{facebook}" target="_blank" class="social-link fb">📘 Facebook</a>'
    if instagram:
        social_links += f'<a href="{instagram}" target="_blank" class="social-link ig">📷 Instagram</a>'
    if linkedin:
        social_links += f'<a href="{linkedin}" target="_blank" class="social-link li">💼 LinkedIn</a>'

    photo_html = ""
    if photo:
        photo_html = f'''<div class="photo-card" id="photoCard">
      <div class="photo" style="background-image:url({photo})"></div>
      <div class="photo-shine"></div>
    </div>'''
    else:
        photo_html = '<div class="photo placeholder">🏠</div>'

    contact = ""
    if phone:
        contact += f'<a href="tel:{phone}" class="btn-contact">📞 {phone}</a>'
    if email:
        contact += f'<a href="mailto:{email}" class="btn-contact">✉️ {email}</a>'
    if website:
        contact += f'<a href="{website}" target="_blank" class="btn-contact">🌐 {website}</a>'

    custom_html = ""
    if custom:
        custom_html = f'<div class="custom-message">{custom}</div>'

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{name} · {team}</title>
<meta property="og:title" content="{name} · {team}">
<meta property="og:description" content="{bio[:160]}">
<meta property="og:image" content="{photo}">
<meta property="og:url" content="{share_url}">
<style>
:root {{ --g: #c9a227; --bg: #0b0f14; --card: #111820; --text: #dce8f0; --muted: #8aa3b8; }}
* {{ box-sizing:border-box;margin:0;padding:0; }}
body {{ font-family:system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--text);min-height:100vh; }}
.page {{ max-width:600px;margin:0 auto;padding:24px 16px; }}
.card {{ background:var(--card);border:1px solid rgba(201,162,39,.2);border-radius:16px;overflow:hidden;margin-bottom:16px; }}
.photo-card {{ perspective:600px;width:100%;height:280px;position:relative;overflow:hidden; }}
.photo {{ width:105%;height:105%;background-size:cover;background-position:center;background-color:rgba(201,162,39,.1);position:absolute;top:-2.5%;left:-2.5%;transition:transform .15s ease-out;will-change:transform; }}
.photo.placeholder {{ display:flex;align-items:center;justify-content:center;font-size:64px;position:static;width:100%;height:100%; }}
.photo-shine {{ position:absolute;top:0;left:0;width:100%;height:100%;pointer-events:none;background:radial-gradient(ellipse at 50% 50%,rgba(255,255,255,.12) 0%,transparent 60%);opacity:0;transition:opacity .2s; }}
.photo-card:hover .photo-shine {{ opacity:1; }}
.info {{ padding:24px; }}
.info h1 {{ font-size:22px;color:var(--g);margin-bottom:4px; }}
.info .title {{ font-size:13px;color:var(--muted);margin-bottom:4px; }}
.info .team {{ font-size:12px;color:var(--g);margin-bottom:16px; }}
.info .bio {{ font-size:14px;line-height:1.6;color:var(--text);margin-bottom:16px; }}
.contact-row {{ display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px; }}
.btn-contact {{ display:inline-block;background:rgba(201,162,39,.12);border:1px solid rgba(201,162,39,.25);color:var(--g);padding:8px 14px;border-radius:8px;text-decoration:none;font-size:13px;transition:all .15s; }}
.btn-contact:hover {{ background:rgba(201,162,39,.2);border-color:rgba(201,162,39,.45); }}
.social-row {{ display:flex;flex-wrap:wrap;gap:8px; }}
.social-link {{ display:inline-block;background:rgba(140,235,248,.08);border:1px solid rgba(140,235,248,.15);color:var(--muted);padding:6px 12px;border-radius:6px;text-decoration:none;font-size:12px; }}
.social-link:hover {{ border-color:rgba(140,235,248,.35);color:#8cebf8; }}
.custom-message {{ background:rgba(201,162,39,.08);border:1px solid rgba(201,162,39,.2);border-radius:10px;padding:14px;font-size:13px;line-height:1.5;color:var(--g);margin-top:16px; }}
.share-bar {{ display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px; }}
.btn-share {{ background:linear-gradient(180deg,var(--g),#a8861f);border:none;color:#0b0f14;padding:10px 18px;border-radius:8px;font-size:13px;font-weight:600;cursor:pointer;text-decoration:none; }}
.btn-share:hover {{ background:linear-gradient(180deg,#dbb53a,#c9a227); }}
.btn-share.copy {{ background:linear-gradient(180deg,#0f3d4a,#0a2a33);border:1px solid rgba(140,235,248,.25);color:#8cebf8; }}
.footer {{ text-align:center;padding:24px;font-size:11px;color:#5a7a8a; }}
.footer a {{ color:var(--g);text-decoration:none; }}
@media(max-width:480px){{ .photo{{height:200px;}} .info{{padding:16px;}} }}
</style>
</head>
<body>
<div class="page">
  <div class="share-bar">
    <a class="btn-share" href="mailto:?subject={email_subject}&body={email_body}">📧 Email Profile</a>
    <button class="btn-share copy" onclick="copyLink()">📋 Copy Link</button>
    <a class="btn-share copy" href="sms:?body={share_url}">💬 Text</a>
  </div>

  <div class="card">
    {photo_html}
    <div class="info">
      <h1>{name}</h1>
      <div class="title">{title}</div>
      <div class="team">{team}</div>
      <div class="bio">{bio}</div>
      {custom_html}
      <div class="contact-row">{contact}</div>
      <div class="social-row">{social_links}</div>
    </div>
  </div>

  <div class="footer">
    Powered by <a href="https://lyvrealty.com">Lyv Realty</a> · Share this page with your clients
  </div>
</div>
<script>
function copyLink() {{
  navigator.clipboard.writeText('{share_url}').then(() => {{
    const b = document.querySelector('.btn-share.copy');
    b.textContent = '✅ Copied!';
    setTimeout(() => b.textContent = '📋 Copy Link', 2000);
  }});
}}
// 2.5D tilt — a little sugar
(function(){{
  const card = document.getElementById('photoCard');
  const photo = card?.querySelector('.photo');
  const shine = card?.querySelector('.photo-shine');
  if(!card||!photo)return;
  const maxTilt=8;
  card.addEventListener('mousemove',function(e){{
    const r=card.getBoundingClientRect();
    const x=(e.clientX-r.left)/r.width-.5;
    const y=(e.clientY-r.top)/r.height-.5;
    photo.style.transform='scale(1.05) rotateX('+(-y*maxTilt)+'deg) rotateY('+(x*maxTilt)+'deg)';
    if(shine)shine.style.background='radial-gradient(ellipse at '+(50+x*30)+'% '+(50+y*30)+'%,rgba(255,255,255,.12) 0%,transparent 60%)';
  }});
  card.addEventListener('mouseleave',function(){{
    photo.style.transform='scale(1.05) rotateX(0) rotateY(0)';
    if(shine)shine.style.opacity='0';
  }});
}})();
</script>
</body>
</html>"""


def _render_agent_form() -> str:
    """Render the self-service agent profile creation form."""
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Create Your Agent Profile · Lyv Realty</title>
<style>
:root { --g: #c9a227; --bg: #0b0f14; --card: #111820; --text: #dce8f0; --muted: #8aa3b8; }
* { box-sizing:border-box;margin:0;padding:0; }
body { font-family:system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--text);min-height:100vh; }
.page { max-width:520px;margin:0 auto;padding:24px 16px; }
h1 { font-size:20px;color:var(--g);margin-bottom:4px; }
.sub { font-size:12px;color:var(--muted);margin-bottom:20px; }
.card { background:var(--card);border:1px solid rgba(201,162,39,.2);border-radius:16px;padding:24px;margin-bottom:16px; }
label { display:block;font-size:12px;color:var(--muted);margin-bottom:4px;margin-top:14px; }
label:first-child { margin-top:0; }
input, textarea { width:100%;background:rgba(0,0,0,.35);border:1px solid rgba(140,235,248,.15);color:var(--text);padding:10px 12px;border-radius:8px;font-size:14px;font-family:inherit; }
input:focus, textarea:focus { outline:none;border-color:var(--g); }
textarea { resize:vertical;min-height:80px; }
button { width:100%;background:linear-gradient(180deg,var(--g),#a8861f);border:none;color:#0b0f14;padding:14px;border-radius:10px;font-size:16px;font-weight:700;cursor:pointer;margin-top:20px; }
button:hover { background:linear-gradient(180deg,#dbb53a,#c9a227); }
button:disabled { opacity:.5; }
.result { margin-top:16px;padding:14px;border-radius:10px;font-size:13px;line-height:1.5;display:none; }
.result.ok { display:block;background:rgba(74,222,128,.1);border:1px solid rgba(74,222,128,.25);color:#4ade80; }
.result.err { display:block;background:rgba(248,113,113,.1);border:1px solid rgba(248,113,113,.25);color:#f87171; }
.result a { color:var(--g);font-weight:600; }
.how-it-works { font-size:12px;color:var(--muted);line-height:1.6;margin-top:16px; }
.how-it-works b { color:#8cebf8; }
.footer { text-align:center;padding:24px;font-size:11px;color:#5a7a8a; }
.footer a { color:var(--g);text-decoration:none; }
</style>
</head>
<body>
<div class="page">
  <h1>🏠 Create Your Agent Profile</h1>
  <div class="sub">Fill in your details, get a shareable page. Share it with clients, email it, text it.</div>

  <div class="card">
    <form id="form" onsubmit="createPage(event)">
      <label>Full Name *</label>
      <input name="agent_name" required placeholder="Jane Doe">

      <label>Title</label>
      <input name="title" placeholder="REALTOR®" value="REALTOR®">

      <label>Team / Brokerage</label>
      <input name="team_name" placeholder="Lyv Realty" value="Lyv Realty">

      <label>Photo URL</label>
      <input name="photo_url" type="url" placeholder="https://...">

      <label>Bio</label>
      <textarea name="bio" placeholder="A short bio about you and your real estate practice..."></textarea>

      <label>Phone</label>
      <input name="phone" placeholder="555-0100">

      <label>Email</label>
      <input name="email" type="email" placeholder="you@lyvrealty.com">

      <label>Website</label>
      <input name="website" type="url" placeholder="https://yourname.lyvrealty.com">

      <label>Facebook URL</label>
      <input name="facebook" type="url" placeholder="https://facebook.com/...">

      <label>Instagram URL</label>
      <input name="instagram" type="url" placeholder="https://instagram.com/...">

      <label>LinkedIn URL</label>
      <input name="linkedin" type="url" placeholder="https://linkedin.com/...">

      <label>Custom Message</label>
      <textarea name="custom_message" placeholder="Call me for a free home valuation!"></textarea>

      <button type="submit" id="btn">✨ Create My Profile</button>
    </form>
    <div class="result" id="result"></div>
  </div>

  <div class="how-it-works">
    <b>How it works:</b><br>
    <b>1.</b> Fill in your details above<br>
    <b>2.</b> Click <b>Create My Profile</b> — you get a unique URL<br>
    <b>3.</b> Share your page via email, text, or copy link<br>
    <b>4.</b> Come back anytime to update — just use the same name
  </div>

  <div class="footer">
    Powered by <a href="https://lyvrealty.com">Lyv Realty</a>
  </div>
</div>
<script>
async function createPage(e) {
  e.preventDefault();
  const btn = document.getElementById('btn');
  const result = document.getElementById('result');
  btn.disabled = true;
  btn.textContent = 'Creating...';

  const fd = new FormData(e.target);
  const data = {};
  for (const [k,v] of fd.entries()) {
    if (v.trim()) data[k] = v.trim();
  }
  // Auto-generate slug from name
  if (data.agent_name) {
    data.slug = data.agent_name.toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-+|-+$/g,'');
  }

  try {
    const r = await fetch('/lyv/api/agent-pages', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify(data)
    });
    const j = await r.json();
    if (j.ok) {
      const url = '/lyv/agent/' + j.page.slug;
      result.className = 'result ok';
      result.innerHTML = '✅ <b>Profile created!</b><br><br>'
        + 'Your page: <a href="' + url + '">' + url + '</a><br><br>'
        + '<a href="mailto:?subject=Check out my Lyv Realty profile&body=' + encodeURIComponent(window.location.origin + url) + '">📧 Email it</a> &nbsp; '
        + '<a href="#" onclick="navigator.clipboard.writeText(\\'' + window.location.origin + url + '\\');this.textContent=\\'✅ Copied!\\';return false">📋 Copy Link</a> &nbsp; '
        + '<a href="sms:?body=' + encodeURIComponent(window.location.origin + url) + '">💬 Text it</a>';
      btn.textContent = '✅ Created!';
    } else {
      result.className = 'result err';
      result.textContent = '❌ ' + (j.error || 'Unknown error');
      btn.disabled = false;
      btn.textContent = '✨ Create My Profile';
    }
  } catch(err) {
    result.className = 'result err';
    result.textContent = '❌ ' + err.message;
    btn.disabled = false;
    btn.textContent = '✨ Create My Profile';
  }
}
</script>
</body>
</html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[lyv] {self.address_string()} - {fmt % args}")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/health" or path == "/archviz/api/health" or path == "/lyv/api/health":
            _json(self, {"ok": True, "version": VERSION, "port": DEFAULT_PORT, "service": "lyv_hub"})
            return

        # Static pages served through the proxy matrix
        if path in ("/lyv/voter", "/archviz/voter"):
            voter_html = ATLAS / "HUBS" / "lyv" / "web" / "lyv_voter.html"  # moved to tenant dir 2026-08-15
            try:
                body = voter_html.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)
            except FileNotFoundError:
                _json(self, {"error": "voter page not found"}, 404)
            return

        # Property slug pages — full walkthrough + schedule + blueprint + virtual tour
        if path.startswith("/lyv/slug/") or path.startswith("/archviz/slug/"):
            slug = path.split("/")[-1]
            import slug_page
            theme = (qs.get("theme") or [None])[0]
            html = slug_page.render_slug_page(slug, theme=theme)
            if html is None:
                _json(self, {"error": "property not found", "slug": slug}, 404)
                return
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)
            return

        # Agent self-service — creation form (no slug = signup page)
        if path in ("/lyv/agent", "/archviz/agent"):
            html = _render_agent_form()
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)
            return

        # Agent profile pages — render HTML
        if path.startswith("/lyv/agent/") or path.startswith("/archviz/agent/"):
            slug = path.split("/")[-1]
            page = agent_pages.get_page(slug)
            if page is None:
                _json(self, {"error": "agent page not found", "slug": slug}, 404)
                return
            html = _render_agent_page(page)
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)
            return

        # Agent pages API — list
        if path in ("/lyv/api/agent-pages", "/archviz/api/agent-pages"):
            _json(self, {"ok": True, "pages": agent_pages.list_pages()})
            return

        # Agent pages API — get one
        if path.startswith("/lyv/api/agent-pages/") or path.startswith("/archviz/api/agent-pages/"):
            slug = path.split("/")[-1]
            page = agent_pages.get_page(slug)
            if page is None:
                _json(self, {"error": "not found", "slug": slug}, 404)
                return
            _json(self, {"ok": True, "page": page})
            return

        # Vote queue status
        if path in ("/lyv/api/vote/status", "/archviz/api/vote/status"):
            endpoint = qs.get("endpoint", [None])[0]
            _json(self, vote_cache.get_queue_status(endpoint))
            return

        if path in ("/archviz/api/properties", "/lyv/api/properties"):
            filters = {k: v[0] for k, v in qs.items()}
            rows = property_store.search_properties(filters)
            _json(self, {"ok": True, "count": len(rows), "properties": rows})
            return

        if path in ("/archviz/api/facets", "/lyv/api/facets"):
            _json(self, {"ok": True, "facets": property_store.list_facets()})
            return

        if path.startswith("/archviz/api/properties/") or path.startswith("/lyv/api/properties/"):
            # avoid matching sub-routes like /media /blueprints /render /insurance-canary
            parts = path.split("/")
            if len(parts) == 5 and parts[-1] not in ("media", "blueprints", "render", "insurance-canary"):
                slug = parts[-1]
                prop = property_store.get_property(slug)
                if prop is None:
                    _json(self, {"ok": False, "error": "not found"}, 404)
                    return
                _json(self, {"ok": True, "property": prop})
                return

        if (path.startswith("/archviz/api/properties/") or path.startswith("/lyv/api/properties/")) and path.endswith("/media"):
            slug = path.split("/")[-2]
            media = property_store.list_media(slug)
            _json(self, {"ok": True, "slug": slug, "media": media})
            return

        if (path.startswith("/archviz/api/properties/") or path.startswith("/lyv/api/properties/")) and path.endswith("/blueprints"):
            slug = path.split("/")[-2]
            blueprints = property_store.list_blueprints(slug)
            _json(self, {"ok": True, "slug": slug, "blueprints": blueprints})
            return

        if path in ("/archviz/api/leads", "/lyv/api/leads"):
            status = qs.get("status", [None])[0]
            slug = qs.get("slug", [None])[0]
            leads = property_store.list_leads(status=status, slug=slug)
            _json(self, {"ok": True, "count": len(leads), "leads": leads})
            return

        if path in ("/archviz/api/agent/dashboard", "/lyv/api/agent/dashboard"):
            email = qs.get("agent_email", [None])[0]
            _json(self, {"ok": True, "dashboard": property_store.agent_dashboard(email)})
            return

        if path.startswith("/archviz/api/capture/"):
            job_id = int(path.split("/")[-1])
            job = property_store.get_capture_job(job_id)
            if job is None:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            _json(self, {"ok": True, "job": job})
            return

        # assessor / parcel routes
        if path in ("/archviz/api/assessor/parcels", "/lyv/api/assessor/parcels"):
            filters = {k: v[0] for k, v in qs.items()}
            rows = property_store.search_assessor_parcels(filters)
            _json(self, {"ok": True, "count": len(rows), "parcels": rows})
            return

        if path in ("/archviz/api/assessor/towns", "/lyv/api/assessor/towns"):
            filters = {k: v[0] for k, v in qs.items()}
            rows = property_store.list_towns(filters)
            _json(self, {"ok": True, "count": len(rows), "towns": rows})
            return

        if path.startswith("/archviz/api/assessor/parcels/") or path.startswith("/lyv/api/assessor/parcels/"):
            loc_id = path.split("/")[-1]
            parcel = property_store.get_assessor_parcel(loc_id)
            if parcel is None:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            _json(self, {"ok": True, "parcel": parcel})
            return

        if path in ("/archviz/api/blueprints", "/lyv/api/blueprints"):
            blueprint_id = qs.get("id", [None])[0]
            if blueprint_id:
                bp = property_store.get_blueprint(int(blueprint_id))
                if bp is None:
                    _json(self, {"ok": False, "error": "not found"}, 404)
                    return
                _json(self, {"ok": True, "blueprint": bp})
                return
            _json(self, {"ok": False, "error": "id required"}, 400)
            return

        # insurance canary signals
        if path in ("/archviz/api/insurance-canary", "/lyv/api/insurance-canary"):
            status = qs.get("status", [None])[0]
            slug = qs.get("slug", [None])[0]
            owner = qs.get("account_owner_email", [None])[0]
            rows = property_store.list_insurance_canary(status=status, slug=slug, owner_email=owner)
            _json(self, {"ok": True, "count": len(rows), "canaries": rows})
            return

        if path.startswith("/archviz/api/insurance-canary/") or path.startswith("/lyv/api/insurance-canary/"):
            canary_id = int(path.split("/")[-1])
            canary = property_store.get_insurance_canary(canary_id)
            if canary is None:
                _json(self, {"ok": False, "error": "not found"}, 404)
                return
            _json(self, {"ok": True, "canary": canary})
            return

        # customer intake DAG pipeline (read)
        if path in ("/archviz/api/intake", "/lyv/api/intake"):
            rows = intake_pipeline.list_sessions(
                account_owner_email=qs.get("account_owner_email", [None])[0],
                status=qs.get("status", [None])[0],
                intent=qs.get("intent", [None])[0],
                limit=int(qs.get("limit", ["50"])[0]),
            )
            _json(self, {"ok": True, "count": len(rows), "sessions": rows})
            return

        if path.startswith("/archviz/api/intake/") or path.startswith("/lyv/api/intake/"):
            # avoid matching /feedback and /replay sub-routes in GET
            parts = path.split("/")
            if len(parts) == 5 and parts[-1] not in ("feedback", "replay"):
                session_id = parts[-1]
                session = intake_pipeline.get_session(session_id)
                if session is None:
                    _json(self, {"ok": False, "error": "not found"}, 404)
                    return
                _json(self, {"ok": True, "session": session})
                return

        # onboarding workflow (read)
        if path in ("/archviz/api/onboarding", "/lyv/api/onboarding"):
            rows = onboarding_pipeline.list_onboarding_profiles(limit=int(qs.get("limit", ["50"])[0]))
            _json(self, {"ok": True, "count": len(rows), "profiles": rows})
            return

        if path.startswith("/archviz/api/onboarding/") or path.startswith("/lyv/api/onboarding/"):
            # avoid matching /replay sub-route in GET
            parts = path.split("/")
            if len(parts) == 5 and parts[-1] != "replay":
                session_id = parts[-1]
                profile = onboarding_pipeline.get_onboarding_profile(session_id)
                if profile is None:
                    _json(self, {"ok": False, "error": "not found"}, 404)
                    return
                _json(self, {"ok": True, "profile": profile})
                return

        _json(self, {"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        data = _parse_body(self)

        if path in ("/archviz/api/slug_pipeline", "/lyv/api/slug_pipeline"):
            # Address → datamined blueprint → archviz pipeline → shareable slug page.
            # Fire-and-forget: kicks off bin/archviz_slug_pipeline in the background;
            # the GUI shows the slug URL immediately once the property exists.
            import re as _re, subprocess as _sp
            addr = (data.get("address") or "").strip()
            slug = data.get("slug")
            if not addr and not slug:
                _json(self, {"ok": False, "error": "address or slug required"}, 400)
                return
            if slug and not _re.match(r"^[a-z0-9-]{1,120}$", slug):
                _json(self, {"ok": False, "error": "invalid slug"}, 400)
                return
            cmd = [str(ATLAS / "bin" / "archviz_slug_pipeline")]
            if slug:
                cmd.append(slug)
            else:
                cmd += ["--address", addr]
            theme = data.get("theme")
            if theme:
                cmd += ["--theme", theme]
            if data.get("capture"):
                cmd.append("--capture")
            log_path = ATLAS / "logs" / "archviz_slug_pipeline.jsonl"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            _sp.Popen(cmd, stdout=_sp.DEVNULL, stderr=_sp.DEVNULL, cwd=str(ATLAS))
            _json(self, {"ok": True, "started": True,
                         "slug": slug or None,
                         "log": "/logs/archviz_slug_pipeline.jsonl"})
            return

        if path in ("/archviz/api/properties", "/lyv/api/properties"):
            if "slug" not in data and "title" in data:
                data["slug"] = _slugify(data["title"])
            result = property_store.create_property(data)
            if result.get("ok"):
                orch_client.state_change("property_created", data["slug"], {"title": data.get("title"), "loc_id": data.get("loc_id")})
            _json(self, result)
            return

        if (path.startswith("/archviz/api/properties/") or path.startswith("/lyv/api/properties/")) and path.endswith("/media"):
            slug = path.split("/")[-2]
            result = property_store.add_media(slug, data)
            if result.get("ok"):
                orch_client.state_change("media_added", slug, {"media_id": result.get("media_id")})
            _json(self, result)
            return

        if (path.startswith("/archviz/api/properties/") or path.startswith("/lyv/api/properties/")) and path.endswith("/blueprints"):
            slug = path.split("/")[-2]
            data["slug"] = slug
            result = property_store.create_blueprint(data)
            if result.get("ok"):
                orch_client.state_change("blueprint_created", slug, {"blueprint_id": result.get("blueprint_id")})
            _json(self, result)
            return

        if (path.startswith("/archviz/api/properties/") or path.startswith("/lyv/api/properties/")) and path.endswith("/render"):
            slug = path.split("/")[-2]
            # stub: queue 3D render via 3d_dispatch later
            job = property_store.create_capture_job(slug, data.get("input_paths", []))
            orch_client.state_change("render_queued", slug, {"job_id": job.get("job_id")})
            _json(self, {**job, "note": "3D render queued as capture job (stub)"})
            return

        if path in ("/archviz/api/leads", "/lyv/api/leads"):
            result = property_store.create_lead(data)
            if result.get("ok") and data.get("slug"):
                orch_client.state_change("lead_created", data["slug"], {"lead_id": result.get("lead_id")})
            _json(self, result)
            return

        if path in ("/archviz/api/capture", "/lyv/api/capture"):
            slug = data.get("slug")
            input_paths = data.get("input_paths", [])
            result = property_store.create_capture_job(slug, input_paths)
            if result.get("ok") and slug:
                orch_client.state_change("capture_queued", slug, {"job_id": result.get("job_id")})
            _json(self, result)
            return

        if path in ("/archviz/api/context", "/lyv/api/context"):
            spec = data.get("spec", "")
            _json(self, context_compiler.compile_context(spec))
            return

        if path in ("/archviz/api/assessor/parcels", "/lyv/api/assessor/parcels"):
            result = property_store.create_assessor_parcel(data)
            if result.get("ok"):
                orch_client.state_change("assessor_parcel_created", data.get("loc_id"), {"site_addr": data.get("site_addr")})
            _json(self, result)
            return

        if path in ("/archviz/api/assessor/seed", "/lyv/api/assessor/seed"):
            _json(self, property_store.seed_assessor_data())
            return

        if path in ("/archviz/api/blueprints", "/lyv/api/blueprints"):
            result = property_store.create_blueprint(data)
            if result.get("ok"):
                orch_client.state_change("blueprint_created", data.get("slug"), {"blueprint_id": result.get("blueprint_id")})
            _json(self, result)
            return

        # insurance canary signals: listing price + query → home-insurance cross-sell offer
        if (path.startswith("/archviz/api/properties/") or path.startswith("/lyv/api/properties/")) and path.endswith("/insurance-canary"):
            slug = path.split("/")[-2]
            result = property_store.create_insurance_canary(
                slug=slug,
                query=data.get("query") or qs.get("q", [None])[0],
                account_owner_email=data.get("account_owner_email"),
                explicit_price=data.get("listing_price"),
            )
            if result.get("ok"):
                orch_client.state_change("insurance_canary", slug, {
                    "canary_id": result.get("canary_id"),
                    "premium_estimate": result.get("offer", {}).get("premium_estimate"),
                    "discounted_premium": result.get("offer", {}).get("discounted_premium"),
                })
            _json(self, result)
            return

        if path in ("/archviz/api/insurance-canary", "/lyv/api/insurance-canary"):
            result = property_store.create_insurance_canary(
                slug=data.get("slug"),
                query=data.get("query"),
                account_owner_email=data.get("account_owner_email"),
                explicit_price=data.get("listing_price"),
            )
            if result.get("ok"):
                orch_client.state_change("insurance_canary", data.get("slug"), {
                    "canary_id": result.get("canary_id"),
                    "premium_estimate": result.get("offer", {}).get("premium_estimate"),
                    "discounted_premium": result.get("offer", {}).get("discounted_premium"),
                })
            _json(self, result)
            return

        # customer intake DAG pipeline
        if path in ("/archviz/api/intake", "/lyv/api/intake"):
            try:
                result = intake_pipeline.run_pipeline(
                    data,
                    steps=data.get("steps"),
                    max_steps=data.get("max_steps", intake_pipeline.MAX_TRAIN_STEPS),
                )
                orch_client.state_change("intake_completed", result["session_id"], {
                    "intent": result.get("intent"),
                    "branch": result.get("branch"),
                })
                _json(self, {"ok": True, "session": intake_pipeline.session_to_api(result)})
            except ValueError as e:
                _json(self, {"ok": False, "error": str(e)}, 400)
            return

        if (path.startswith("/archviz/api/intake/") or path.startswith("/lyv/api/intake/")) and path.endswith("/feedback"):
            session_id = path.split("/")[-2]
            result = intake_pipeline.add_feedback(session_id, data)
            if result.get("ok"):
                orch_client.state_change("intake_feedback", session_id, {"outcome": data.get("outcome")})
            _json(self, result)
            return

        if (path.startswith("/archviz/api/intake/") or path.startswith("/lyv/api/intake/")) and path.endswith("/replay"):
            session_id = path.split("/")[-2]
            result = intake_pipeline.replay_session(session_id, steps=data.get("steps"))
            if isinstance(result, dict) and result.get("error"):
                _json(self, result, 404)
                return
            _json(self, {"ok": True, "session": intake_pipeline.session_to_api(result)})
            return

        # onboarding workflow (write)
        if path in ("/archviz/api/onboarding", "/lyv/api/onboarding"):
            try:
                result = onboarding_pipeline.run_onboarding(
                    data,
                    steps=data.get("steps"),
                    max_steps=data.get("max_steps", onboarding_pipeline.MAX_TRAIN_STEPS),
                )
                orch_client.state_change("onboarding_completed", result["session_id"], {
                    "email": json.loads(result.get("parsed_entities") or "{}").get("email"),
                    "hubs": list(json.loads(result.get("parsed_entities") or "{}").get("hub_access", {}).keys()),
                })
                _json(self, {"ok": True, "profile": onboarding_pipeline.profile_to_api(result)})
            except ValueError as e:
                _json(self, {"ok": False, "error": str(e)}, 400)
            return

        if (path.startswith("/archviz/api/onboarding/") or path.startswith("/lyv/api/onboarding/")) and path.endswith("/replay"):
            session_id = path.split("/")[-2]
            result = onboarding_pipeline.replay_onboarding(session_id, steps=data.get("steps"))
            if isinstance(result, dict) and result.get("error"):
                _json(self, result, 404)
                return
            _json(self, {"ok": True, "profile": onboarding_pipeline.profile_to_api(result)})
            return

        # Agent pages — create/update
        if path in ("/lyv/api/agent-pages", "/archviz/api/agent-pages"):
            result = agent_pages.create_page(data)
            status = 200 if result.get("ok") else 400
            _json(self, result, status)
            return

        # 1-click Lyv voter — enqueue for rate-limited distribution
        if path in ("/archviz/api/vote", "/lyv/api/vote"):
            endpoint_id = data.get("endpoint", "default")
            result = vote_cache.enqueue(endpoint_id)
            _json(self, {"ok": True, "queued": result, "message": f"Vote queued for {endpoint_id}. Distributed 1/hour."})
            return

        # Vote queue status (also available via GET)
        if path in ("/archviz/api/vote/status", "/lyv/api/vote/status"):
            endpoint = data.get("endpoint")
            _json(self, vote_cache.get_queue_status(endpoint))
            return

        _json(self, {"error": "not found"}, 404)

    def do_PATCH(self):
        parsed = urlparse(self.path)
        path = parsed.path
        data = _parse_body(self)

        if path.startswith("/archviz/api/properties/") or path.startswith("/lyv/api/properties/"):
            parts = path.split("/")
            if len(parts) == 5 and parts[-1] not in ("media", "blueprints", "render"):
                slug = parts[-1]
                result = property_store.update_property(slug, data)
                if result.get("ok"):
                    orch_client.state_change("property_updated", slug, {"fields": list(data.keys())})
                _json(self, result)
                return

        if path.startswith("/archviz/api/leads/") or path.startswith("/lyv/api/leads/"):
            lead_id = int(path.split("/")[-1])
            status = data.get("status")
            result = property_store.update_lead(lead_id, status)
            _json(self, result)
            return

        if path.startswith("/archviz/api/blueprints/") or path.startswith("/lyv/api/blueprints/"):
            blueprint_id = int(path.split("/")[-1])
            result = property_store.update_blueprint(blueprint_id, data)
            _json(self, result)
            return

        if path.startswith("/archviz/api/insurance-canary/") or path.startswith("/lyv/api/insurance-canary/"):
            canary_id = int(path.split("/")[-1])
            result = property_store.update_insurance_canary(canary_id, data)
            if result.get("ok"):
                orch_client.state_change("insurance_canary_updated", str(canary_id), {"status": data.get("status")})
            _json(self, result)
            return

        _json(self, {"error": "not found"}, 404)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path

        # Agent pages — delete
        if path.startswith("/lyv/api/agent-pages/") or path.startswith("/archviz/api/agent-pages/"):
            slug = path.split("/")[-1]
            _json(self, agent_pages.delete_page(slug))
            return

        if path.startswith("/archviz/api/properties/") or path.startswith("/lyv/api/properties/"):
            parts = path.split("/")
            if len(parts) == 5 and parts[-1] not in ("media", "blueprints", "render"):
                slug = parts[-1]
                result = property_store.delete_property(slug)
                if result.get("ok"):
                    orch_client.state_change("property_deleted", slug, {})
                _json(self, result)
                return

        if path.startswith("/archviz/api/media/") or path.startswith("/lyv/api/media/"):
            media_id = int(path.split("/")[-1])
            _json(self, property_store.delete_media(media_id))
            return

        if path.startswith("/archviz/api/blueprints/") or path.startswith("/lyv/api/blueprints/"):
            blueprint_id = int(path.split("/")[-1])
            _json(self, property_store.delete_blueprint(blueprint_id))
            return

        _json(self, {"error": "not found"}, 404)


def serve(port: int = DEFAULT_PORT):
    property_store.init_schema()
    property_store.seed_assessor_data()
    vote_cache.start_distributor()
    orch_client.service_start(port)
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"[lyv] serving on http://127.0.0.1:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[lyv] shutting down")
        vote_cache.stop_distributor()
        server.shutdown()


def main():
    ap = argparse.ArgumentParser(description="Lyv/ARCHVIZ hub backend")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    serve(args.port)


if __name__ == "__main__":
    main()
