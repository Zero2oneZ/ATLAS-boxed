# basement — outer browser chrome

*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-26*

**This is the BASEMENT of the browser.**

The basement is the outer browser layer: tabs, menu bar, tool shelf, address bar (omnibar), bottom bar, inspector, history, cookies, and visual overlays. It does **NOT** render web content. It only provides the frame around the content.

## What lives here

- `tabs.js` — tab bar and tab management
- `menu_bar.js` — browser menus (File, View, Tools)
- `tool_shelf.js` — shortcut icons / command palette
- `history_store.js` — per-tab browsing history
- `cookie_store.js` — browser chrome cookie jar (not web content cookies)
- `bottombar.js` — status bar state controller
- `router.js` — tab/atlas:// route dispatch
- `chrome.js` — omnibar and chrome event wiring
- `inspector.js` — devtools drawer
- `svg_unified_runtime.js` — SVG math overlay
- `webgl_router.js` — WebGL overlay
- `concierge.js` — chrome helper

## Rule

> If it manages the browser frame, it lives in the basement.
> If it renders HTML/CSS/JS content, it lives in `../inner/`.

## Data flow

```
user input
  → basement chrome (tabs, menu, shelf, omnibar)
    → inner content router
      → rendered DOM in viewport
```

The basement talks to the inner layer through:
- `basement:tab:switch` events
- `nixstringRouter.setRoute()`
- `window.innerContentRouter.render()`

Never import inner files from basement files directly.
