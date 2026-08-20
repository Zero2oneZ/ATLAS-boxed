# SKILLS.md · _NIXSTRING_BROWSER

*Owner: Tom Lee (Zero2oneZ) · IP Confidential · 2026-07-26*

## LAW 0 — Gateway-first data flow

**This is the highest-order and lowest-order law of this folder:**

> All data enters the system through a `._` pin folder. No file outside a `._` folder may receive, transform, persist, or forward data before a `._` folder has touched it.

`._` folders sort to the top of every directory listing. They are the first files a human or an agent sees. They are also the first code that executes. This is intentional and load-bearing.

## What `._` means

- `._` = **entry gate** — data arrives here first
- `._` = **sovereign boundary** — nothing crosses without being labeled, routed, or validated
- `._` = **canonical pin** — these directories always appear at the top of `ls`

## Pin map for _NIXSTRING_BROWSER

```
_NIXSTRING_BROWSER/
├── ._droplet/         ← traffic from the remote droplet enters here first
├── ._gateway/         ← the highest-order local gateway; all inbound requests route through here
├── ._device/          ← client-side rendering device layer (Electron, browser, local cache)
├── ._mcp/             ← MCP tool entry gate; every tool call is received here first
├── ._backend/         ← backend renderer entry gate; HTTP/WS requests land here first
├── ._chrome/          ← chrome.html / chrome.css / chrome.js entry gate
├── ._rust/            ← Rust electron orchestrator entry gate
├── ._nixi/            ← Nixi behavior instruction entry gate
└── ._embeddings/      ← embedding model/data entry gate
```

Inside every `._` folder there is a `CLAUDE.md` that defines the contract for that gate. Read it first when entering that subsystem.

## Data must flow like this

```
droplet/network
  → ._droplet/
    → ._gateway/
      → ._mcp/  or  ._backend/
        → ._device/
          → ._chrome/
            → .nixstring_shell/basement/    ← outer chrome (tabs, menu, shelf, inspector)
              → .nixstring_shell/inner/       ← content renderer (HTML/CSS/JS/MCP animator)
                → user eye
```

No data may short-circuit around a `._` folder. If you are adding a new data path, add a `._` gate first.

Inside the chrome, the basement layer is strictly separated from the inner layer:

```
basement layer (frame)
  ._╱ basement.md
  tabs.js, menu_bar.js, tool_shelf.js, history_store.js, cookie_store.js, ...
  ._│ basement.md
    ↓
inner layer (content)
  ._╱ inner.md
  client_render.js, render_engine.js, mcp_animator.js, css_animator.js, ...
  ._│ inner.md
    ↓
  viewport DOM
```

## Consequences of the LAW

1. If a new file receives data, it must be inside a `._` folder or called by a file inside a `._` folder.
2. If a file inside a `._` folder calls another file, that callee must also obey the LAW for its own downstream data.
3. Logs, queues, caches, and registries must be writable only from inside `._` folders.
4. The LAW applies recursively: any subfolder that receives data must also contain a `._` gate.


## Visual markers inside each `._` gate

Inside every `._` gate you will find three visual files:

- `._╱ <name>.md` — **DOOR IN**  → data enters the subsystem here
- `._│ <name>.md` — **PIPE OUT** → data leaves the subsystem downstream
- `._ <name> spine.md` — **SPINE** → the vertical top-down data path

When you `ls` inside a gate, these markers appear before the implementation files,
so you can see at a glance where data starts and where it exits.

## Browser layer separation

Inside the `._chrome` gate the browser is split into two strict layers:

- **`.nixstring_shell/basement/`** — outer browser chrome. Tabs, menu bar, tool shelf, omnibar, bottom bar, inspector, history, cookies, overlays. It does **not** render web content.
- **`.nixstring_shell/inner/`** — content rendering layer. HTML/CSS/JS, MCP-driven animations, DOM hosting, sandbox. It renders into the viewport and is driven by the backend/MCP.

No basement file may directly manipulate rendered content. No inner file may manage tabs, menus, or the browser frame. They communicate through events and the `window.innerContentRouter` / `window.nixstringRouter` contracts.

## Agent instructions

- Read the `._` CLAUDE.md in this folder before any other file.
- When confused, run `ls -la` and start at the first `._` folder.
- When building, ask: *where does the data enter?* Put that entry point in a `._` folder.
- When adding browser chrome, put it in `basement/`. When adding content rendering, put it in `inner/`.
- When refactoring, never remove a `._` folder unless its gate responsibility has been explicitly moved to another `._` folder.
