#!/data/Projects/ATLAS/.venv/bin/python3
"""browser_core — NIXSTRING_BROWSER backend renderer.

One backend that any ATLAS frontend, the Electron shell, or an MCP agent can call
for every GUI case: render a page, serve the browser chrome, set a theme,
inject a script, or fetch a component.

Port: ATLAS_GUI_PORT (default 7805)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import string
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

ATLAS = Path("/data/Projects/ATLAS")
BROWSER_DIR = ATLAS / "_NIXSTRING_BROWSER"
BACKEND_DIR = BROWSER_DIR / "backend"
CACHE_DIR = BACKEND_DIR / "cache"
SHELL_DIR = BROWSER_DIR / ".nixstring_shell"
RENDERER_DIR = SHELL_DIR
THEME_PATH = ATLAS / "passes" / "theme_active_v0.json"
REGISTRY_PATH = BACKEND_DIR / "registry.json"
# INJECT_QUEUE removed — endpoint gated out 2026-08-19

# Make theme_engine importable from this directory.
if str(BACKEND_DIR) not in __import__("sys").path:
    __import__("sys").path.insert(0, str(BACKEND_DIR))
from theme_engine import active_theme, theme_css, update_theme, DEFAULT_THEME

# The client-side secrets vault (2026-08-19). Loaded by file location —
# sys.path-order traps make bare imports unsafe in this stack.
import importlib.util as _ilu
_sv_spec = _ilu.spec_from_file_location(
    "secrets_vault_store", ATLAS / "BACKEND" / "logic" / "secrets_vault" / "store.py")
secrets_vault = _ilu.module_from_spec(_sv_spec)
_sv_spec.loader.exec_module(secrets_vault)

PORT = int(os.environ.get("ATLAS_GUI_PORT", "7805"))
VERSION = "0.1.0"

# Static asset aliases for chrome/overlay surfaces.
static_aliases = {
    # legacy aliases for backward compatibility
    "/gui/static/svg_unified_runtime.js": "basement/svg_unified_runtime.js",
    "/gui/static/inspector.js": "basement/inspector.js",
    "/gui/static/webgl_router.js": "basement/webgl_router.js",
    "/browser/static/svg_unified_runtime.js": "basement/svg_unified_runtime.js",
    "/browser/static/inspector.js": "basement/inspector.js",
    "/browser/static/webgl_router.js": "basement/webgl_router.js",
    "/browser/static/client_render.js": "inner/client_render.js",
    "/browser/static/router.js": "basement/router.js",
    "/browser/static/concierge.js": "basement/concierge.js",
    # basement layer
    "/browser/static/basement/tabs.js": "basement/tabs.js",
    "/browser/static/basement/menu_bar.js": "basement/menu_bar.js",
    "/browser/static/basement/tool_shelf.js": "basement/tool_shelf.js",
    "/browser/static/basement/history_store.js": "basement/history_store.js",
    "/browser/static/basement/cookie_store.js": "basement/cookie_store.js",
    "/browser/static/basement/bottombar.js": "basement/bottombar.js",
    "/browser/static/basement/router.js": "basement/router.js",
    "/browser/static/basement/chrome.js": "basement/chrome.js",
    "/browser/static/basement/inspector.js": "basement/inspector.js",
    "/browser/static/basement/svg_unified_runtime.js": "basement/svg_unified_runtime.js",
    "/browser/static/basement/webgl_router.js": "basement/webgl_router.js",
    "/browser/static/basement/concierge.js": "basement/concierge.js",
    # inner layer
    "/browser/static/inner/sandbox.js": "inner/sandbox.js",
    "/browser/static/inner/dom_host.js": "inner/dom_host.js",
    "/browser/static/inner/render_engine.js": "inner/render_engine.js",
    "/browser/static/inner/css_animator.js": "inner/css_animator.js",
    "/browser/static/inner/mcp_animator.js": "inner/mcp_animator.js",
    "/browser/static/inner/client_render.js": "inner/client_render.js",
    "/browser/static/inner/content_router.js": "inner/content_router.js",
    # cursor lens overlay (AI-powered mouse surface)
    "/browser/static/cursor_lens/overlay.js": "cursor_lens/overlay.js",
    "/browser/static/cursor_lens/overlay.css": "cursor_lens/overlay.css",
    "/browser/static/cursor_lens/overlay.html": "cursor_lens/overlay.html",
    "/browser/static/cursor_lens/overlay_native.js": "cursor_lens/overlay_native.js",
    "/browser/static/cursor_lens/overlay_three.js": "cursor_lens/overlay_three.js",
    "/browser/static/cursor_lens/three.min.js": "cursor_lens/three.min.js",
    "/browser/static/cursor_lens/workbench.html": "cursor_lens/workbench.html",
    "/browser/static/cursor_lens/workbench.js": "cursor_lens/workbench.js",
}


def _cid(*parts: Any) -> str:
    return hashlib.blake2b("|".join(str(p) for p in parts).encode(), digest_size=6).hexdigest()


# CORS allowlist: the backend binds 127.0.0.1, so only loopback origins,
# file:// (Origin "null"), and atlas:// origins are legitimate. Replacing the
# prior `Access-Control-Allow-Origin: *` blocks any random web origin from
# driving /gui/inject, /gui/component, /gui/theme, etc.
_LOOPBACK_ORIGIN_RE = re.compile(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$", re.IGNORECASE)


def _cors_origin(handler) -> str | None:
    origin = handler.headers.get("Origin")
    if not origin:
        return None
    if origin.startswith("atlas://") or origin.startswith("nixstring://"):
        return origin
    if _LOOPBACK_ORIGIN_RE.match(origin):
        return origin
    return None


def _send_cors(handler):
    origin = _cors_origin(handler)
    if origin is not None:
        handler.send_header("Access-Control-Allow-Origin", origin)
        handler.send_header("Vary", "Origin")
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type")


def _script_safe(text: str) -> str:
    """Escape `</script` so inline JS/JSON interpolated into a <script> block
    can't prematurely close the element. `\\/` is valid inside JS strings and
    JSON strings, so the content still parses."""
    return re.sub(r"</script", r"<\\/script", text or "", flags=re.IGNORECASE)


def _json_response(handler, data: Any, status: int = 200):
    body = json.dumps(data, indent=2).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    _send_cors(handler)
    handler.end_headers()
    handler.wfile.write(body)


def _text_response(handler, text: str, content_type: str = "text/plain", status: int = 200):
    body = text.encode()
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    _send_cors(handler)
    handler.end_headers()
    handler.wfile.write(body)


def _load_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def _save_json(path: Path, data: Any):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))


# ── Component / template registry ─────────────────────────────────────────

BUILTIN_COMPONENTS = {
    "card": {
        "html": """<div class="atlas-card" style="background:var(--bg2);border:1px solid var(--bg3);border-radius:8px;padding:14px;color:var(--fg);">
  <h3 style="margin:0 0 8px;color:var(--accent)">${title}</h3>
  <p style="margin:0;color:var(--fg2);font-size:13px">${body}</p>
</div>""",
        "css": ".atlas-card { transition: border-color .15s; } .atlas-card:hover { border-color: var(--accent); }",
        "js": "",
    },
    "button": {
        "html": """<button class="atlas-btn" style="background:var(--accent);color:var(--bg);border:none;border-radius:6px;padding:8px 14px;cursor:pointer;font-family:var(--font);">${label}</button>""",
        "css": ".atlas-btn:hover { filter: brightness(1.1); }",
        "js": "",
    },
    "codeblock": {
        "html": """<pre class="atlas-code" style="background:var(--bg);border:1px solid var(--bg3);border-radius:8px;padding:14px;color:var(--fg);font-family:var(--mono);font-size:12px;overflow:auto"><code>${code}</code></pre>""",
        "css": "",
        "js": "",
    },
}


def _registry() -> dict:
    reg = _load_json(REGISTRY_PATH, {})
    merged = dict(BUILTIN_COMPONENTS)
    merged.update(reg.get("components", {}))
    return {"components": merged}


def _render_template(template: str, data: dict) -> str:
    """Render a template string with ${key} placeholders."""
    tpl = string.Template(template)
    return tpl.safe_substitute(data)


# ── Chrome assembly ────────────────────────────────────────────────────────

CHROME_CSS_BASE = """
/* atlas-browser chrome — backend-generated base */
* { box-sizing: border-box; }
:root {
  --chrome-h: 88px;
  --bottombar-h: 28px;
  --shelf-w: 54px;
}
html, body {
  margin: 0; padding: 0; height: 100%;
  background: var(--bg);
  color: var(--fg);
  font: 13px/1.4 var(--font);
  overflow: hidden;
}
/* ── master left tool shelf (Explorer rail) ─────────────────────── */
#tool-shelf {
  position: fixed; left: 0; top: 0; bottom: 0; width: var(--shelf-w);
  display: flex; flex-direction: column; align-items: center; gap: 8px;
  padding: 10px 0 12px;
  background: linear-gradient(180deg, var(--bg2), var(--bg));
  border-right: 1px solid var(--bg3);
  z-index: 110;
}
.ts-group { display: flex; flex-direction: column; gap: 7px; }
.ts-spacer { flex: 1; }
.ts-btn {
  width: 38px; height: 38px; border-radius: 10px; border: 1px solid var(--bg3);
  background: transparent; color: var(--fg2); cursor: pointer; font-size: 17px; line-height: 1;
  display: flex; align-items: center; justify-content: center; transition: .15s;
}
.ts-btn:hover { color: var(--fg); background: var(--bg3); border-color: var(--accent); }
.ts-btn.on { color: var(--accent); border-color: var(--accent); box-shadow: 0 0 18px -6px var(--accent); }
/* top chrome (sits to the right of the shelf) */
#chrome {
  position: fixed; top: 0; left: var(--shelf-w); right: 0; height: var(--chrome-h);
  background: linear-gradient(180deg, var(--bg2), var(--bg));
  border-bottom: 1px solid var(--bg3);
  display: flex; flex-direction: row;
  z-index: 100;
}
#chrome-right { flex: 1; display: flex; flex-direction: column; min-width: 0; }
#tabstrip {
  flex: 1; display: flex; align-items: flex-end; gap: 2px;
  padding: 6px 8px 0; overflow-x: auto;
}
#tabstrip::-webkit-scrollbar { height: 0; }
.tab {
  display: flex; align-items: center; gap: 6px;
  min-width: 120px; max-width: 220px;
  padding: 6px 10px; border-radius: 8px 8px 0 0;
  background: var(--bg2); color: var(--fg2); cursor: pointer;
  border: 1px solid transparent; border-bottom: none;
  font-size: 12px; user-select: none; white-space: nowrap;
}
.tab.active { background: var(--bg3); color: var(--fg); border-color: var(--bg3); }
.tab.pinned { min-width: 44px; max-width: 44px; justify-content: center; padding: 6px 0; }
.tab.pinned .title { display: none; }
.tab .title { flex: 1; overflow: hidden; text-overflow: ellipsis; }
.tab .x { opacity: 0.5; padding: 0 4px; border-radius: 4px; }
.tab .x:hover { opacity: 1; background: var(--danger); color: white; }
.tab .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--fg2); flex-shrink: 0; }
.tab.loading .dot { background: var(--accent); animation: pulse 1.2s infinite; }
@keyframes pulse { 50% { opacity: 0.4; } }
#omnibar { height: 40px; display: flex; align-items: center; gap: 4px; padding: 0 8px; border-top: 1px solid var(--bg3); background: var(--bg); }
#omnibar button { background: transparent; color: var(--fg2); border: none; padding: 4px 10px; border-radius: 6px; cursor: pointer; font-size: 14px; }
#omnibar button:hover { background: var(--bg3); color: var(--fg); }
#url { flex: 1; height: 28px; padding: 0 12px; background: var(--bg2); color: var(--fg); border: 1px solid var(--bg3); border-radius: 14px; outline: none; font-family: inherit; }
#url:focus { border-color: var(--accent); }
#bottombar { position: fixed; bottom: 0; left: var(--shelf-w); right: 0; height: var(--bottombar-h); background: linear-gradient(0deg, var(--bg2), var(--bg)); border-top: 1px solid var(--bg3); display: flex; align-items: center; gap: 8px; padding: 0 10px; z-index: 95; font-size: 12px; color: var(--fg2); user-select: none; }
#inspector { position: fixed; bottom: var(--bottombar-h); left: var(--shelf-w); right: 0; height: 320px; background: var(--bg); border-top: 1px solid var(--bg3); display: flex; flex-direction: column; z-index: 90; transition: transform .18s ease; }
body.insp-closed #inspector { transform: translateY(100%); }
/* deterministic SVG tornado background (nixstring_renderer :7810) — viewport area, full-window on chrome-hidden */
#__nixstring_stack { top: var(--chrome-h); left: var(--shelf-w); right: 0; bottom: var(--bottombar-h); }
body.chrome-hidden #__nixstring_stack { top: 0; left: 0; right: 0; bottom: 0; }
/* Ctrl+Shift+B: collapse just the top chrome (omnibar + tabstrip); keep shelf + content */
body.chrome-collapsed #chrome { display: none !important; }
body.chrome-collapsed #viewport { top: 0 !important; }
body.chrome-collapsed #__nixstring_stack { top: 0 !important; }
"""


def _serve_file(path: Path, handler, content_type: str):
    if not path.exists():
        _json_response(handler, {"error": "not found"}, 404)
        return
    body = path.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    _send_cors(handler)
    handler.end_headers()
    handler.wfile.write(body)


def gui_client_js() -> str:
    """Return the client library as an inline script string."""
    return f"""
(() => {{
  const GUI = 'http://127.0.0.1:{PORT}';
  const atlasGui = window.atlasGui || {{}};
  async function post(path, body) {{
    const r = await fetch(GUI + path, {{
      method: 'POST',
      headers: {{'Content-Type': 'application/json'}},
      body: JSON.stringify(body || {{}}),
    }});
    return r.json();
  }}
  async function get(path) {{
    const r = await fetch(GUI + path);
    return r.json();
  }}
  atlasGui.render = (template, data, opts) => post('/gui/render', {{template, data, ...(opts || {{}})}});
  atlasGui.theme = (spec) => post('/gui/theme', spec || {{}});
  atlasGui.inject = (script, target) => post('/gui/inject', {{target: target || 'chrome', script}});
  atlasGui.components = () => get('/gui/component');
  atlasGui.health = () => get('/health');
  window.atlasGui = atlasGui;
}})();
"""


def _chrome_document() -> str:
    theme = active_theme()
    css = theme_css(theme.get("vars")) + "\n" + CHROME_CSS_BASE
    theme_json = json.dumps(theme)
    # Read the real renderer JS from disk if it exists; otherwise use stubs.
    chrome_js_path = RENDERER_DIR / "chrome.js"
    chrome_js = chrome_js_path.read_text() if chrome_js_path.exists() else "console.log('[gui] chrome.js stub');"
    inspector_js_path = RENDERER_DIR / "inspector.js"
    inspector_js = inspector_js_path.read_text() if inspector_js_path.exists() else ""
    webgl_js_path = RENDERER_DIR / "webgl_router.js"
    webgl_js = webgl_js_path.read_text() if webgl_js_path.exists() else ""
    svg_js_path = RENDERER_DIR / "svg_unified_runtime.js"
    svg_js = svg_js_path.read_text() if svg_js_path.exists() else ""

    html = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>atlas-browser</title>
  <style>
{css}
  </style>
</head>
<body>
  <div id="chrome">
    <div id="omnibar">
      <button data-nav="back">◀</button>
      <button data-nav="forward">▶</button>
      <button data-nav="reload">↻</button>
      <input id="url" type="text" placeholder="url or search…">
    </div>
  </div>

  <div id="bottombar">
    <div id="bb-left">
      <span id="bb-secure" title="security status">🔒</span>
      <span id="bb-domain">—</span>
      <span id="bb-page-status"></span>
    </div>
    <div id="bb-center">
      <span id="bb-smart" title="smart browser chunks stored">🧠 —</span>
      <span id="bb-nixi" title="Nixi sandbox status">🌀 —</span>
      <span id="bb-transformer" title="transformer cycle">⚙️ —</span>
      <span id="bb-progress" class="hidden"><span class="bar"></span></span>
    </div>
    <div id="bb-right">
      <button id="bb-toggle-fireworks" title="toggle pixel fireworks">🎆</button>
      <button id="bb-toggle-webgl" title="toggle WebGL overlay">🕸️</button>
      <button id="bb-toggle-inspector" title="toggle inspector">🔍</button>
      <span id="bb-zoom">100%</span>
    </div>
  </div>

  <div id="inspector">
    <div id="insp-header">
      <div id="insp-tabs">
        <button class="insp-tab active" data-view="captures">network <span class="badge" id="b-captures">0</span></button>
        <button class="insp-tab" data-view="muts">muts <span class="badge" id="b-muts">0</span></button>
        <button class="insp-tab" data-view="console">console <span class="badge" id="b-console">0</span></button>
        <button class="insp-tab" data-view="storage">storage <span class="badge" id="b-storage">0</span></button>
        <button class="insp-tab" data-view="links">links <span class="badge" id="b-links">0</span></button>
        <button class="insp-tab" data-view="focus">focus <span class="badge" id="b-focus">0</span></button>
        <button class="insp-tab" data-view="smart">smart <span class="badge" id="b-smart">0</span></button>
      </div>
      <div id="insp-ctrls">
        <input id="insp-filter" type="text" placeholder="filter…">
        <button id="insp-pause">pause</button>
        <button id="insp-clear">clear</button>
        <button id="insp-close">×</button>
      </div>
    </div>
    <div id="insp-body">
      <div class="insp-view active" data-view="captures"></div>
      <div class="insp-view" data-view="muts"></div>
      <div class="insp-view" data-view="console"></div>
      <div class="insp-view" data-view="storage"></div>
      <div class="insp-view" data-view="links"></div>
      <div class="insp-view" data-view="focus"></div>
      <div class="insp-view" data-view="smart"></div>
    </div>
  </div>

  <script>
    window.__atlasTheme = {_script_safe(theme_json)};
  </script>
  <script>
{_script_safe(gui_client_js())}
  </script>
  <script>
{_script_safe(svg_js)}
  </script>
  <script>
{_script_safe(chrome_js)}
  </script>
  <script>
{_script_safe(inspector_js)}
  </script>
  <script>
{_script_safe(webgl_js)}
  </script>
</body>
</html>"""
    return html


def _browser_chrome_document() -> str:
    """Serve the canonical chrome entry — basement/index.html (the chrome IS
    the basement's document; moved 2026-08-02 from the shell root) with the
    theme injected."""
    chrome_html_path = RENDERER_DIR / "basement" / "index.html"
    if not chrome_html_path.exists():
        chrome_html_path = RENDERER_DIR / "chrome.html"  # pre-move layout
        if not chrome_html_path.exists():
            return _chrome_document()
    theme = active_theme()
    css = theme_css(theme.get("vars"))
    custom_css = (theme.get("vars") or {}).get("customCss", "")
    if custom_css:
        css += "\n" + custom_css
    theme_block = f"\n/* backend-injected theme */\n{css}\n"
    html = chrome_html_path.read_text()
    html = html.replace(
        '<style id="theme-style"></style>',
        f'<style id="theme-style">{theme_block}</style>'
    )
    html = html.replace(
        'window.__ATLAS_BROWSER?.api || \'\'',
        f'window.__ATLAS_BROWSER?.api || "http://127.0.0.1:{PORT}"'
    )
    return html


def _cursor_lens_overlay_document() -> str:
    """Serve the native cursor-lens overlay page with theme injected."""
    overlay_html_path = RENDERER_DIR / "cursor_lens" / "overlay.html"
    if not overlay_html_path.exists():
        return "<!doctype html><html><body>overlay.html missing</body></html>"
    theme = active_theme()
    css = theme_css(theme.get("vars"))
    theme_block = f"\n/* backend-injected theme */\n{css}\n"
    html = overlay_html_path.read_text()
    html = html.replace(
        '<link rel="stylesheet" href="/browser/static/cursor_lens/overlay.css">',
        f'<style>{theme_block}</style><link rel="stylesheet" href="/browser/static/cursor_lens/overlay.css">'
    )
    html = html.replace(
        'window.__ATLAS_BROWSER?.api || \'\'',
        f'window.__ATLAS_BROWSER?.api || "http://127.0.0.1:{PORT}"'
    )
    return html


def _cursor_lens_workbench_document() -> str:
    """Serve the native cursor-lens workbench page with theme injected."""
    workbench_html_path = RENDERER_DIR / "cursor_lens" / "workbench.html"
    if not workbench_html_path.exists():
        return "<!doctype html><html><body>workbench.html missing</body></html>"
    theme = active_theme()
    css = theme_css(theme.get("vars"))
    theme_block = f"\n/* backend-injected theme */\n:root {{ --accent: #00ffcc; }}\n{css}\n"
    html = workbench_html_path.read_text()
    html = html.replace(
        '<style id="theme-block"></style>',
        f'<style id="theme-block">{theme_block}</style>'
    )
    return html


def _svg_dev_document(mode: str = "classic") -> str:
    """Minimal dev popup that shows only the SVG renderer loop.

    mode: 'classic' uses /tick, 'coil' uses /tick/coil (Experiment 1),
    'fluid' uses /tick/fluid (Experiment 2), 'feed' is a drag-drop square timeline.
    """
    if mode == "fluid":
        return _svg_dev_fluid_document()
    if mode == "feed":
        return _svg_dev_feed_document()

    theme = active_theme()
    css = theme_css(theme.get("vars"))
    tick_path = "/tick/coil" if mode == "coil" else "/tick"
    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ATLAS SVG dev popup · {mode}</title>
  <style>
    html, body {{ margin: 0; height: 100%; overflow: hidden; background: var(--bg); color: var(--fg); }}
    #status {{
      position: fixed; top: 8px; left: 8px; z-index: 100;
      font: 12px monospace; color: #00ffcc; background: rgba(0,0,0,0.5);
      padding: 4px 8px; border-radius: 4px; pointer-events: none;
    }}
  </style>
  <style>{css}</style>
</head>
<body>
  <div id="status">connecting to renderer :7810 ({mode})…</div>
  <script>
    (() => {{
      const RENDERER = 'http://127.0.0.1:7810{tick_path}';
      const mouse = {{ x: Math.round(window.innerWidth / 2), y: Math.round(window.innerHeight / 2) }};
      let running = true;
      let lockShown = false;

      document.addEventListener('mousemove', (e) => {{ mouse.x = e.clientX; mouse.y = e.clientY; }});

      function stackContainer() {{
        let c = document.getElementById('__nixstring_stack');
        if (!c) {{
          c = document.createElement('div');
          c.id = '__nixstring_stack';
          c.style.cssText = 'position:fixed;top:0;left:0;width:100%;height:100%;z-index:2;pointer-events:none;overflow:hidden;';
          document.body.appendChild(c);
        }}
        return c;
      }}

      const statusEl = document.getElementById('status');
      async function tick() {{
        if (!running) return;
        try {{
          const r = await fetch(RENDERER, {{
            method: 'POST',
            headers: {{ 'Content-Type': 'application/json' }},
            body: JSON.stringify(mouse),
          }});
          const data = await r.json();
          const c = stackContainer();
          c.innerHTML = '';
          for (const svgXml of data.svg_stack || []) {{
            const wrapper = document.createElement('div');
            wrapper.style.cssText = 'position:absolute;top:0;left:0;width:100%;height:100%;pointer-events:none;';
            wrapper.innerHTML = svgXml;
            c.appendChild(wrapper);
          }}
          const gcTag = (data.gc_culled || 0) > 0 ? ' · gc−' + data.gc_culled + '/+' + data.gc_kept : '';
          if (data.locked && !lockShown) {{
            lockShown = true;
            statusEl.textContent = 'SVG1 LOCKED · cycles=' + data.cycle + gcTag;
          }} else if (data.confirmed) {{
            statusEl.textContent = '3D UNIT CONFIRMED · ' + data.svg_count + ' svgs · unit=' + (data.shader_3d_unit || 0).toFixed(2) + gcTag;
          }} else {{
            statusEl.textContent = 'phase=' + data.phase + ' · svgs=' + data.svg_count + ' · cycle=' + data.cycle + gcTag;
          }}
        }} catch (e) {{
          statusEl.textContent = 'renderer offline: ' + e.message;
        }}
      }}

      setInterval(tick, 16);

      document.addEventListener('keydown', (e) => {{
        if (e.key === 'p' || e.key === 'P') {{
          running = !running;
          statusEl.textContent = running ? 'running' : 'paused';
        }}
      }});
    }})();
  </script>
</body>
</html>"""


def _svg_dev_fluid_document() -> str:
    """Experiment 2 dev popup: fluid morphing sphere with 3 lights.

    Click to start the morph. Drag to place the 3rd light.
    """
    theme = active_theme()
    css = theme_css(theme.get("vars"))
    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ATLAS SVG dev popup · fluid</title>
  <style>
    html, body {{ margin: 0; height: 100%; overflow: hidden; background: var(--bg); color: var(--fg); user-select: none; }}
    #status {{
      position: fixed; top: 8px; left: 8px; z-index: 100;
      font: 12px monospace; color: #00ffcc; background: rgba(0,0,0,0.5);
      padding: 4px 8px; border-radius: 4px; pointer-events: none;
    }}
    #hint {{
      position: fixed; bottom: 8px; left: 8px; z-index: 100;
      font: 12px monospace; color: var(--fg2); background: rgba(0,0,0,0.5);
      padding: 4px 8px; border-radius: 4px; pointer-events: none;
    }}
  </style>
  <style>{css}</style>
</head>
<body>
  <div id="status">click to start fluid morph · drag to move light #3</div>
  <div id="hint">mouse = light #1 · mirror = light #2 · drag = light #3 · P = pause</div>
  <script>
    (() => {{
      const RENDERER = 'http://127.0.0.1:7810/tick/fluid';
      const mouse = {{ x: Math.round(window.innerWidth / 2), y: Math.round(window.innerHeight / 2) }};
      const light3 = {{ x: Math.round(window.innerWidth / 2), y: Math.round(window.innerHeight / 2) }};
      let started = false;
      let startTs = null;
      let running = true;
      let draggingLight3 = false;

      document.addEventListener('mousemove', (e) => {{
        mouse.x = e.clientX;
        mouse.y = e.clientY;
        if (draggingLight3) {{
          light3.x = e.clientX;
          light3.y = e.clientY;
        }}
      }});

      document.addEventListener('mousedown', (e) => {{
        if (!started) {{
          started = true;
          startTs = performance.now();
        }}
        draggingLight3 = true;
        light3.x = e.clientX;
        light3.y = e.clientY;
      }});

      document.addEventListener('mouseup', () => {{ draggingLight3 = false; }});
      document.addEventListener('mouseleave', () => {{ draggingLight3 = false; }});

      function stackContainer() {{
        let c = document.getElementById('__nixstring_stack');
        if (!c) {{
          c = document.createElement('div');
          c.id = '__nixstring_stack';
          c.style.cssText = 'position:fixed;top:0;left:0;width:100%;height:100%;z-index:2;pointer-events:none;overflow:hidden;';
          document.body.appendChild(c);
        }}
        return c;
      }}

      const statusEl = document.getElementById('status');
      async function tick() {{
        if (!running) return;
        try {{
          const elapsed = started ? (performance.now() - startTs) / 1000 : 0;
          const r = await fetch(RENDERER, {{
            method: 'POST',
            headers: {{ 'Content-Type': 'application/json' }},
            body: JSON.stringify({{
              mouse_x: mouse.x,
              mouse_y: mouse.y,
              light3_x: light3.x,
              light3_y: light3.y,
              started: started,
              elapsed: elapsed,
            }}),
          }});
          const data = await r.json();
          const c = stackContainer();
          c.innerHTML = '';
          for (const svgXml of data.svg_stack || []) {{
            const wrapper = document.createElement('div');
            wrapper.style.cssText = 'position:absolute;top:0;left:0;width:100%;height:100%;pointer-events:none;';
            wrapper.innerHTML = svgXml;
            c.appendChild(wrapper);
          }}
          const unit = (data.shader_3d_unit || 0).toFixed(2);
          statusEl.textContent = 'phase=' + data.phase + ' · svgs=' + data.svg_count +
            ' · morph=' + (data.confirmed ? 'done' : (started ? 'running' : 'ready')) +
            ' · unit=' + unit;
        }} catch (e) {{
          statusEl.textContent = 'renderer offline: ' + e.message;
        }}
      }}

      setInterval(tick, 16);

      document.addEventListener('keydown', (e) => {{
        if (e.key === 'p' || e.key === 'P') {{
          running = !running;
          statusEl.textContent = running ? 'running' : 'paused';
        }}
      }});
    }})();
  </script>
</body>
</html>"""


def _svg_dev_feed_document() -> str:
    """Experiment 3 dev popup: drag-and-drop square feed timeline.

    Drop files or text anywhere; each drop mints a colored square that falls into
    a vertical scrollable feed like Twitter.
    """
    theme = active_theme()
    css = theme_css(theme.get("vars"))
    return f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ATLAS SVG dev popup · feed</title>
  <style>
    html, body {{ margin: 0; height: 100%; overflow: hidden; background: var(--bg); color: var(--fg); font-family: var(--font); }}
    #feed {{
      position: fixed; top: 90px; left: 0; right: 0; bottom: 0;
      overflow-y: auto; padding: 16px;
      display: flex; flex-direction: column; align-items: center; gap: 12px;
    }}
    #drop-hint {{
      position: fixed; top: 0; left: 0; right: 0; height: 90px;
      display: flex; align-items: center; justify-content: center;
      background: linear-gradient(180deg, var(--bg2), var(--bg));
      border-bottom: 2px dashed var(--bg3);
      color: var(--fg2); font: 14px var(--font);
      z-index: 10; transition: background 0.15s;
    }}
    #drop-hint.drag-over {{ background: var(--bg3); color: var(--fg); border-color: var(--accent); }}
    .square {{
      width: min(90vw, 480px); aspect-ratio: 1 / 1;
      border-radius: 12px;
      display: flex; flex-direction: column; justify-content: flex-end;
      padding: 14px; box-sizing: border-box;
      color: #fff; text-shadow: 0 1px 2px rgba(0,0,0,0.5);
      font-size: 13px;
      animation: fallIn 0.35s cubic-bezier(0.2, 0.8, 0.2, 1) both;
      flex-shrink: 0;
    }}
    .square .title {{ font-weight: 600; margin-bottom: 4px; }}
    .square .meta {{ opacity: 0.8; font-size: 11px; }}
    @keyframes fallIn {{
      from {{ transform: translateY(-60px) scale(0.85); opacity: 0; }}
      to {{ transform: translateY(0) scale(1); opacity: 1; }}
    }}
  </style>
  <style>{css}</style>
</head>
<body>
  <div id="drop-hint">drop files or text here · square feed</div>
  <div id="feed"></div>
  <script>
    (() => {{
      const feed = document.getElementById('feed');
      const hint = document.getElementById('drop-hint');
      let seq = 0;

      function hashColor(s) {{
        let h = 0;
        for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
        return `hsl(${{h % 360}} 70% 55%)`;
      }}

      function addSquare(label, meta) {{
        const el = document.createElement('div');
        el.className = 'square';
        el.style.background = `linear-gradient(135deg, ${{hashColor(label)}}, #000)`;
        el.innerHTML = `<div class="title">${{label}}</div><div class="meta">${{meta}}</div>`;
        feed.insertBefore(el, feed.firstChild);
        feed.scrollTo({{ top: 0, behavior: 'smooth' }});
      }}

      ['dragenter', 'dragover'].forEach(ev => {{
        document.body.addEventListener(ev, (e) => {{
          e.preventDefault();
          hint.classList.add('drag-over');
        }});
      }});
      ['dragleave', 'drop'].forEach(ev => {{
        document.body.addEventListener(ev, (e) => {{
          e.preventDefault();
          if (ev !== 'dragleave' || e.target === document.body) hint.classList.remove('drag-over');
        }});
      }});

      document.body.addEventListener('drop', async (e) => {{
        e.preventDefault();
        hint.classList.remove('drag-over');
        const dt = e.dataTransfer;

        if (dt.files?.length) {{
          for (const file of dt.files) {{
            const meta = `${{file.type || 'file'}} · ${{file.size}} bytes · #${{++seq}}`;
            addSquare(file.name || 'untitled', meta);
          }}
          return;
        }}

        const text = dt.getData('text/plain');
        if (text) {{
          addSquare(text.slice(0, 60) || 'empty text', `text drop · #${{++seq}}`);
          return;
        }}

        const uri = dt.getData('text/uri-list');
        if (uri) {{
          addSquare(uri.split('\n')[0].slice(0, 60), `link drop · #${{++seq}}`);
        }}
      }});

      // Also mint a square on click for quick testing.
      document.body.addEventListener('click', (e) => {{
        if (e.target.closest('.square')) return;
        addSquare('click drop', `manual · #${{++seq}}`);
      }});
    }})();
  </script>
</body>
</html>"""


# ── MPRIS helpers ──────────────────────────────────────────────────────────

_MPRIS_RE = re.compile(r"(string|int64|double|boolean)\s+([\w.]+)\s*=\s*(.+)")

def _dbus_send(dest: str, path: str, interface: str, member: str, body_type: str = "", body: str = "") -> str:
    args = ["dbus-send", "--session", "--dest=" + dest, "--type=method_call", "--print-reply=literal",
            path, interface + "." + member]
    if body_type:
        args.append(body_type)
    if body:
        args.append(body)
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=5)
        return out.stdout + out.stderr
    except Exception as e:
        return ""

# Matches any dict entry( ... ) block in dbus-send --print-reply=literal output.
# Works for top-level GetAll properties AND nested Metadata entries because
# the lazy (.+?) stops at the first closing ) of the current block.
_DICT_ENTRY_RE = re.compile(
    r'dict entry\(\s*([\w:]+)\s+variant\s+(?:string\s+|uint64\s+|int32\s+|int64\s+|double\s+|boolean\s+)?(.+?)\s*\)',
    re.DOTALL,
)

# Extract the first element from an array [ ... ] value string.
_ARRAY_FIRST_RE = re.compile(r'array\s*\[\s*([^\n\]]+)', re.DOTALL)

def _parse_dict_entries(text: str) -> dict:
    result = {}
    for m in _DICT_ENTRY_RE.finditer(text):
        key = m.group(1)
        val = m.group(2).strip()
        # For arrays (artist, albumArtist), pull the first element.
        arr = _ARRAY_FIRST_RE.search(val)
        if arr:
            val = arr.group(1).strip()
        result[key] = val
    return result

def _mpris_players() -> list[str]:
    out = subprocess.run(["dbus-send", "--session", "--dest=org.freedesktop.DBus", "--type=method_call",
                         "--print-reply=literal", "/", "org.freedesktop.DBus.ListNames"],
                        capture_output=True, text=True, timeout=5)
    names = out.stdout + out.stderr
    players = []
    for line in names.splitlines():
        # --print-reply=literal emits space-separated values, not comma-separated.
        for name in line.strip().split():
            n = name.strip().strip('"')
            if n.startswith("org.mpris.MediaPlayer2."):
                players.append(n)
    # Prefer Spotify over browser MPRIS stubs so the UI shows real music.
    players.sort(key=lambda n: (0 if n.endswith(".spotify") else 1, n))
    return players

def _mpris_state(player: str) -> dict:
    if player == "org.mpris.MediaPlayer2.mock":
        return {
            "player": "mock",
            "playing": True,
            "title": "ATLAS Theme",
            "artist": "nixstring.",
            "album": "Quartermaster",
            "art_url": "",
            "position": 42.0,
            "length": 186.0,
            "volume": 0.85,
        }
    # GetAll returns PlaybackStatus, Position, Volume, Metadata, etc. in one call.
    raw = _dbus_send(player, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties", "GetAll",
                     "string:org.mpris.MediaPlayer2.Player")
    props = _parse_dict_entries(raw)
    status = props.get("PlaybackStatus", "Stopped")
    pos = 0
    length = 0
    volume = 1.0
    try:
        pos = int(props.get("Position", 0)) / 1_000_000
    except Exception:
        pass
    try:
        volume = float(props.get("Volume", 1.0))
    except Exception:
        pass
    try:
        length = int(props.get("mpris:length", 0)) / 1_000_000
    except Exception:
        pass
    return {
        "player": player,
        "playing": status == "Playing",
        "title": props.get("xesam:title") or "—",
        "artist": props.get("xesam:artist") or "",
        "album": props.get("xesam:album") or "",
        "art_url": props.get("mpris:artUrl") or "",
        "position": pos,
        "length": length,
        "volume": volume,
    }

def _mpris_control(player: str, action: str) -> dict:
    if player == "org.mpris.MediaPlayer2.mock":
        return {"ok": True, "mock": True}
    valid = {"Play", "Pause", "PlayPause", "Stop", "Next", "Previous", "Seek"}
    if action not in valid:
        return {"ok": False, "error": "unknown action"}
    _dbus_send(player, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player", action)
    return {"ok": True}


# ── Request handler ────────────────────────────────────────────────────────

class GuiHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[gui:{PORT}] {self.address_string()} - {fmt % args}")

    def do_OPTIONS(self):
        self.send_response(204)
        _send_cors(self)
        self.end_headers()

    def do_GET(self):
        url = urlparse(self.path)
        path = url.path

        if path == "/":
            self._docs()
            return
        if path == "/health":
            theme = active_theme()
            _json_response(self, {
                "ok": True,
                "port": PORT,
                "version": VERSION,
                "theme": theme.get("name", "default"),
                "custom_theme": bool(theme.get("custom")),
                "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            })
            return

        if path == "/gui/chrome":
            html = _chrome_document()
            _text_response(self, html, "text/html")
            return

        if path == "/browser/chrome":
            html = _browser_chrome_document()
            _text_response(self, html, "text/html")
            return

        if path == "/browser/chrome/cursor_lens_overlay":
            html = _cursor_lens_overlay_document()
            _text_response(self, html, "text/html")
            return

        if path == "/browser/chrome/cursor_lens_workbench":
            html = _cursor_lens_workbench_document()
            _text_response(self, html, "text/html")
            return

        if path == "/dev/svg":
            q = parse_qs(url.query)
            mode = (q.get("mode") or ["feed"])[0]
            if mode not in ("classic", "coil", "fluid", "feed"):
                mode = "feed"
            html = _svg_dev_document(mode)
            _text_response(self, html, "text/html")
            return

        if path == "/gui/chrome.css" or path == "/browser/chrome.css":
            # File-first (2026-08-02): .nixstring_shell/chrome.css is the
            # source of truth; CHROME_CSS_BASE is the fallback for a missing
            # file only. The two had diverged — edits to the file never
            # reached the browser.
            _css_file = RENDERER_DIR / "chrome.css"
            if _css_file.exists():
                css = theme_css(active_theme().get("vars")) + "\n" + _css_file.read_text()
            else:
                css = theme_css(active_theme().get("vars")) + "\n" + CHROME_CSS_BASE
            _text_response(self, css, "text/css")
            return

        # chrome.js has been moved into the basement layer; keep the old endpoint as a redirect marker.
        if path == "/gui/chrome.js" or path == "/browser/chrome.js":
            _serve_file(RENDERER_DIR / "basement" / "chrome.js", self, "application/javascript")
            return

        if path in static_aliases:
            alias_path = static_aliases[path]
            if alias_path.endswith(".css"):
                content_type = "text/css"
            elif alias_path.endswith(".html"):
                content_type = "text/html"
            else:
                content_type = "application/javascript"
            _serve_file(RENDERER_DIR / alias_path, self, content_type)
            return

        # App shells under .nixstring_shell/apps/ — served as flat HTML pages
        if path == "/browser/static/tornado.svg":
            _serve_file(RENDERER_DIR / "tornado.svg", self, "image/svg+xml")
            return

        # ._gateway gate (LAW 0): the only browser-shell entry point for bin/home
        # :7900 portal data. Lives at the project root (BROWSER_DIR/._gateway),
        # sibling of RENDERER_DIR (.nixstring_shell), so serve directly.
        if path == "/browser/static/gateway/portal.js":
            _serve_file(BROWSER_DIR / "._gateway" / "portal.js", self, "application/javascript")
            return

        # LOCKED.md toggle config for basement/toggle_system.js (fetched by the
        # renderer; the renderer has no Node fs/path to read it directly).
        if path == "/browser/static/basement/LOCKED.md":
            _serve_file(RENDERER_DIR / "basement" / "LOCKED.md", self, "text/markdown; charset=utf-8")
            return

        if path in static_aliases:
            alias_path = static_aliases[path]
            if alias_path.endswith(".css"):
                content_type = "text/css"
            elif alias_path.endswith(".html"):
                content_type = "text/html"
            else:
                content_type = "application/javascript"
            _serve_file(RENDERER_DIR / alias_path, self, content_type)
            return

        # App shells under .nixstring_shell/apps/ — served as flat HTML pages
        # that can be embedded by registered components or loaded via iframe.
        m = re.match(r"^/(?:gui|browser)/static/apps/([\w\-]+\.html)$", path)
        if m:
            app_path = RENDERER_DIR / "apps" / m.group(1)
            if app_path.exists():
                _serve_file(app_path, self, "text/html")
                return

        # Static files from FRONTEND/web/ — settings hub, socials dashboard, etc.
        WEB_DIR = ATLAS / "FRONTEND" / "web"
        if path.startswith("/"):
            web_path = WEB_DIR / path.lstrip("/")
            if web_path.exists() and web_path.is_file():
                ct = (
                    "text/html" if path.endswith(".html") else
                    "text/css" if path.endswith(".css") else
                    "application/javascript" if path.endswith(".js") else
                    "application/octet-stream"
                )
                _serve_file(web_path, self, ct)
                return

        if path.startswith("/gui/scope/") and path.endswith("/state"):
            # Restore side of the same one-origin rule as the POST proxy.
            import urllib.request as _u
            target = "http://127.0.0.1:7000/api/scope/" + path[len("/gui/scope/"):]
            try:
                with _u.urlopen(target, timeout=15) as r:
                    _json_response(self, json.loads(r.read().decode() or "{}"))
            except Exception as e:
                # No stored state is not an error — a fresh scope has none.
                _json_response(self, {"ok": False, "error": f"{type(e).__name__}: {e}",
                                      "caches": {}}, 200)
            return

        if path == "/gui/theme":
            _json_response(self, active_theme())
            return
        if path == "/gui/theme.css":
            _text_response(self, theme_css(active_theme().get("vars")), "text/css")
            return

        if path == "/gui/component":
            reg = _registry()
            _json_response(self, {
                "components": [
                    {"name": name, "has_css": bool(c.get("css")), "has_js": bool(c.get("js"))}
                    for name, c in reg["components"].items()
                ]
            })
            return

        m = re.match(r"^/gui/component/([\w\-]+)$", path)
        if m:
            name = m.group(1)
            reg = _registry()
            comp = reg["components"].get(name)
            if not comp:
                _json_response(self, {"error": "component not found"}, 404)
                return
            _json_response(self, {"name": name, **comp})
            return

        if path == "/api/mpris/state":
            players = _mpris_players()
            if not players:
                _json_response(self, {"ok": True, "players": [], "state": None})
                return
            state = _mpris_state(players[0])
            _json_response(self, {"ok": True, "players": players, "state": state})
            return

        # ── Secrets vault (2026-08-19) ──
        # /list is metadata only (service/account/kind/label) — NEVER values.
        # /get is POST + loopback-peer only (the decrypt path).
        if path == "/api/secrets/list":
            _json_response(self, {"ok": True, "slots": secrets_vault.list_slots()})
            return

        _json_response(self, {"error": "not found"}, 404)

    def do_POST(self):
        url = urlparse(self.path)
        path = url.path
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8", "replace")
        try:
            body = json.loads(raw) if raw else {}
        except Exception:
            _json_response(self, {"error": "bad json"}, 400)
            return

        if path == "/gui/render":
            self._handle_render(body)
            return

        if path == "/gui/theme":
            result = update_theme(body)
            _json_response(self, result)
            return

        if path == "/gui/component":
            self._handle_register_component(body)
            return

        if path == "/gui/mcp":
            self._handle_mcp_proxy(body)
            return

        # ── Secrets vault (2026-08-19) ──
        if path == "/api/secrets/get":
            # The ONLY decrypt path: loopback peer + explicit slot. Values
            # travel over loopback only and are never logged.
            peer = self.client_address[0]
            if peer not in ("127.0.0.1", "::1", "localhost"):
                _json_response(self, {"ok": False, "error": "loopback only"}, 403)
                return
            service = (body.get("service") or "").strip()
            account = (body.get("account") or "").strip()
            if not service or not account:
                _json_response(self, {"ok": False, "error": "service + account required"}, 400)
                return
            value = secrets_vault.get_secret(service, account)
            if value is None:
                _json_response(self, {"ok": False, "error": "no such slot"}, 404)
                return
            _json_response(self, {"ok": True, "value": value})
            return

        if path == "/api/secrets/set":
            service = (body.get("service") or "").strip()
            account = (body.get("account") or "").strip()
            value = body.get("value")
            if not service or not account or not value:
                _json_response(self, {"ok": False, "error": "service, account, value required"}, 400)
                return
            _json_response(self, secrets_vault.set_secret(
                service, account, value, kind=body.get("kind", "api_key")))
            return

        if path == "/api/secrets/revoke":
            service = (body.get("service") or "").strip()
            account = (body.get("account") or "").strip()
            if not service or not account:
                _json_response(self, {"ok": False, "error": "service + account required"}, 400)
                return
            _json_response(self, secrets_vault.revoke(
                service, account, reason=body.get("reason", "")))
            return

        if path.startswith("/gui/scope/"):
            # Chrome -> :7805 -> :7000. The chrome must talk to ONE origin: it
            # already proxies /gui/mcp this way, LAW 0 puts a gate in front of
            # inbound data, and two origins would hit CORS the moment this stops
            # being localhost.
            self._handle_scope_proxy(path, body)
            return

        if path == "/api/mpris/control":
            player = body.get("player", "")
            action = body.get("action", "")
            if not player or not action:
                _json_response(self, {"ok": False, "error": "player and action required"}, 400)
                return
            result = _mpris_control(player, action)
            _json_response(self, result)
            return

        _json_response(self, {"error": "not found"}, 404)

    def _handle_scope_proxy(self, path: str, body: dict):
        """Forward /gui/scope/<case>/tabs -> :7000 /api/scope/<case>/tabs."""
        import urllib.request as _u
        target = "http://127.0.0.1:7000/api/scope/" + path[len("/gui/scope/"):]
        try:
            payload = json.dumps(body or {}).encode()
            req = _u.Request(target, data=payload,
                             headers={"Content-Type": "application/json"},
                             method="POST")
            with _u.urlopen(req, timeout=15) as r:
                _json_response(self, json.loads(r.read().decode() or "{}"))
        except Exception as e:
            # A failed persist must not break browsing — report and move on.
            _json_response(self, {"ok": False, "error": f"{type(e).__name__}: {e}",
                                  "target": target}, 502)

    def _handle_render(self, body: dict):
        template = body.get("template", "")
        data = body.get("data", {})
        wrap = body.get("wrap", True)

        reg = _registry()
        if template in reg["components"]:
            comp = reg["components"][template]
            html = _render_template(comp["html"], data)
            css = comp.get("css", "")
            js = comp.get("js", "")
        else:
            html = _render_template(template, data)
            css = ""
            js = ""

        theme = active_theme()
        theme_css_str = theme_css(theme.get("vars"))
        if wrap:
            full_html = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <style>{theme_css_str}</style>
  <style>{css}</style>
</head>
<body>
{html}
<script>{js}</script>
</body>
</html>"""
        else:
            full_html = html

        cid = _cid(full_html, theme.get("name", "default"), time.time())
        _json_response(self, {
            "html": full_html,
            "fragment": html,
            "css": css,
            "js": js,
            "theme_css": theme_css_str,
            "cid": cid,
            "theme": theme.get("name", "default"),
        })

    def _handle_register_component(self, body: dict):
        name = body.get("name")
        if not name or not re.match(r"^[\w\-]+$", name):
            _json_response(self, {"error": "bad component name"}, 400)
            return
        reg = _load_json(REGISTRY_PATH, {"components": {}})
        reg["components"][name] = {
            "html": body.get("html", ""),
            "css": body.get("css", ""),
            "js": body.get("js", ""),
        }
        _save_json(REGISTRY_PATH, reg)
        _json_response(self, {"ok": True, "name": name})

    def _handle_mcp_proxy(self, body: dict):
        method = body.get("method", "")
        params = body.get("params", {})
        req_id = body.get("id")

        result = None
        if method == "gui.render_page":
            result = self._mcp_render_page(params)
        elif method == "gui.update_theme":
            result = update_theme(params)
        elif method == "gui.list_components":
            reg = _registry()
            result = {"components": list(reg["components"].keys())}
        elif method == "gui.serve_chrome":
            result = {"url": f"http://127.0.0.1:{PORT}/browser/chrome", "port": PORT}
        else:
            _json_response(self, {"jsonrpc": "2.0", "error": {"code": -32601, "message": "method not found"}, "id": req_id}, 200)
            return

        _json_response(self, {"jsonrpc": "2.0", "result": result, "id": req_id})

    def _mcp_render_page(self, params: dict) -> dict:
        template = params.get("template", "")
        data = params.get("data", {})
        reg = _registry()
        if template in reg["components"]:
            comp = reg["components"][template]
            html = _render_template(comp["html"], data)
            css = comp.get("css", "")
        else:
            html = _render_template(template, data)
            css = ""
        full = theme_css(active_theme().get("vars")) + "\n" + css + "\n" + html
        return {"html": html, "css": css, "cid": _cid(full)}

    def _docs(self):
        docs = f"""<!doctype html>
<html>
<head><meta charset="utf-8"><title>ATLAS GUI API</title>
<style>
  body {{ font-family: system-ui, sans-serif; background: #0b0c15; color: #c8cce0; padding: 24px; line-height: 1.5; }}
  h1 {{ color: #00d2d3; }} h2 {{ color: #74b9ff; }} code {{ background: #1e2038; padding: 2px 6px; border-radius: 4px; }}
  pre {{ background: #11121f; padding: 12px; border-radius: 8px; overflow: auto; }}
  table {{ border-collapse: collapse; margin: 12px 0; }} th, td {{ border: 1px solid #1e2038; padding: 8px 12px; text-align: left; }}
  th {{ background: #1e2038; }}
</style>
</head>
<body>
<h1>ATLAS GUI API</h1>
<p>Backend-rendered GUI surface for any ATLAS frontend, shell, or agent. Port: <code>{PORT}</code></p>

<h2>Health</h2>
<pre>GET /health</pre>

<h2>Browser chrome</h2>
<pre>GET /gui/chrome        → full chrome HTML (load this in Electron)
GET /gui/chrome.css    → generated chrome stylesheet
GET /gui/chrome.js     → chrome controller
GET /gui/static/&lt;file&gt; → renderer assets (svg_unified_runtime.js, inspector.js, webgl_router.js)</pre>

<h2>Theme</h2>
<pre>GET  /gui/theme      → active theme JSON
GET  /gui/theme.css   → generated CSS variables
POST /gui/theme       → {{"accent":"#ff0", "bg":"#000", ...}}</pre>

<h2>Render</h2>
<pre>POST /gui/render
{{"template": "card", "data": {{"title":"Hello","body":"World"}}, "wrap": true}}</pre>

<h2>Components</h2>
<pre>GET  /gui/component              → list
GET  /gui/component/&lt;name&gt;        → get
POST /gui/component              → register {{"name","html","css","js"}}</pre>

<h2>MCP proxy</h2>
<pre>POST /gui/mcp
{{"jsonrpc":"2.0", "method":"gui.render_page", "params":{{"template":"card","data":{{}}}}, "id":1}}</pre>

<p>Version {VERSION}</p>
</body>
</html>"""
        _text_response(self, docs, "text/html")


# ── CLI ────────────────────────────────────────────────────────────────────

def serve_forever(port: int = PORT):
    server = HTTPServer(("127.0.0.1", port), GuiHandler)
    print(f"[gui] serving http://127.0.0.1:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[gui] shutdown")


def main():
    parser = argparse.ArgumentParser(description="ATLAS GUI API server")
    parser.add_argument("command", choices=["serve", "render", "theme", "status"], default="serve", nargs="?")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--template", default="card")
    parser.add_argument("--data", default="{}")
    parser.add_argument("--theme-spec", default="{}")
    args = parser.parse_args()

    if args.command == "serve":
        serve_forever(args.port)
    elif args.command == "render":
        reg = _registry()
        data = json.loads(args.data)
        if args.template in reg["components"]:
            html = _render_template(reg["components"][args.template]["html"], data)
        else:
            html = _render_template(args.template, data)
        print(json.dumps({"html": html}))
    elif args.command == "theme":
        spec = json.loads(args.theme_spec)
        result = update_theme(spec)
        print(json.dumps(result))
    elif args.command == "status":
        import urllib.request
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{args.port}/health", timeout=2) as r:
                print(r.read().decode())
        except Exception as e:
            print(json.dumps({"ok": False, "error": str(e)}))


if __name__ == "__main__":
    main()
