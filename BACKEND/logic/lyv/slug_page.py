#!/data/Projects/ATLAS/.venv/bin/python3
"""slug_page.py — property slug page renderer.

Renders a complete property slug page with:
  Pass 1 — camera walkthrough video + 3D model viewer + AI listing + doc submission
  Pass 2 — schedule / booking slots
  Pass 3 — 3D blueprint (floor plan render)
  Pass 4 — 3D virtual tour (walkthrough play.html embed)
  Pass 5 — contractor portal (doc approval)

Consumed by lyv/server.py at GET /lyv/slug/{slug}
Also callable standalone: python3 slug_page.py <slug>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
ATLAS = ROOT.parents[2]

sys.path.insert(0, str(ROOT))
import property_store


def _esc(s: str) -> str:
    """Minimal HTML escape."""
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


# ── realtor themes ─────────────────────────────────────────────────────────
# Each theme fills the :root CSS variable set. `?theme=<name>` on the slug URL
# selects one; `classic` is the default. Realtor branding = pick a theme, copy
# the themed link, share.
THEMES = {
    "classic": {  # navy + gold (default)
        "navy": "#090F1D", "navy-mid": "#0D1628", "navy-card": "#111E35", "navy-lift": "#162340",
        "gold": "#C9A84C", "gold-light": "#E2C478", "gold-dim": "rgba(201,168,76,.3)", "gold-glow": "rgba(201,168,76,.09)",
        "cream": "#F2EDE4", "cream-mid": "#C8BFA8", "cream-dim": "#7A7268",
        "ok": "#4DB87A", "pending": "#E2C478",
    },
    "coastal": {  # deep teal + sand
        "navy": "#061A1E", "navy-mid": "#0A252B", "navy-card": "#0E3038", "navy-lift": "#143C46",
        "gold": "#3ED0C8", "gold-light": "#7CE4DD", "gold-dim": "rgba(62,208,200,.3)", "gold-glow": "rgba(62,208,200,.09)",
        "cream": "#EFF7F4", "cream-mid": "#BAD2CC", "cream-dim": "#62807A",
        "ok": "#4DB87A", "pending": "#7CE4DD",
    },
    "ruby": {  # charcoal + realtor red
        "navy": "#141114", "navy-mid": "#1C171C", "navy-card": "#241E24", "navy-lift": "#2D262D",
        "gold": "#E04B5A", "gold-light": "#F07A85", "gold-dim": "rgba(224,75,90,.3)", "gold-glow": "rgba(224,75,90,.09)",
        "cream": "#F5EFEF", "cream-mid": "#CDBCBE", "cream-dim": "#7E686B",
        "ok": "#4DB87A", "pending": "#F07A85",
    },
    "forest": {  # evergreen + brass
        "navy": "#0B1410", "navy-mid": "#101D16", "navy-card": "#15251C", "navy-lift": "#1B2F24",
        "gold": "#B4A05A", "gold-light": "#D3C082", "gold-dim": "rgba(180,160,90,.3)", "gold-glow": "rgba(180,160,90,.09)",
        "cream": "#EDF2E9", "cream-mid": "#BCC8B4", "cream-dim": "#68785F",
        "ok": "#4DB87A", "pending": "#D3C082",
    },
}


def _theme_vars(theme: str | None) -> str:
    t = THEMES.get(theme or "", THEMES["classic"])
    return " ".join(
        f"--{k}:{v};" if k not in ("gold-dim", "gold-glow") else f"--{k}:{v};"
        for k, v in t.items()
    )


def render_slug_page(slug: str, theme: str | None = None) -> str | None:
    """Render a complete property slug page as HTML. Returns None if property not found."""
    prop = property_store.get_property(slug)
    if prop is None:
        return None

    # ── extract property fields ──────────────────────────────────────────
    title = prop.get("title") or f"Property: {slug}"
    address = prop.get("address") or ""
    city = prop.get("city") or ""
    state = prop.get("state") or ""
    zip_code = prop.get("zip") or ""
    full_addr = f"{address}, {city} {state} {zip_code}".strip(", ")
    price = prop.get("price") or 0
    beds = prop.get("beds") or 0
    baths = prop.get("baths") or 0
    sqft = prop.get("sqft") or 0
    lot_size = prop.get("lot_size") or ""
    description = prop.get("description") or ""
    agent_name = prop.get("agent_name") or "Lyv Realty"
    agent_email = prop.get("agent_email") or ""
    status = prop.get("status") or "draft"
    property_type = prop.get("property_type") or "house"
    year_built = prop.get("year_built") or ""

    # ── media ────────────────────────────────────────────────────────────
    media = prop.get("media") or []
    photos = [m for m in media if m.get("kind") == "photo"]
    videos = [m for m in media if m.get("kind") == "video"]
    glb_models = [m for m in media if m.get("kind") in ("glb", "model")]
    walkthrough_video = next((m for m in media if m.get("kind") == "walkthrough"), None)
    hero_photo = photos[0] if photos else None

    # ── blueprints ────────────────────────────────────────────────────────
    blueprints = prop.get("blueprints") or []
    floor_plans = [b for b in blueprints if b.get("kind") == "floor_plan"]
    site_plans = [b for b in blueprints if b.get("kind") == "site_plan"]
    elevations = [b for b in blueprints if b.get("kind") == "elevation"]

    # ── assessor parcel ───────────────────────────────────────────────────
    parcel = prop.get("assessor_parcel") or {}

    # ── walkthrough / virtual tour ────────────────────────────────────────
    # Look for walkthrough bundles under bundles/<slug>/
    bundle_dir = ATLAS / "bundles"
    walkthrough_bundles = []
    if bundle_dir.is_dir():
        for d in sorted(bundle_dir.iterdir(), reverse=True):
            if d.is_dir() and (d / "play.html").is_file():
                scene_file = d / "scene.json"
                scene = {}
                if scene_file.is_file():
                    try:
                        scene = json.loads(scene_file.read_text())
                    except Exception:
                        pass
                walkthrough_bundles.append({
                    "cid": d.name,
                    "play_html": f"/bundles/{d.name}/play.html",
                    "kind": scene.get("kind", "realestate"),
                    "label": scene.get("label", ""),
                })

    # ── schedule slots (generated) ────────────────────────────────────────
    import datetime
    today = datetime.date.today()
    # Generate next 7 days of slots, skipping weekends
    weekdays = []
    d = today + datetime.timedelta(days=1)
    while len(weekdays) < 7:
        if d.weekday() < 5:  # Mon-Fri
            weekdays.append(d)
        d += datetime.timedelta(days=1)
    slots = []
    for wd in weekdays[:6]:
        slots.append({
            "day": wd.strftime("%a"),
            "date": wd.strftime("%b %d"),
            "time": "10:00",
        })
        slots.append({
            "day": wd.strftime("%a"),
            "date": wd.strftime("%b %d"),
            "time": "14:00",
        })

    # ── render ────────────────────────────────────────────────────────────
    price_fmt = f"${price:,}" if price else "Contact for price"
    beds_str = f"<b>{beds}</b> bed" if beds else ""
    baths_str = f"<b>{baths}</b> bath" if baths else ""
    sqft_str = f"<b>{sqft:,}</b> sqft" if sqft else ""
    lot_str = f"<b>{lot_size}</b> ac" if lot_size else ""
    facts = " · ".join(filter(None, [beds_str, baths_str, sqft_str, lot_str]))

    # Hero image or placeholder
    hero_img = ""
    if hero_photo and hero_photo.get("url"):
        hero_img = f'<img src="{_esc(hero_photo["url"])}" alt="{_esc(title)}" style="width:100%;height:100%;object-fit:cover;display:block">'
    else:
        hero_img = '<div style="width:100%;height:100%;background:linear-gradient(135deg,var(--navy-card),var(--navy-lift));display:flex;align-items:center;justify-content:center;font-size:48px">🏠</div>'

    # Walkthrough video
    walkthrough_html = ""
    if walkthrough_video and walkthrough_video.get("url"):
        wurl = walkthrough_video["url"]
        walkthrough_html = f"""<video src="{_esc(wurl)}" autoplay muted loop playsinline style="width:100%;height:100%;object-fit:cover;display:block"></video>"""
    elif videos:
        vurl = videos[0].get("url", "")
        walkthrough_html = f"""<video src="{_esc(vurl)}" autoplay muted loop playsinline style="width:100%;height:100%;object-fit:cover;display:block"></video>"""
    else:
        walkthrough_html = hero_img

    # 3D model button
    model_btn = ""
    if glb_models:
        model_url = glb_models[0].get("url", "")
        model_btn = f'<button class="view3d" id="view3d" data-model="{_esc(model_url)}">◈ view 3D model</button>'

    # Blueprint section
    blueprint_html = ""
    if floor_plans:
        fp = floor_plans[0]
        fp_img = fp.get("image_url") or fp.get("svg_url") or ""
        fp_name = fp.get("name") or "Floor Plan"
        if fp_img:
            blueprint_html = f"""<div class="blueprint-card">
      <div class="bp-label">📐 {_esc(fp_name)}</div>
      <img src="{_esc(fp_img)}" alt="{_esc(fp_name)}" style="width:100%;border-radius:10px;border:1px solid #1a2740">
    </div>"""
        else:
            room_layout = fp.get("room_layout") or {}
            rooms = room_layout.get("rooms", [])
            if rooms:
                room_list = "".join(f'<span class="room-chip">{_esc(r.get("name","?"))} · {r.get("sqft","?")}sqft</span>' for r in rooms)
                blueprint_html = f"""<div class="blueprint-card">
      <div class="bp-label">📐 {_esc(fp_name)} — {len(rooms)} rooms</div>
      <div class="room-chips">{room_list}</div>
    </div>"""
    if not blueprint_html:
        blueprint_html = """<div class="blueprint-card empty">
      <div class="bp-label">📐 Floor Plan</div>
      <p style="color:var(--cream-dim);font-size:13px">No blueprint yet — <a href="#" style="color:var(--gold)">upload one</a> or generate from assessor data.</p>
    </div>"""

    # Virtual tour section
    tour_html = ""
    if walkthrough_bundles:
        wb = walkthrough_bundles[0]
        tour_html = f"""<div class="tour-stage">
      <iframe src="{_esc(wb['play_html'])}" style="width:100%;height:100%;border:0;border-radius:12px" allowfullscreen></iframe>
      <div class="tour-cap"><b>{_esc(wb.get('label') or '3D Virtual Tour')}</b><span>{_esc(wb.get('kind','walkthrough'))}</span></div>
    </div>"""
    else:
        tour_html = """<div class="tour-stage empty">
      <div style="text-align:center;padding:40px;color:var(--cream-dim)">
        <div style="font-size:36px;margin-bottom:8px">🏠</div>
        <b>3D Virtual Tour</b>
        <p style="font-size:13px;margin-top:4px">Capture a walkthrough to generate the virtual tour.</p>
        <button class="btn ghost" style="margin-top:12px" onclick="startCameraWalkthrough()">📷 Start Camera Walkthrough</button>
      </div>
    </div>"""

    # Schedule slots HTML
    slots_html = ""
    for i, s in enumerate(slots):
        slots_html += f'<div class="slot" data-slot data-day="{_esc(s["day"])}" data-time="{_esc(s["time"])}" data-date="{_esc(s["date"])}">{_esc(s["day"])}<small>{_esc(s["date"])} · {_esc(s["time"])}</small></div>\n'

    # Parcel info
    parcel_html = ""
    if parcel:
        parcel_html = f"""<div class="parcel-badge">
      <span>📍 Parcel: {_esc(parcel.get('site_addr',''))} · {_esc(parcel.get('use_desc',''))} · {parcel.get('total_sqft','?')}sqft · Built {parcel.get('year_built','?')}</span>
    </div>"""

    # Year built / type line
    meta_line = f"{property_type.title()}"
    if year_built:
        meta_line += f" · Built {year_built}"
    if status:
        meta_line += f" · {status.title()}"

    # ── full page HTML ────────────────────────────────────────────────────
    page_url = f"https://nixstring.com/@lyv/slug/{slug}"
    og_image = hero_photo.get("url", "") if hero_photo else ""
    theme_vars = _theme_vars(theme)
    active_theme = theme if theme in THEMES else "classic"

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<title>{_esc(title)} · {_esc(city)} {_esc(state)} — Lyv Realty</title>
<meta name="description" content="{_esc(description[:160])}">
<link rel="canonical" href="{_esc(page_url)}">
<meta property="og:type" content="website">
<meta property="og:title" content="{_esc(title)} · {_esc(city)} {_esc(state)}">
<meta property="og:description" content="{_esc(description[:160])}">
<meta property="og:url" content="{_esc(page_url)}">
{"<meta property=\"og:image\" content=\"" + _esc(og_image) + "\">" if og_image else ""}
<meta name="twitter:card" content="summary_large_image">
<script type="application/ld+json" id="ld">
{{"@context":"https://schema.org","@type":"RealEstateListing","name":"{_esc(title)}","url":"{_esc(page_url)}","image":"{_esc(og_image)}","offers":{{"@type":"Offer","price":"{price}","priceCurrency":"USD"}},"address":{{"@type":"PostalAddress","streetAddress":"{_esc(address)}","addressLocality":"{_esc(city)}","addressRegion":"{_esc(state)}","postalCode":"{_esc(zip_code)}"}}}}
</script>
<style>
:root{{
  {theme_vars}
  --w:520px;
}}
*{{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}}
body{{background:var(--navy);color:var(--cream);font-family:'Syne',system-ui,-apple-system,sans-serif;display:flex;justify-content:center}}
#app{{width:100%;max-width:var(--w);min-height:100dvh;background:linear-gradient(180deg,var(--navy),var(--navy-mid));border-left:1px solid #1a2740;border-right:1px solid #1a2740}}
.serif{{font-family:'Cormorant Garamond',Georgia,serif}}
header{{display:flex;align-items:center;gap:10px;padding:14px 16px;border-bottom:1px solid #1a2740;position:sticky;top:0;background:rgba(9,15,29,.9);backdrop-filter:blur(12px);z-index:20}}
header .slug{{margin-left:auto;font-size:11px;color:var(--gold);border:1px solid var(--gold-dim);border-radius:999px;padding:4px 10px}}
header .sharebtn{{font-size:11px;color:var(--cream-mid);border:1px solid #1a2740;border-radius:999px;padding:4px 10px;cursor:pointer}}
header .sharebtn:hover{{border-color:var(--gold);color:var(--gold)}}
header .tdot{{width:12px;height:12px;border-radius:50%;border:1px solid #1a2740;cursor:pointer;flex:0 0 auto}}
header .tdot.sel{{border:2px solid var(--gold)}}
.copied-note{{position:fixed;bottom:16px;left:50%;transform:translateX(-50%);background:var(--navy-card);border:1px solid var(--gold-dim);color:var(--gold);font-size:11px;padding:6px 14px;border-radius:999px;opacity:0;transition:opacity .25s;z-index:50}}
.pass{{padding:18px 16px;border-bottom:8px solid var(--navy)}}
.pass-tag{{font-size:10px;font-weight:700;letter-spacing:1.5px;text-transform:uppercase;color:var(--gold)}}
.pass h2{{font-size:26px;font-weight:400;line-height:1.15;margin:6px 0 4px}}
.pass .sub{{color:var(--cream-mid);font-size:14px;line-height:1.5;margin-bottom:14px}}

/* pass 1: walkthrough */
.stage{{position:relative;border-radius:16px;overflow:hidden;border:1px solid #1a2740;background:#000;aspect-ratio:16/10}}
.stage video{{width:100%;height:100%;object-fit:cover;display:block}}
.stage .ovl{{position:absolute;inset:0;pointer-events:none;background:linear-gradient(180deg,transparent 55%,rgba(9,15,29,.85))}}
.stage .cap{{position:absolute;left:14px;bottom:12px}}
.stage .cap b{{display:block;font-size:18px}}.stage .cap span{{font-size:12px;color:var(--cream-mid)}}
.stage .live{{position:absolute;top:12px;left:12px;font-size:10px;font-weight:700;letter-spacing:1px;color:var(--navy);background:var(--gold);padding:3px 9px;border-radius:999px}}
.view3d{{position:absolute;top:12px;right:12px;pointer-events:auto;background:rgba(0,0,0,.5);border:1px solid var(--gold-dim);color:var(--gold-light);border-radius:999px;padding:5px 11px;font-size:11px;font-weight:700;cursor:pointer;z-index:5}}

/* listing card */
.listing{{margin-top:14px;background:var(--navy-card);border:1px solid #1a2740;border-radius:14px;padding:15px}}
.listing .gen{{font-size:10px;color:var(--gold);letter-spacing:1px;text-transform:uppercase;margin-bottom:6px}}
.listing .addr{{font-size:20px}}.listing .price{{color:var(--gold-light);font-size:22px;font-weight:700;margin:4px 0}}
.facts{{display:flex;gap:16px;margin:10px 0;color:var(--cream-mid);font-size:13px;flex-wrap:wrap}}
.facts b{{color:var(--cream)}}
.listing p{{color:var(--cream-mid);font-size:13.5px;line-height:1.55}}
.parcel-badge{{margin-top:10px;padding:8px 12px;background:rgba(201,168,76,.06);border:1px solid var(--gold-dim);border-radius:8px;font-size:11px;color:var(--cream-mid)}}

/* chat + docs */
.panel{{margin-top:14px;background:var(--navy-card);border:1px solid #1a2740;border-radius:14px;overflow:hidden}}
.panel-h{{padding:11px 14px;border-bottom:1px solid #1a2740;font-size:13px;font-weight:600;display:flex;align-items:center;gap:8px}}
.panel-h .dot{{width:8px;height:8px;border-radius:50%;background:var(--gold)}}
.chat{{max-height:200px;overflow-y:auto;padding:12px;display:flex;flex-direction:column;gap:8px}}
.msg{{max-width:82%;padding:8px 11px;border-radius:12px;font-size:13px;line-height:1.4}}
.msg.them{{align-self:flex-start;background:var(--navy-lift)}}
.msg.me{{align-self:flex-end;background:var(--gold);color:var(--navy);font-weight:600}}
.msg .who{{font-size:10px;color:var(--cream-dim);margin-bottom:2px}}
.docs{{padding:6px 12px 12px}}
.doc{{display:flex;align-items:center;gap:10px;padding:10px;border:1px solid #1a2740;border-radius:10px;margin-top:8px;font-size:13px}}
.doc .ic{{width:26px;height:26px;border-radius:7px;background:var(--navy-lift);display:grid;place-items:center;flex:0 0 26px}}
.doc .st{{margin-left:auto;font-size:11px;font-weight:700;padding:3px 9px;border-radius:999px}}
.st.sub{{color:var(--pending);border:1px solid var(--gold-dim)}}
.st.appr{{color:var(--ok);border:1px solid rgba(77,184,122,.4)}}
.row{{display:flex;gap:8px;padding:10px 12px;border-top:1px solid #1a2740}}
.row input{{flex:1;background:var(--navy);border:1px solid #1a2740;border-radius:10px;padding:9px 12px;color:var(--cream);font-size:13px;outline:none;font-family:inherit}}
.btn{{background:var(--gold);color:var(--navy);border:0;border-radius:10px;padding:9px 14px;font-weight:700;cursor:pointer;font-family:inherit;font-size:13px}}
.btn.ghost{{background:transparent;color:var(--gold-light);border:1px solid var(--gold-dim)}}
.btn:disabled{{opacity:.4;cursor:not-allowed}}

/* pass 2: schedule */
.slots{{display:grid;grid-template-columns:repeat(3,1fr);gap:9px}}
.slot{{padding:12px 8px;text-align:center;border:1px solid #1a2740;border-radius:12px;background:var(--navy-card);cursor:pointer;font-size:13px;transition:all .15s}}
.slot:hover{{border-color:var(--gold-dim)}}
.slot small{{display:block;color:var(--cream-dim);font-size:11px;margin-top:3px}}
.slot.sel{{border-color:var(--gold);color:var(--gold-light);box-shadow:0 0 0 1px var(--gold-dim)}}
.book{{width:100%;margin-top:12px;padding:13px;border-radius:12px}}

/* pass 3: blueprint */
.blueprint-card{{background:var(--navy-card);border:1px solid #1a2740;border-radius:14px;padding:15px;margin-top:14px}}
.blueprint-card.empty{{text-align:center;padding:30px 15px}}
.bp-label{{font-size:12px;font-weight:700;color:var(--gold);letter-spacing:1px;text-transform:uppercase;margin-bottom:10px}}
.room-chips{{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}}
.room-chip{{background:var(--navy-lift);border:1px solid #1a2740;border-radius:6px;padding:4px 10px;font-size:12px;color:var(--cream-mid)}}

/* pass 4: virtual tour */
.tour-stage{{position:relative;border-radius:16px;overflow:hidden;border:1px solid #1a2740;background:#000;aspect-ratio:16/10;margin-top:14px}}
.tour-stage.empty{{background:var(--navy-card);display:flex;align-items:center;justify-content:center}}
.tour-cap{{position:absolute;left:14px;bottom:12px;pointer-events:none}}
.tour-cap b{{display:block;font-size:16px;color:var(--cream)}}.tour-cap span{{font-size:11px;color:var(--cream-dim)}}

/* pass 5: contractor portal */
.seofoot{{padding:16px;color:var(--cream-dim);font-size:11.5px;line-height:1.6;text-align:center}}
.seofoot b{{color:var(--gold-light)}}

/* camera capture overlay */
.capture-overlay{{display:none;position:fixed;inset:0;background:rgba(0,0,0,.9);z-index:100;flex-direction:column;align-items:center;justify-content:center}}
.capture-overlay.active{{display:flex}}
.capture-overlay video{{max-width:90vw;max-height:60vh;border-radius:12px;border:2px solid var(--gold)}}
.capture-controls{{display:flex;gap:12px;margin-top:16px}}
.capture-status{{color:var(--gold);font-size:13px;margin-top:8px}}
</style>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:wght@300;400;600&family=Syne:wght@400;500;600;700&display=swap" rel="stylesheet">
</head>
<body>
<div id="app">
  <header>
    <span style="font-weight:700;color:var(--gold);font-size:16px">🏠 Lyv</span>
    <span class="slug" id="slug">@lyv/slug/{_esc(slug)}</span>
    <span class="sharebtn" id="shareBtn" onclick="sharePage()">⧉ share</span>
  </header>
  <div style="display:flex;gap:8px;align-items:center;justify-content:flex-end;padding:6px 16px 0;background:var(--navy)">
    <span style="font-size:10px;color:var(--cream-dim);letter-spacing:1px">THEME</span>
    <span class="tdot {'sel' if active_theme=='classic' else ''}" style="background:#C9A84C" onclick="setTheme('classic')" title="classic"></span>
    <span class="tdot {'sel' if active_theme=='coastal' else ''}" style="background:#3ED0C8" onclick="setTheme('coastal')" title="coastal"></span>
    <span class="tdot {'sel' if active_theme=='ruby' else ''}" style="background:#E04B5A" onclick="setTheme('ruby')" title="ruby"></span>
    <span class="tdot {'sel' if active_theme=='forest' else ''}" style="background:#B4A05A" onclick="setTheme('forest')" title="forest"></span>
  </div>
  <div class="copied-note" id="copiedNote">themed link copied</div>

  <!-- PASS 1 — walkthrough → listing + doc submission -->
  <section class="pass">
    <div class="pass-tag">Pass 1 · walkthrough → listing</div>
    <h2 class="serif">{_esc(title)}</h2>
    <div class="sub">{_esc(full_addr)} · {_esc(meta_line)}</div>
    <div class="stage">
      <span class="live">● WALKTHROUGH</span>
      {model_btn}
      {walkthrough_html}
      <div class="ovl"></div>
      <div class="cap"><b class="serif">{_esc(address or title)}</b><span>{_esc(city)} {_esc(state)} · 3D walkthrough</span></div>
    </div>

    <div class="listing">
      <div class="gen">◆ AI-generated listing</div>
      <div class="addr serif">{_esc(full_addr)}</div>
      <div class="price">{price_fmt}</div>
      <div class="facts">{facts}</div>
      <p>{_esc(description or 'No description yet. The walkthrough above can generate this listing automatically.')}</p>
      {parcel_html}
    </div>

    <div class="panel">
      <div class="panel-h"><span class="dot"></span>Chat + document submission</div>
      <div class="chat" id="chat">
        <div class="msg them"><div class="who">Lyv desk</div>Welcome to the {_esc(title)} slug page. Submit your disclosure + inspection and we'll publish.</div>
      </div>
      <div class="docs" id="docs">
        <div class="doc"><span class="ic">📄</span> Seller disclosure<span class="st sub">pending</span></div>
        <div class="doc"><span class="ic">🏠</span> Inspection report<span class="st sub">pending</span></div>
      </div>
      <div class="row"><input id="msgin" placeholder="Message or name a doc to submit…"><button class="btn" id="send">Send</button><button class="btn ghost" id="adddoc">+ Doc</button></div>
    </div>
  </section>

  <!-- PASS 2 — schedule appointment -->
  <section class="pass">
    <div class="pass-tag">Pass 2 · schedule appointment</div>
    <h2 class="serif">Book a showing</h2>
    <div class="sub">Pick a slot to schedule an on-site visit or 3D capture session.</div>
    <div class="slots" id="slots">
      {slots_html}
    </div>
    <button class="btn book" id="book" disabled>Select a slot</button>
    <div id="booked" style="display:none;margin-top:12px;padding:12px;background:rgba(77,184,122,.1);border:1px solid rgba(77,184,122,.3);border-radius:10px;color:var(--ok);font-size:13px;text-align:center"></div>
  </section>

  <!-- PASS 3 — 3D blueprint -->
  <section class="pass">
    <div class="pass-tag">Pass 3 · 3D blueprint</div>
    <h2 class="serif">Floor Plan</h2>
    <div class="sub">Blueprint generated from assessor data and floor-plan records.</div>
    {blueprint_html}
    <button class="btn ghost" style="margin-top:10px;width:100%" onclick="generateBlueprint()">🔄 Generate 3D Blueprint Render</button>
    <div id="bp-status" style="margin-top:8px;font-size:12px;color:var(--cream-dim);text-align:center"></div>
  </section>

  <!-- PASS 4 — 3D virtual tour -->
  <section class="pass">
    <div class="pass-tag">Pass 4 · 3D virtual tour</div>
    <h2 class="serif">Virtual Tour</h2>
    <div class="sub">Walk through this property in 3D — capture a walkthrough or view the generated tour.</div>
    {tour_html}
  </section>

  <!-- PASS 5 — contractor portal -->
  <section class="pass">
    <div class="pass-tag">Pass 5 · contractor portal</div>
    <h2 class="serif">Send &amp; approve</h2>
    <div class="sub">Staff / contractor portal — review submitted documents and approve to publish.</div>
    <div class="panel">
      <div class="panel-h"><span class="dot"></span>Documents for approval</div>
      <div class="docs" id="portal">
        <div class="doc"><span class="ic">📄</span> Seller disclosure<button class="st sub" data-appr>approve</button></div>
        <div class="doc"><span class="ic">🏠</span> Inspection report<button class="st sub" data-appr>approve</button></div>
        <div class="doc"><span class="ic">📐</span> Archviz scope<button class="st sub" data-appr>approve</button></div>
      </div>
    </div>
  </section>

  <div class="seofoot">SEO carried by the slug <b id="slugfoot">@lyv/slug/{_esc(slug)}</b> — canonical, OG, and JSON-LD all resolve wherever this chain is mentioned.</div>
</div>

<!-- camera capture overlay -->
<div class="capture-overlay" id="captureOverlay">
  <video id="capturePreview" autoplay muted playsinline></video>
  <div class="capture-controls">
    <button class="btn" id="startRecord">⏺ Start Recording</button>
    <button class="btn ghost" id="stopRecord" disabled>⏹ Stop</button>
    <button class="btn ghost" id="closeCapture">✕ Close</button>
  </div>
  <div class="capture-status" id="captureStatus"></div>
</div>

<script>
const SLUG = '{_esc(slug)}';
const CAMERA_API = 'http://127.0.0.1:7823/api/camera';
const LYV_API = 'http://127.0.0.1:7812/lyv/api';
const ACTIVE_THEME = '{_esc(active_theme)}';

// ── realtor theming + share ────────────────────────────────────────────
function setTheme(name) {{
  const u = new URL(location.href);
  if (name === 'classic') u.searchParams.delete('theme'); else u.searchParams.set('theme', name);
  location.href = u.toString();
}}
function sharePage() {{
  const u = new URL(location.href);
  const themed = u.searchParams.get('theme') || ACTIVE_THEME;
  const shareUrl = (themed && themed !== 'classic') ? u.toString() : (u.protocol + '//' + u.host + u.pathname);
  (navigator.clipboard ? navigator.clipboard.writeText(shareUrl) : Promise.reject())
    .finally(() => {{
      const n = document.getElementById('copiedNote');
      n.style.opacity = '1'; setTimeout(() => n.style.opacity = '0', 1600);
    }});
}}

// ── pass 1: chat + doc submission ──────────────────────────────────────
const chat = document.getElementById('chat'), docs = document.getElementById('docs'), msgin = document.getElementById('msgin');
function pushMsg(t) {{
  const d = document.createElement('div'); d.className = 'msg me'; d.textContent = t;
  chat.appendChild(d); chat.scrollTop = chat.scrollHeight;
}}
document.getElementById('send').addEventListener('click', () => {{
  const v = msgin.value.trim(); if (!v) return; pushMsg(v); msgin.value = '';
}});
msgin.addEventListener('keydown', e => {{ if (e.key === 'Enter') document.getElementById('send').click(); }});
document.getElementById('adddoc').addEventListener('click', () => {{
  const v = msgin.value.trim() || 'New document';
  const d = document.createElement('div'); d.className = 'doc';
  d.innerHTML = `<span class="ic">📄</span> ${{v}}<span class="st sub">submitted</span>`;
  docs.appendChild(d); msgin.value = '';
}});

// ── 3D model viewer ────────────────────────────────────────────────────
const view3dBtn = document.getElementById('view3d');
if (view3dBtn) {{
  view3dBtn.addEventListener('click', () => {{
    const stage = document.querySelector('.stage');
    if (document.getElementById('mv3d')) {{ document.getElementById('mv3d').remove(); return; }}
    const modelUrl = view3dBtn.dataset.model;
    if (!modelUrl) return;
    const s = document.createElement('script'); s.type = 'module';
    s.src = 'https://unpkg.com/@google/model-viewer/dist/model-viewer.min.js';
    document.head.appendChild(s);
    const mv = document.createElement('model-viewer'); mv.id = 'mv3d';
    mv.setAttribute('src', modelUrl); mv.setAttribute('camera-controls', '');
    mv.setAttribute('auto-rotate', '');
    mv.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;background:#0b1220;--poster-color:transparent';
    stage.appendChild(mv);
  }});
}}

// ── pass 2: schedule ───────────────────────────────────────────────────
let selectedSlot = null;
document.querySelectorAll('[data-slot]').forEach(s => s.addEventListener('click', () => {{
  document.querySelectorAll('[data-slot]').forEach(x => x.classList.remove('sel'));
  s.classList.add('sel');
  selectedSlot = {{ day: s.dataset.day, date: s.dataset.date, time: s.dataset.time }};
  const b = document.getElementById('book');
  b.disabled = false;
  b.textContent = `Book showing — ${{selectedSlot.day}} ${{selectedSlot.date}} ${{selectedSlot.time}}`;
}}));
document.getElementById('book').addEventListener('click', async () => {{
  if (!selectedSlot) return;
  const booked = document.getElementById('booked');
  booked.style.display = 'block';
  booked.textContent = `✅ Booked! ${{selectedSlot.day}} ${{selectedSlot.date}} at ${{selectedSlot.time}} — confirmation sent.`;
  document.getElementById('book').textContent = 'Booked ✓';
  document.getElementById('book').disabled = true;
  // Post lead
  try {{
    await fetch(`${{LYV_API}}/leads`, {{
      method: 'POST', headers: {{'Content-Type':'application/json'}},
      body: JSON.stringify({{ slug: SLUG, name: 'Schedule booking',
        message: `Showing requested: ${{selectedSlot.day}} ${{selectedSlot.date}} ${{selectedSlot.time}}`,
        source: 'slug_page', status: 'new' }})
    }});
  }} catch(e) {{}}
}});

// ── pass 3: blueprint generation ───────────────────────────────────────
async function generateBlueprint() {{
  const status = document.getElementById('bp-status');
  status.textContent = '⏳ Queuing blueprint render...';
  try {{
    const r = await fetch(`${{LYV_API}}/properties/${{SLUG}}/render`, {{
      method: 'POST', headers: {{'Content-Type':'application/json'}},
      body: JSON.stringify({{ kind: 'blueprint', engine: 'eevee', passes: 'combined,depth' }})
    }});
    const j = await r.json();
    if (j.ok) {{
      status.textContent = `✅ Blueprint render queued — job #${{j.job_id}}. Refresh to see it.`;
    }} else {{
      status.textContent = '❌ ' + (j.error || 'Render failed');
    }}
  }} catch(e) {{
    status.textContent = '❌ ' + e.message;
  }}
}}

// ── pass 5: approve docs ───────────────────────────────────────────────
document.querySelectorAll('[data-appr]').forEach(b => b.addEventListener('click', () => {{
  b.classList.remove('sub'); b.classList.add('appr'); b.textContent = 'approved ✓'; b.disabled = true;
  if ([...document.querySelectorAll('#portal .st')].every(x => x.classList.contains('appr')))
    document.querySelector('.seofoot').innerHTML = 'All docs approved — slug <b>@lyv/slug/' + SLUG + '</b> is PUBLISHED. SEO live.';
}}));

// ── camera walkthrough capture ─────────────────────────────────────────
let cameraSession = null;
let mediaStream = null;
let mediaRecorder = null;
let recordedChunks = [];

async function startCameraWalkthrough() {{
  const overlay = document.getElementById('captureOverlay');
  const preview = document.getElementById('capturePreview');
  const status = document.getElementById('captureStatus');
  overlay.classList.add('active');

  try {{
    // Start camera session on backend
    const r = await fetch(`${{CAMERA_API}}/start`, {{
      method: 'POST', headers: {{'Content-Type':'application/json'}},
      body: JSON.stringify({{ kind: 'video', owner: 'slug_page', consumer: 'lyv/archviz',
        meta: {{ slug: SLUG }} }})
    }});
    const j = await r.json();
    cameraSession = j.session_id;
    status.textContent = '📷 Camera session started — ' + cameraSession;

    // Open device camera
    mediaStream = await navigator.mediaDevices.getUserMedia({{ video: true, audio: false }});
    preview.srcObject = mediaStream;
    document.getElementById('startRecord').disabled = false;
  }} catch(e) {{
    status.textContent = '❌ Camera error: ' + e.message;
  }}
}}

document.getElementById('startRecord')?.addEventListener('click', async () => {{
  if (!mediaStream) return;
  recordedChunks = [];
  mediaRecorder = new MediaRecorder(mediaStream, {{ mimeType: 'video/webm' }});
  mediaRecorder.ondataavailable = e => {{ if (e.data.size > 0) recordedChunks.push(e.data); }};
  mediaRecorder.onstop = async () => {{
    const blob = new Blob(recordedChunks, {{ type: 'video/webm' }});
    document.getElementById('captureStatus').textContent = '📤 Uploading walkthrough...';
    // Upload to camera primitive
    const formData = new FormData();
    formData.append('frame', blob, 'walkthrough.webm');
    try {{
      await fetch(`${{CAMERA_API}}/${{cameraSession}}/frame`, {{
        method: 'POST',
        body: JSON.stringify({{ data: await blobToBase64(blob), kind: 'video', mime: 'video/webm' }}),
        headers: {{'Content-Type':'application/json'}}
      }});
      await fetch(`${{CAMERA_API}}/${{cameraSession}}/stop`, {{ method: 'POST' }});
      document.getElementById('captureStatus').textContent = '✅ Walkthrough captured! Refresh to see it.';
    }} catch(e) {{
      document.getElementById('captureStatus').textContent = '❌ Upload failed: ' + e.message;
    }}
  }};
  mediaRecorder.start();
  document.getElementById('startRecord').disabled = true;
  document.getElementById('stopRecord').disabled = false;
  document.getElementById('captureStatus').textContent = '⏺ Recording...';
}});

document.getElementById('stopRecord')?.addEventListener('click', () => {{
  if (mediaRecorder && mediaRecorder.state === 'recording') {{
    mediaRecorder.stop();
    document.getElementById('stopRecord').disabled = true;
  }}
}});

document.getElementById('closeCapture')?.addEventListener('click', () => {{
  if (mediaRecorder && mediaRecorder.state === 'recording') mediaRecorder.stop();
  if (mediaStream) mediaStream.getTracks().forEach(t => t.stop());
  document.getElementById('captureOverlay').classList.remove('active');
  document.getElementById('startRecord').disabled = true;
  document.getElementById('stopRecord').disabled = true;
}});

function blobToBase64(blob) {{
  return new Promise((resolve, reject) => {{
    const reader = new FileReader();
    reader.onloadend = () => resolve(reader.result.split(',')[1]);
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  }});
}}

// Expose for the empty tour state button
window.startCameraWalkthrough = startCameraWalkthrough;
</script>
</body>
</html>"""
    return html


# ── standalone CLI ──────────────────────────────────────────────────────────
if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 slug_page.py <slug>", file=sys.stderr)
        sys.exit(1)
    slug = sys.argv[1]
    page = render_slug_page(slug)
    if page is None:
        print(f"Property not found: {slug}", file=sys.stderr)
        sys.exit(1)
    print(page)
