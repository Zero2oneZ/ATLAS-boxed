# inner — content rendering layer

*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-26*

**This is the INNER browser layer.**

The inner layer renders HTML/CSS/JS content inside the viewport. It is driven by the MCP backend and the cached GUI API. It does **NOT** manage tabs, menus, tool shelves, or the browser chrome — those are `../basement/`.

## What lives here

- `client_render.js` — Gradio-style cached GUI API
- `render_engine.js` — main content renderer into the viewport
- `mcp_animator.js` — MCP-driven content animations
- `css_animator.js` — CSS variable animator for rendered content
- `dom_host.js` — isolated DOM hosting / sandbox mount
- `content_router.js` — routes content inside the viewport
- `sandbox.js` — sanitizes rendered HTML before DOM insertion

## Rule

> If it draws pixels inside the viewport, it lives in the inner layer.
> If it controls the browser frame, it lives in `../basement/`.

## Data flow

```
MCP / backend / nixstring API
  → inner content router
    → render_engine + sandbox
      → DOM in viewport
```

The inner layer receives commands from:
- `window.nixstring.render/mount` (client_render.js)
- `basement:tab:switch` events (switches content when tab changes)
- future MCP tool calls (`gui_render_page`, `gui_update_theme`, etc.)

Never import basement files from inner files directly.
