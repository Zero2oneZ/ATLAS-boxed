"""browser_core_mcp tools — reusable rendering primitives.

Used by both the MCP server and the HTTP backend's /gui/mcp proxy so the same
tool logic runs regardless of caller.
"""
from __future__ import annotations

import hashlib
import json
import string
import time
from pathlib import Path

ATLAS = Path("/data/Projects/ATLAS")
BROWSER_DIR = ATLAS / "_NIXSTRING_BROWSER"
BACKEND_DIR = BROWSER_DIR / "backend"
CACHE_DIR = BACKEND_DIR / "cache"
REGISTRY_PATH = BACKEND_DIR / "registry.json"

if str(BACKEND_DIR) not in __import__("sys").path:
    __import__("sys").path.insert(0, str(BACKEND_DIR))
from theme_engine import active_theme, theme_css, update_theme, DEFAULT_THEME


def _cid(*parts) -> str:
    return hashlib.blake2b("|".join(str(p) for p in parts).encode(), digest_size=6).hexdigest()


def _load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def _registry() -> dict:
    builtin = {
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
    reg = _load_json(REGISTRY_PATH, {})
    merged = dict(builtin)
    merged.update(reg.get("components", {}))
    return {"components": merged}


def _render_template(template: str, data: dict) -> str:
    return string.Template(template).safe_substitute(data)


def render_page(template: str, data: dict | None = None, theme: str = "auto") -> dict:
    """Render an HTML fragment from a named component or raw HTML string."""
    data = data or {}
    reg = _registry()
    if template in reg["components"]:
        comp = reg["components"][template]
        html = _render_template(comp["html"], data)
        css = comp.get("css", "")
    else:
        html = _render_template(template, data)
        css = ""
    full = theme_css(active_theme().get("vars")) + "\n" + css + "\n" + html
    return {"html": html, "css": css, "cid": _cid(full), "theme": active_theme().get("name", "default")}


def update_theme_tool(spec: dict) -> dict:
    """Merge a theme spec into the active theme and persist it."""
    result = update_theme(spec)
    css = theme_css(result.get("vars"))
    return {"ok": True, "name": result["name"], "css_cid": _cid(css), "vars": result["vars"]}


def inject_script(script: str, target: str = "chrome") -> dict:
    """Queue a JS snippet for injection into the connected browser shell."""
    cache_dir = CACHE_DIR
    cache_dir.mkdir(parents=True, exist_ok=True)
    queue = cache_dir / "inject_queue.jsonl"
    seq = int(time.time() * 1000)
    entry = {
        "seq": seq,
        "target": target,
        "script": script,
        "await_promise": False,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with open(queue, "a") as f:
        f.write(json.dumps(entry) + "\n")
    return {"ok": True, "queued": True, "seq": seq}


def list_components() -> dict:
    reg = _registry()
    return {"components": [
        {"name": name, "has_css": bool(c.get("css")), "has_js": bool(c.get("js"))}
        for name, c in reg["components"].items()
    ]}


def serve_chrome() -> dict:
    port = int(__import__("os").environ.get("ATLAS_GUI_PORT", "7805"))
    return {"url": f"http://127.0.0.1:{port}/browser/chrome", "port": port}


def capture_dom(tab_id: str = "", mode: str = "outer") -> dict:
    """Placeholder: delegates to the shell verb bridge (CDP). Not implemented in P1."""
    return {"ok": False, "error": "capture_dom requires a live CDP connection; delegate to the shell verb bridge", "tab_id": tab_id, "mode": mode}


def render_docx(markdown: str, title: str = "", filename: str = "") -> dict:
    """Markdown → .docx via BACKEND/logic/doc_pipeline/md_docx.py.

    Runs under the ATLAS venv (python-docx lives there) as a subprocess —
    no import dependency for the MCP host. Output lands in
    MEDIA/export/mcp/ and rides the same export surface as the research
    studio's exports.
    """
    import os
    import re
    import subprocess
    import tempfile

    if not (markdown or "").strip():
        return {"ok": False, "error": "markdown is empty"}
    slug = re.sub(r"[^a-z0-9_-]+", "-", (filename or title or "doc").lower()).strip("-")[:48] or "doc"
    out_dir = ATLAS / "MEDIA" / "export" / "mcp"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{slug}_{int(time.time())}.docx"

    venv_py = ATLAS / ".venv" / "bin" / "python3"
    converter = ATLAS / "BACKEND" / "logic" / "doc_pipeline" / "md_docx.py"
    cmd = [str(venv_py if venv_py.exists() else Path(os.sys.executable)),
           str(converter), "--out", str(out_path)]
    if title:
        cmd += ["--title", title]
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as tf:
            tf.write(markdown)
            tmp = tf.name
        r = subprocess.run(cmd + ["--in", tmp], capture_output=True, text=True, timeout=60)
        os.unlink(tmp)
        if r.returncode != 0:
            return {"ok": False, "error": (r.stderr or r.stdout).strip()[:300]}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    return {"ok": True, "path": str(out_path), "name": out_path.name,
            "bytes": out_path.stat().st_size,
            "cid": _cid(markdown, title, out_path.name)}
