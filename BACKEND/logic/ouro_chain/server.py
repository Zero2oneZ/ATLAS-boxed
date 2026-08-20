# ouro_chain/server.py — HTTP server serving compiled chains as SVG·.bb
# Every ouro chain gets both .md and .svg on disk. The SVG is the canonical visual.
# Client loads SVG, composites layers, filters, trains — server only emits structure.

import json, os, sys, re, hashlib
from pathlib import Path
from datetime import datetime, timezone
from http.server import HTTPServer, BaseHTTPRequestHandler

# Resolve project root
ATLAS = Path(__file__).resolve().parents[3]
LOGIC = ATLAS / "BACKEND" / "logic"
STORES = ATLAS / "stores" / "ouro_chains"

sys.path.insert(0, str(LOGIC / "ouro_chain"))
from runner import OuroRunner, FileSnapshot, AgentJob
from svg_emit import emit_ouro_svg, emit_interactive_svg

PORT = 7822


def _parse_chain_md(text: str) -> list[dict]:
    """Parse a compiled ouro chain markdown back into piece dicts for SVG emission."""
    pieces = []
    # Split by piece headers
    raw_pieces = re.split(r"\n(?=\s*-\s*<>\s*-\s*\b(job_start|stdout|created|modified|deleted|job_end)\s*)", text)
    for i in range(1, len(raw_pieces), 2):
        kind = raw_pieces[i].strip()
        body = raw_pieces[i+1] if i+1 < len(raw_pieces) else ""
        piece = {"kind": kind}

        if kind == "job_start":
            m = re.search(r"Agent:\s*(.+)\n", body)
            piece["agent_id"] = m.group(1).strip() if m else "?"
            m = re.search(r"Jurisdiction:\s*(.+)\n", body)
            piece["jurisdiction"] = m.group(1).strip() if m else "?"
            m = re.search(r"Task:\s*(.+)\n", body)
            piece["task"] = m.group(1).strip() if m else "?"
            m = re.search(r"Model:\s*(.+)\n", body)
            piece["model"] = m.group(1).strip() if m else "?"

        elif kind == "stdout":
            # Capture everything between ``` markers
            m = re.search(r"```\n(.*?)\n```", body, re.S)
            piece["output"] = m.group(1) if m else ""
            m = re.search(r"Exit code:\s*(\d+)", body)
            piece["exit_code"] = int(m.group(1)) if m else 0
            m = re.search(r"Elapsed:\s*([\d.]+)s", body)
            piece["elapsed_seconds"] = float(m.group(1)) if m else 0.0

        elif kind == "created":
            m = re.search(r"File:\s*(.+)\n", body)
            piece["file"] = m.group(1).strip() if m else "?"
            m = re.search(r"Lines:\s*(\d+)", body)
            piece["lines"] = int(m.group(1)) if m else 0
            m = re.search(r"SHA256:\s*([a-f0-9]+)", body)
            piece["sha256"] = m.group(1) if m else "?"
            m = re.search(r"Preview:\n```\n(.*?)\n```", body, re.S)
            piece["context"] = m.group(1) if m else ""

        elif kind == "modified":
            m = re.search(r"File:\s*(.+)\n", body)
            piece["file"] = m.group(1).strip() if m else "?"
            m = re.search(r"\+(\d+)\s*/\s*-(\d+)", body)
            if m:
                piece["lines_added"] = int(m.group(1))
                piece["lines_removed"] = int(m.group(2))
            m = re.search(r"Before:\s*([a-f0-9]+)", body)
            piece["sha256_before"] = m.group(1) if m else "?"
            m = re.search(r"After:\s*([a-f0-9]+)", body)
            piece["sha256_after"] = m.group(1) if m else "?"
            m = re.search(r"Unified diff:\n```diff\n(.*?)\n```", body, re.S)
            piece["diff"] = m.group(1) if m else ""

        elif kind == "deleted":
            m = re.search(r"File:\s*(.+)\n", body)
            piece["file"] = m.group(1).strip() if m else "?"
            m = re.search(r"Was\s*(\d+)\s*lines", body)
            piece["lines_before"] = int(m.group(1)) if m else 0
            m = re.search(r"SHA256:\s*([a-f0-9]+)", body)
            piece["sha256_before"] = m.group(1) if m else "?"

        elif kind == "job_end":
            m = re.search(r"Files changed:\s*(\d+)", body)
            piece["files_changed"] = int(m.group(1)) if m else 0
            m = re.search(r"Exit code:\s*(\d+)", body)
            piece["exit_code"] = int(m.group(1)) if m else 0
            m = re.search(r"Ended:\s*(.+?)\n", body)
            piece["ended_at"] = m.group(1).strip() if m else ""

        pieces.append(piece)
    return pieces


def _chain_files() -> list[Path]:
    if not STORES.exists():
        return []
    return sorted(STORES.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # quiet

    def _json(self, data, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def _svg(self, svg_text, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "image/svg+xml")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(svg_text.encode())

    def _html(self, html, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "text/html")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(html.encode())

    def do_GET(self):
        p = self.path
        if p == "/health":
            return self._json({"ok": True, "port": PORT, "chains": len(_chain_files())})

        if p == "/api/chains":
            files = _chain_files()
            return self._json({
                "chains": [
                    {"id": f.stem, "mtime": f.stat().st_mtime, "bytes": f.stat().st_size}
                    for f in files
                ]
            })

        if p.startswith("/api/chains/") and p.endswith(".svg"):
            import urllib.parse
            chain_id = urllib.parse.unquote(p[len("/api/chains/"):-len(".svg")])
            md_path = STORES / f"{chain_id}.md"
            if not md_path.exists():
                return self._json({"error": "not found"}, 404)
            pieces = _parse_chain_md(md_path.read_text())
            svg = emit_interactive_svg(pieces, chain_id)
            return self._svg(svg)

        if p.startswith("/api/chains/") and p.endswith(".md"):
            import urllib.parse
            chain_id = urllib.parse.unquote(p[len("/api/chains/"):-len(".md")])
            md_path = STORES / f"{chain_id}.md"
            if not md_path.exists():
                return self._json({"error": "not found"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", "text/markdown")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(md_path.read_bytes())
            return

        if p.startswith("/api/chains/"):
            import urllib.parse
            chain_id = urllib.parse.unquote(p[len("/api/chains/"):])
            md_path = STORES / f"{chain_id}.md"
            if not md_path.exists():
                return self._json({"error": "not found"}, 404)
            pieces = _parse_chain_md(md_path.read_text())
            return self._json({"id": chain_id, "pieces": pieces})

        if p == "/" or p == "/index.html":
            chains = _chain_files()
            rows = ""
            for f in chains[:50]:
                import urllib.parse
                cid = f.stem
                cid_enc = urllib.parse.quote(cid, safe='')
                rows += f'<tr><td><a href="/viewer?chain={cid_enc}">{cid[:60]}</a></td><td>{f.stat().st_size}</td></tr>\n'
            html = f"""<!doctype html>
<html>
<head><title>Ouro Chain Viewer</title>
<style>
body {{ font-family: system-ui; background:#0b0f14; color:#c0d6e4; margin:20px; }}
a {{ color:#8cebf8; }} table {{ border-collapse:collapse; width:100%; margin-top:10px; }}
th,td {{ padding:6px 10px; text-align:left; border-bottom:1px solid #1a2330; }}
th {{ color:#8cebf8; }}
</style>
</head>
<body>
<h2>Ouro Chain Index</h2>
<p>Backend-rendered SVG·.bb chain documents. Click a chain to view.</p>
<table>
<tr><th>Chain ID</th><th>Size (bytes)</th></tr>
{rows}
</table>
</body>
</html>"""
            return self._html(html)

        if p.startswith("/viewer"):
            import urllib.parse
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(p).query)
            chain_id = qs.get("chain", [""])[0].replace(" ", "+")
            if not chain_id:
                return self._html("<p>Missing ?chain=</p>", 400)
            svg_path = STORES / f"{chain_id}.svg"
            if not svg_path.exists():
                return self._html("<p>SVG not found for this chain.</p>", 404)
            svg_body = svg_path.read_text()
            # Strip XML prolog so it inlines cleanly
            svg_body = svg_body.replace('<?xml version="1.0" encoding="UTF-8"?>', "")
            html = f"""<!doctype html>
<html>
<head><title>{chain_id} — Ouro Chain</title>
<style>
body {{ margin:0; background:#0b0f14; overflow:auto; }}
#svg-container {{ width:100%; min-height:100vh; display:flex; justify-content:center; padding:20px; box-sizing:border-box; }}
svg {{ max-width:100%; height:auto; }}
</style>
</head>
<body>
<div id="svg-container">
{svg_body}
</div>
<p style="text-align:center; color:#6b8fa3; font-family:system-ui; font-size:12px; padding-bottom:40px;">
  Use <code>ouroChain.filter('created')</code> / <code>ouroChain.sortBy('depth')</code> in browser console.
</p>
</body>
</html>"""
            return self._html(html)

        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        p = self.path
        if p == "/api/compile":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode()
            data = json.loads(body) if body else {}
            chain_id = data.get("chain_id", "unknown")
            pieces = data.get("pieces", [])
            interactive = data.get("interactive", True)
            svg = emit_interactive_svg(pieces, chain_id) if interactive else emit_ouro_svg(pieces, chain_id)
            # Save to disk
            out_svg = STORES / f"{chain_id}.svg"
            out_svg.write_text(svg)
            return self._json({"ok": True, "svg_path": str(out_svg), "bytes": len(svg)})

        if p == "/api/ingest":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode()
            data = json.loads(body) if body else {}
            md_text = data.get("markdown", "")
            chain_id = data.get("chain_id", "chain")
            pieces = _parse_chain_md(md_text)
            svg = emit_interactive_svg(pieces, chain_id)
            out_svg = STORES / f"{chain_id}.svg"
            out_svg.write_text(svg)
            return self._json({"ok": True, "pieces": len(pieces), "svg_path": str(out_svg)})

        self.send_response(404)
        self.end_headers()


def main():
    os.chdir(ATLAS)
    STORES.mkdir(parents=True, exist_ok=True)
    srv = HTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[ouro_chain] serving on http://0.0.0.0:{PORT}")
    print(f"[ouro_chain] chains dir: {STORES}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
