# _NIXSTRING_BROWSER · canonical browser shell

*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-26*

**Read first:** `SKILLS.md` (the LAW), then this file, then `ATLAS/CLAUDE.md`.

## LAW 0 — Gateway-first data flow

> All data enters this folder through a `._` pin folder. No file outside a `._` folder may receive, transform, persist, or forward data before a `._` folder has touched it.

This is the highest-order and lowest-order law. It means:

- `._` folders sort to the top of every directory.
- `._` folders are the first code that sees inbound data.
- Every data path must pass through a `._` gate before any other logic handles it.

## One sentence

**Everything that renders, routes, or automates the browser lives here, and every byte enters through a `._` gate.**

## Pin map — data enters here first

```
_NIXSTRING_BROWSER/
├── ._droplet/          ← remote droplet traffic enters here
├── ._gateway/          ← local highest-order gateway / router
├── ._device/           ← client-side rendering device layer
├── ._mcp/              ← MCP tool calls enter here
├── ._backend/          ← HTTP/WS backend renderer calls enter here
├── ._chrome/           ← chrome.html/css/js gate
├── ._rust/             ← Rust electron orchestrator gate
├── ._nixi/             ← Nixi behavior instruction gate
├── ._embeddings/       ← embedding model/data gate
│
├── .nixstring_shell/         ← the chrome served by the backend
│   ├── basement/              ← outer browser chrome: tabs, menu, shelf, omnibar, inspector, overlays
│   │   ├── ._╱ basement.md   ← DOOR IN
│   │   ├── tabs.js            ← tab browser
│   │   ├── menu_bar.js        ← menu bar
│   │   ├── tool_shelf.js      ← tool shelf
│   │   ├── history_store.js   ← browsing history
│   │   ├── cookie_store.js    ← cookie jar
│   │   ├── bottombar.js       ← status bar
│   │   ├── router.js          ← chrome routing
│   │   ├── chrome.js          ← omnibar / chrome wiring
│   │   ├── inspector.js       ← devtools drawer
│   │   ├── svg_unified_runtime.js ← SVG overlay
│   │   ├── webgl_router.js    ← WebGL overlay
│   │   └── concierge.js       ← chrome helper
│   └── inner/                 ← content rendering layer: HTML/CSS/JS/MCP animator
│       ├── ._╱ inner.md       ← DOOR IN
│       ├── client_render.js   ← cached GUI API
│       ├── render_engine.js   ← main content renderer
│       ├── mcp_animator.js    ← MCP-driven animations
│       ├── css_animator.js    ← CSS variable animator
│       ├── dom_host.js        ← DOM hosting
│       ├── content_router.js  ← inner content routing
│       └── sandbox.js         ← content sandbox
├── backend/                   ← browser_core HTTP server
├── mcp/                       ← browser-core MCP server
├── rust/                      ← Rust electron orchestrator
├── nixi/                      ← cached sandboxed instruction layer
├── embeddings/                → screen_embeddings (symlink)
├── orchestrator/              → bin/orchestrator_loop (symlink)
├── electron/                  ← Electron entry point
├── src/                       → ARENA/shell/src (transition symlink)
├── preload/                   → ARENA/shell/preload (transition symlink)
└── docs/                      ← integration notes
```

## Data flow

```
droplet / network
  → ._droplet/
    → ._gateway/
      → ._mcp/
        → mcp/server.py
      → ._backend/
        → backend/server.py
          → ._chrome/
            → .nixstring_shell/chrome.html
              → .nixstring_shell/basement/        ← outer chrome (does NOT render content)
                → .nixstring_shell/inner/          ← content renderer (renders into viewport)
                  → user eye
```

No data may skip a `._` gate. The basement and inner layers are strictly separated:

- **Basement** manages the browser frame: tabs, menu bar, tool shelf, omnibar, bottom bar, inspector, history, cookies, overlays.
- **Inner** renders the actual content: HTML/CSS/JS, MCP-driven animations, DOM hosting, sandbox.

## How to run

The canonical Electron environment is in `ARENA/shell/` (it has the full `main.js` and `node_modules`).
On NixOS the bundled Electron binary SIGILLs, so the Nix-packaged Electron is used.

**Use the launcher. It is the only supported path:**
```bash
./launch shell             # start (bridge off — see below)
./launch shell --restart   # stop cleanly, then start
./launch shell --bridge    # also run yabs_bridge_daemon (click capture)
./launch status            # all six app-stack layers, in dependency order
```

`./launch shell` resolves Electron from the store, refuses to start if `:7000`
is down, waits for `:9222`, and reports the binary, entry point and target it
used. It is idempotent — a second call reports the running pid instead of
spawning a duplicate.

**Do NOT run `npm run start:nix`.** It expands to `nix shell --impure
nixpkgs#electron`, and `nix` on PATH resolves to ATLAS's own `bin/nix` (the
recursive node primitive), so it dies with `invalid choice: 'shell'`. Even with
the absolute path it then fetches the flake registry and hangs ~15s per retry
without network. It also points at `ARENA/shell`, whose `src/main.js` is a
different, older main process without the CDP switch or the bridge.

**The bridge is off by default.** `yabs_bridge_daemon` scrapes the DOM and posts
it to `/api/atlas/ingest` as chat turns — ~13.8k duplicate rows a day. It also
inherits Electron's CDP socket, so it must be killed with Electron or `:9222`
stays bound and the next shell comes up undriveable. `_shell_kill` handles that.

## Routing

- Electron `main.js` loads `http://127.0.0.1:7805/browser/chrome`.
- Backend injects active theme into `chrome.html`.
- `router.js` resolves hash routes and `atlas://` verbs.
- `client_render.js` fetches components from `/gui/component` and caches by CID.

## MCP tools

- `gui_render_page(template, data)`
- `gui_update_theme(accent, bg, fg, font, custom_css, name)`
- `gui_inject_script(script, target)`
- `gui_list_components()`
- `gui_serve_chrome()`
- `gui_capture_dom(tab_id, mode)`
- `doc_render_docx(markdown, title, filename)` — markdown → .docx into `MEDIA/export/mcp/` (converter: `BACKEND/logic/doc_pipeline/md_docx.py`)


## Visual markers inside each `._` gate

Inside every `._` gate you will find three visual files:

- `._╱ <name>.md` — **DOOR IN**  → data enters the subsystem here
- `._│ <name>.md` — **PIPE OUT** → data leaves the subsystem downstream
- `._ <name> spine.md` — **SPINE** → the vertical top-down data path

When you `ls` inside a gate, these markers appear before the implementation files,
so you can see at a glance where data starts and where it exits.

## Rules

1. **Read `SKILLS.md` first every session.**
2. **Never edit files in `ARENA/shell/renderer/` directly.** That path is a symlink to `.nixstring_shell/`.
3. **All rendering decisions flow through `._backend/` → `._mcp/` → browser.** No static-file edits for the chrome.
4. **New browser features go in a `._` gate first.** Then surface them through the non-`._` implementation folders.
5. **Theme state lives in `passes/theme_active_v0.json`.** Both backend and MCP read/write it.

## Next actions

- Wire Theme Studio to `POST /gui/theme` instead of localStorage.
- Route CDP calls through `._mcp/` → `gui_capture_dom`, `gui_cdp_send`.
- Register the MCP server in `BACKEND/registry/proxy_matrix_registry.json`.
- ~~Remove remaining `EXPERIMENTAL_WEBBROSWSER/` root after verification.~~ DONE 2026-07-26.
- ~~Archive contaminated `._*` backup pin folders.~~ DONE 2026-07-26.
