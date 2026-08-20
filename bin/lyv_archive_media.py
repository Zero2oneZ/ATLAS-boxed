#!/data/Projects/ATLAS/.venv/bin/python3
"""lyv_archive_media — Decode base64 PNG, scrape agent images, build depth SVG."""
import base64
import os
import re
import json
import urllib.request
import urllib.error
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
ARCHIVE = ATLAS / "MEDIA" / "archive" / "lyv"
AGENTS_DIR = ARCHIVE / "agents"
SVG_DIR = ARCHIVE / "svg"

ARCHIVE.mkdir(parents=True, exist_ok=True)
AGENTS_DIR.mkdir(parents=True, exist_ok=True)
SVG_DIR.mkdir(parents=True, exist_ok=True)

# ── Step 1: Decode base64 PNG ─────────────────────────────────────

BASE64_DATA = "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"

try:
    img_data = base64.b64decode(BASE64_DATA)
    logo_path = ARCHIVE / "lyv_logo.png"
    logo_path.write_bytes(img_data)
    print(f"✓ Saved {len(img_data)} bytes → {logo_path}")
except Exception as e:
    print(f"✗ Failed to decode base64: {e}")

# ── Step 2: Scrape agent images from lyvrealty.com ─────────────────

AGENT_SEARCH_URL = "https://www.lyvrealty.com/realestateagent/search"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

def fetch_page(url, retries=2):
    """Fetch a URL with browser-like headers."""
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            })
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except Exception as e:
            if attempt == retries - 1:
                raise
            print(f"  Retry {attempt+1}/{retries} after: {e}")

print(f"\n📡 Fetching {AGENT_SEARCH_URL} ...")
try:
    html = fetch_page(AGENT_SEARCH_URL)
    print(f"   Got {len(html)} bytes of HTML")
except Exception as e:
    print(f"   ✗ Failed: {e}")
    html = None

# Extract image URLs
image_urls = set()
if html:
    # Find all img src attributes
    for match in re.finditer(r'<img[^>]+src=["\']([^"\']+)["\']', html, re.IGNORECASE):
        url = match.group(1)
        if url.startswith("//"):
            url = "https:" + url
        elif url.startswith("/"):
            url = "https://www.lyvrealty.com" + url
        if "lyvrealty" in url.lower() or "brivity" in url.lower() or "cdn" in url.lower():
            image_urls.add(url)

    # Also find background-image URLs
    for match in re.finditer(r'background-image:\s*url\(["\']?([^"\')\s]+)["\']?\)', html, re.IGNORECASE):
        url = match.group(1)
        if url.startswith("//"):
            url = "https:" + url
        elif url.startswith("/"):
            url = "https://www.lyvrealty.com" + url
        if "lyvrealty" in url.lower() or "brivity" in url.lower() or "cdn" in url.lower():
            image_urls.add(url)

print(f"\n🖼️  Found {len(image_urls)} unique image URLs")

# Download images
downloaded = 0
for i, url in enumerate(sorted(image_urls)):
    try:
        # Generate filename from URL
        name = url.split("/")[-1].split("?")[0]
        if not name or len(name) < 4:
            name = f"image_{i:04d}.jpg"
        if not any(name.lower().endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg")):
            name += ".jpg"

        filepath = AGENTS_DIR / name
        if filepath.exists():
            continue  # skip duplicates

        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as resp:
            filepath.write_bytes(resp.read())
        downloaded += 1
        if downloaded % 10 == 0:
            print(f"   Downloaded {downloaded}/{len(image_urls)} ...")
    except Exception as e:
        pass  # skip failed downloads

print(f"   ✓ Downloaded {downloaded} images → {AGENTS_DIR}")

# ── Step 3: Build depth SVG ────────────────────────────────────────

# Create an SVG with the logo embedded, plus depth/RGB metadata layers
logo_path = ARCHIVE / "lyv_logo.png"
if logo_path.exists():
    # Re-encode as base64 data URI for SVG embedding
    logo_b64 = base64.b64encode(logo_path.read_bytes()).decode()

    svg_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
     width="600" height="340" viewBox="0 0 600 340">
  <defs>
    <filter id="depth">
      <feDropShadow dx="2" dy="4" stdDeviation="3" flood-color="#c9a227" flood-opacity="0.4"/>
    </filter>
    <linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#0b0f14"/>
      <stop offset="100%" stop-color="#1a1f2e"/>
    </linearGradient>
  </defs>

  <!-- Background -->
  <rect width="600" height="340" fill="url(#bg)" rx="12"/>

  <!-- Depth layer: shadow plate -->
  <rect x="20" y="20" width="560" height="300" rx="10"
        fill="none" stroke="rgba(201,162,39,0.15)" stroke-width="1"/>

  <!-- RGB embedding: color bars showing the Lyv gold palette -->
  <rect x="30" y="30" width="540" height="4" fill="#c9a227" opacity="0.8"/>
  <rect x="30" y="36" width="540" height="2" fill="#a8861f" opacity="0.6"/>
  <rect x="30" y="40" width="540" height="1" fill="#8cebf8" opacity="0.3"/>

  <!-- Logo image embedded with depth filter -->
  <image x="175" y="60" width="250" height="200"
         xlink:href="data:image/png;base64,{logo_b64}"
         filter="url(#depth)" preserveAspectRatio="xMidYMid meet"/>

  <!-- Depth metadata as structured data -->
  <metadata>
    <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
             xmlns:depth="urn:atlas:depth:1.0">
      <depth:layer id="0" z="0" type="background" color="#0b0f14"/>
      <depth:layer id="1" z="10" type="plate" color="rgba(201,162,39,0.15)"/>
      <depth:layer id="2" z="20" type="rgb-embedding" colors="#c9a227,#a8861f,#8cebf8"/>
      <depth:layer id="3" z="30" type="image" src="lyv_logo.png" filter="drop-shadow"/>
      <depth:rgb-profile>
        <primary r="201" g="162" b="39" name="lyv-gold"/>
        <secondary r="168" g="134" b="31" name="lyv-gold-dark"/>
        <accent r="140" g="235" b="248" name="lyv-cyan"/>
      </depth:rgb-profile>
    </rdf:RDF>
  </metadata>

  <!-- Text overlay -->
  <text x="300" y="290" text-anchor="middle"
        font-family="system-ui,sans-serif" font-size="14"
        fill="#c9a227" font-weight="700">Lyv Realty</text>
  <text x="300" y="310" text-anchor="middle"
        font-family="system-ui,sans-serif" font-size="10"
        fill="#8aa3b8">Boston Agents' Choice 2026</text>
</svg>"""

    svg_path = SVG_DIR / "lyv_depth_logo.svg"
    svg_path.write_text(svg_content)
    print(f"\n✓ SVG with depth/RGB embedding → {svg_path}")
else:
    print("\n✗ Logo PNG not found — skipping SVG generation")

# ── Summary ────────────────────────────────────────────────────────

print(f"\n{'='*60}")
print(f"Archive complete:")
print(f"  {ARCHIVE}")
print(f"  ├── lyv_logo.png  ({logo_path.stat().st_size if logo_path.exists() else 'MISSING'} bytes)")
print(f"  ├── agents/       ({len(list(AGENTS_DIR.glob('*')))} images)")
print(f"  └── svg/          ({len(list(SVG_DIR.glob('*')))} files)")
