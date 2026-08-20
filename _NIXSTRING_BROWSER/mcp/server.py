#!/data/Projects/ATLAS/.venv/bin/python3
"""browser_core_mcp — MCP server for the ATLAS GUI/browser core.

Exposes rendering, theme, and shell-control tools so any MCP client (Claude,
Claude Desktop, another agent) can compose ATLAS GUI surfaces programmatically.

Transport: stdio (default for Claude Desktop).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ATLAS = Path("/data/Projects/ATLAS")

sys.path.insert(0, str(HERE))
import tools


def build_server():
    from mcp.server.fastmcp import FastMCP
    mcp = FastMCP("browser-core")

    @mcp.tool()
    def gui_render_page(template: str, data: dict | None = None, theme: str = "auto") -> dict:
        """Render an HTML fragment (or full page) from a component name or raw HTML.

        Args:
            template: component name ('card', 'button', 'codeblock') or raw HTML string.
            data: key/value dict for ${key} placeholders.
            theme: reserved for future per-render theme override.
        """
        return tools.render_page(template, data, theme)

    @mcp.tool()
    def gui_update_theme(accent: str = "", bg: str = "", fg: str = "", font: str = "",
                         custom_css: str = "", name: str = "") -> dict:
        """Update the active ATLAS theme. Persisted to passes/theme_active_v0.json."""
        spec: dict = {}
        if accent: spec["accent"] = accent
        if bg: spec["bg"] = bg
        if fg: spec["fg"] = fg
        if font: spec["font"] = font
        if custom_css: spec["customCss"] = custom_css
        if name: spec["name"] = name
        return tools.update_theme_tool(spec)

    @mcp.tool()
    def gui_inject_script(script: str, target: str = "chrome") -> dict:
        """Queue a JS snippet to run in the connected browser shell."""
        return tools.inject_script(script, target)

    @mcp.tool()
    def gui_list_components() -> dict:
        """List registered GUI components/templates."""
        return tools.list_components()

    @mcp.tool()
    def gui_serve_chrome() -> dict:
        """Return the URL the Electron shell should load for its chrome."""
        return tools.serve_chrome()

    @mcp.tool()
    def gui_capture_dom(tab_id: str = "", mode: str = "outer") -> dict:
        """Placeholder: capture DOM of a browser tab via CDP (requires live shell)."""
        return tools.capture_dom(tab_id, mode)

    @mcp.tool()
    def doc_render_docx(markdown: str, title: str = "", filename: str = "") -> dict:
        """Convert markdown to a .docx document.

        Args:
            markdown: the document body (headings, bullets, tables, code fences).
            title: optional document title (Heading 0).
            filename: optional slug for the output file.

        Returns {ok, path, name, bytes, cid} — the file lands in MEDIA/export/mcp/.
        """
        return tools.render_docx(markdown, title, filename)

    return mcp


def selftest():
    print("render_page(card):", json.dumps(tools.render_page("card", {"title": "Hi", "body": "MCP"}), indent=2))
    print("list_components:", json.dumps(tools.list_components(), indent=2))
    print("serve_chrome:", json.dumps(tools.serve_chrome(), indent=2))


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        build_server().run()
