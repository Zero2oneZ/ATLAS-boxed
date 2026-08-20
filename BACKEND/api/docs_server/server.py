#!/usr/bin/env python3
"""
atlas_docs_server — searchable docs library for ATLAS.
Serves DOCS/atlas/ markdown as HTML + stores/ JSON as browseable API.
Flat HTML + HTMX frontend. No JS framework. No build step.
Port :7804
"""

import json, os, re, sys, urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
DOCS_DIR = ATLAS / "DOCS" / "atlas"
STORES_DIR = ATLAS / "stores"
FRONTEND_DIR = ATLAS / "FRONTEND" / "docs"

# ── basic markdown → HTML ─────────────────────────────────────────────
class SimpleMarkdown:
    def __init__(self, text):
        self.text = text

    def to_html(self):
        t = self.text
        # code blocks
        t = re.sub(r'```(\w+)?\n(.*?)```', self._code_block, t, flags=re.S)
        # inline code
        t = re.sub(r'`([^`]+)`', r'<code>\1</code>', t)
        # headers
        t = re.sub(r'^###### (.*?)$', r'<h6>\1</h6>', t, flags=re.M)
        t = re.sub(r'^##### (.*?)$', r'<h5>\1</h5>', t, flags=re.M)
        t = re.sub(r'^#### (.*?)$', r'<h4>\1</h4>', t, flags=re.M)
        t = re.sub(r'^### (.*?)$', r'<h3>\1</h3>', t, flags=re.M)
        t = re.sub(r'^## (.*?)$', r'<h2>\1</h2>', t, flags=re.M)
        t = re.sub(r'^# (.*?)$', r'<h1>\1</h1>', t, flags=re.M)
        # bold + italic
        t = re.sub(r'\*\*\*(.*?)\*\*\*', r'<strong><em>\1</em></strong>', t)
        t = re.sub(r'\*\*(.*?)\*\*', r'<strong>\1</strong>', t)
        t = re.sub(r'\*(.*?)\*', r'<em>\1</em>', t)
        # links
        t = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'<a href="\2">\1</a>', t)
        # lists
        t = re.sub(r'(?m)^\s*[-*] (.*?)$', r'<li>\1</li>', t)
        t = re.sub(r'(<li>.*?</li>\n)+', self._wrap_list, t, flags=re.S)
        # tables (simple)
        t = re.sub(r'(?m)^\|(.+?)\|$', self._table_row, t)
        # blockquotes
        t = re.sub(r'^> (.*?)$', r'<blockquote>\1</blockquote>', t, flags=re.M)
        # horizontal rule
        t = re.sub(r'^---+$', r'<hr>', t, flags=re.M)
        # paragraphs
        t = re.sub(r'\n\n+', '</p><p>', t)
        t = '<p>' + t + '</p>'
        # cleanup empty paragraphs
        t = re.sub(r'<p></p>', '', t)
        t = re.sub(r'<p>(<[^/])', r'\1', t)
        return t

    def _code_block(self, m):
        lang = m.group(1) or ""
        code = m.group(2).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        return f'<pre><code class="language-{lang}">{code}</code></pre>'

    def _wrap_list(self, m):
        return '<ul>\n' + m.group(0) + '</ul>\n'

    def _table_row(self, m):
        cells = [c.strip() for c in m.group(1).split('|')]
        if all(c.replace('-', '') == '' for c in cells):
            return ''
        return '<tr>' + ''.join(f'<td>{c}</td>' for c in cells) + '</tr>'

# ── build search index ────────────────────────────────────────────────
def build_index():
    idx = []
    for path in sorted(DOCS_DIR.glob("*.md")):
        text = path.read_text()
        title = text.split('\n', 1)[0].lstrip('# ').strip() or path.stem
        idx.append({
            "name": path.name,
            "title": title,
            "path": f"/doc/{path.name}",
            "size": len(text),
            "preview": text[:300].replace('\n', ' ')
        })
    for path in sorted(STORES_DIR.glob("*.json")):
        text = path.read_text()
        idx.append({
            "name": path.name,
            "title": path.stem.replace('_', ' ').title(),
            "path": f"/store/{path.name}",
            "size": len(text),
            "preview": text[:300].replace('\n', ' ')
        })
    return idx

INDEX = build_index()

# ── HTTP handler ──────────────────────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # quiet

    def _send(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        if isinstance(body, str):
            body = body.encode()
        self.wfile.write(body)

    def _page(self, title, body_html, nav_extra=""):
        return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} — ATLAS Docs</title>
<style>
:root {{ --bg:#0a0a0a; --fg:#e0e0e0; --dim:#888; --accent:#00ff88; --accent2:#00ccff; --panel:#111; --border:#222; }}
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--fg);line-height:1.6;min-height:100vh;display:flex;flex-direction:column}}
header{{background:var(--panel);border-bottom:1px solid var(--border);padding:1rem 1.5rem;display:flex;align-items:center;gap:1rem;position:sticky;top:0;z-index:10}}
header h1{{font-size:1.1rem;color:var(--accent);letter-spacing:0.05em}}
header input[type=search]{{background:var(--bg);border:1px solid var(--border);color:var(--fg);padding:0.4rem 0.8rem;border-radius:4px;flex:1;max-width:400px}}
header input[type=search]:focus{{outline:none;border-color:var(--accent)}}
main{{display:flex;flex:1}}
nav{{width:280px;background:var(--panel);border-right:1px solid var(--border);padding:1rem;overflow-y:auto}}
nav h2{{font-size:0.75rem;text-transform:uppercase;color:var(--dim);margin:1.5rem 0 0.5rem;letter-spacing:0.1em}}
nav a{{display:block;color:var(--fg);text-decoration:none;padding:0.3rem 0.5rem;border-radius:3px;font-size:0.9rem}}
nav a:hover{{background:var(--border);color:var(--accent)}}
nav a.active{{background:var(--border);color:var(--accent2)}}
article{{flex:1;padding:2rem;overflow-y:auto;max-width:900px}}
article h1{{color:var(--accent);margin-bottom:1rem;font-size:1.6rem}}
article h2{{color:var(--accent2);margin:1.5rem 0 0.5rem;font-size:1.2rem}}
article h3{{color:var(--fg);margin:1.2rem 0 0.4rem;font-size:1rem}}
article p{{margin-bottom:1rem}}
article pre{{background:var(--panel);border:1px solid var(--border);padding:1rem;border-radius:4px;overflow-x:auto;margin-bottom:1rem}}
article code{{background:var(--panel);padding:0.1rem 0.3rem;border-radius:3px;font-size:0.9em}}
article pre code{{background:transparent;padding:0}}
article blockquote{{border-left:3px solid var(--accent);padding-left:1rem;margin:1rem 0;color:var(--dim)}}
article ul{{margin-left:1.5rem;margin-bottom:1rem}}
article li{{margin:0.3rem 0}}
article a{{color:var(--accent2)}}
article table{{border-collapse:collapse;width:100%;margin-bottom:1rem}}
article td,article th{{border:1px solid var(--border);padding:0.4rem}}
article tr:nth-child(even){{background:var(--panel)}}
.badge{{display:inline-block;background:var(--border);color:var(--dim);padding:0.1rem 0.4rem;border-radius:3px;font-size:0.75rem;margin-left:0.5rem}}
.stats{{display:flex;gap:1rem;margin-bottom:1.5rem;font-size:0.85rem;color:var(--dim)}}
.stats span{{background:var(--panel);padding:0.3rem 0.6rem;border-radius:3px}}
.store-raw{{background:var(--panel);border:1px solid var(--border);padding:1rem;border-radius:4px;overflow-x:auto;font-family:monospace;font-size:0.85rem;white-space:pre}}
.search-result{{background:var(--panel);border:1px solid var(--border);padding:1rem;margin-bottom:1rem;border-radius:4px}}
.search-result a{{font-size:1.1rem}}
.search-result p{{color:var(--dim);font-size:0.9rem;margin-top:0.3rem}}
</style>
<script src="https://unpkg.com/htmx.org@1.9.12"></script>
</head>
<body>
<header>
  <h1>[EMOJI] ATLAS DOCS</h1>
  <input type="search" placeholder="Search docs + stores…"
         hx-get="/search" hx-target="#content" hx-trigger="keyup changed delay:200ms, search"
         name="q" value="">
  <span style="color:var(--dim);font-size:0.85rem">{len(INDEX)} items</span>
</header>
<main>
  <nav id="sidebar">
    <h2>Documents</h2>
    {''.join(f'<a href="/doc/{it["name"]}" hx-target="#content">{it["title"][:40]}</a>' for it in INDEX if it['path'].startswith('/doc/'))}
    <h2>Stores</h2>
    {''.join(f'<a href="/store/{it["name"]}" hx-target="#content">{it["title"][:40]}<span class="badge">json</span></a>' for it in INDEX if it['path'].startswith('/store/'))}
  </nav>
  <article id="content">
    {body_html}
  </article>
</main>
</body>
</html>'''

    def do_GET(self):
        p = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(p.query)

        if p.path == "/":
            body = self._index_page()
            self._send(200, "text/html; charset=utf-8", self._page("Index", body))
            return

        if p.path == "/health":
            self._send(200, "application/json", json.dumps({"status": "ok", "items": len(INDEX)}))
            return

        if p.path == "/search":
            term = q.get("q", [""])[0].lower()
            body = self._search_page(term)
            self._send(200, "text/html; charset=utf-8", self._page(f"Search: {term}" if term else "Search", body))
            return

        if p.path.startswith("/doc/"):
            name = p.path[5:]
            fp = DOCS_DIR / name
            if fp.exists():
                html = SimpleMarkdown(fp.read_text()).to_html()
                self._send(200, "text/html; charset=utf-8", self._page(name, html))
                return

        if p.path.startswith("/store/"):
            name = p.path[7:]
            fp = STORES_DIR / name
            if fp.exists():
                data = json.load(open(fp))
                pretty = json.dumps(data, indent=2, default=str)
                body = f'<h1>{name}</h1><div class="stats"><span>{len(pretty)} chars</span><span>{type(data).__name__}</span></div><pre class="store-raw">{pretty}</pre>'
                self._send(200, "text/html; charset=utf-8", self._page(name, body))
                return

        self._send(404, "text/plain", "Not found")

    def _index_page(self):
        docs = [it for it in INDEX if it['path'].startswith('/doc/')]
        stores = [it for it in INDEX if it['path'].startswith('/store/')]
        return f'''
        <h1>ATLAS Documentation Library</h1>
        <div class="stats">
          <span>[EMOJI] {len(docs)} documents</span>
          <span>[PKG] {len(stores)} stores</span>
          <span>[SRCH] Type in the search bar above</span>
        </div>
        <p>Search across all markdown docs and JSON stores. Click any item in the sidebar to browse.</p>
        <h2>Latest additions</h2>
        <ul>
          <li><a href="/doc/consolidation_plan_v0.json">consolidation_plan_v0.json</a> — Functionality consolidation plan</li>
          <li><a href="/doc/loose_file_inventory_v0.json">loose_file_inventory_v0.json</a> — Loose file classification</li>
        </ul>
        '''

    def _search_page(self, term):
        if not term:
            return '<p>Type a search term above to find docs and stores.</p>'
        hits = []
        for it in INDEX:
            score = 0
            if term in it['title'].lower():
                score += 10
            if term in it['name'].lower():
                score += 5
            if term in it.get('preview', '').lower():
                score += 3
            if score:
                hits.append((score, it))
        hits.sort(key=lambda x: -x[0])
        if not hits:
            return f'<p>No results for "<strong>{term}</strong>"</p>'
        out = [f'<h1>Search: "{term}"</h1><p>{len(hits)} results</p>']
        for score, it in hits[:30]:
            badge = '<span class="badge">json</span>' if it['path'].startswith('/store/') else '<span class="badge">doc</span>'
            out.append(f'<div class="search-result"><a href="{it["path"]}" hx-target="#content">{it["title"]} {badge}</a><p>{it["preview"][:180]}…</p></div>')
        return '\n'.join(out)

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 7804
    srv = HTTPServer(("", port), Handler)
    print(f"ATLAS Docs Server on http://localhost:{port}/")
    print(f"  Serving {len(INDEX)} items from DOCS/atlas/ + stores/")
    srv.serve_forever()
