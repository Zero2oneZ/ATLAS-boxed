# _NIXSTRING_BROWSER

The canonical nixstring browser project for ATLAS.

## What

A Rust-Electron orchestrator that loads its chrome from a backend renderer so agents can change HTML, CSS, themes, and injected scripts at runtime through an MCP server.

## Stack

- **Electron** — shell window + preload bridge
- **Python HTTP backend** — serves chrome, themes, components, and injection queue
- **MCP** — exposes browser tools to Claude / agents
- **Rust** — webdriver cycle, SVG animator, transformer runtime
- **Nixi** — cached sandboxed instruction layer
- **Embeddings** — local screen/embed caches

## Quick start

On NixOS the canonical Electron environment is in `ARENA/shell/`:

```bash
cd /data/Projects/ATLAS/ARENA/shell
npm run gui          # backend renderer on :7805
# in another terminal:
npm run start:nix    # Electron shell
```

Or use the launcher:
```bash
cd /data/Projects/ATLAS
./launch shell
```

The `_NIXSTRING_BROWSER/electron/` directory is the future canonical entry point but currently depends on `ARENA/shell/node_modules` until dependencies are installed there.

## API

- `GET /browser/chrome` — full chrome document with injected theme
- `GET /browser/static/*.js` — shell JS assets
- `GET /gui/theme` — active theme JSON
- `POST /gui/theme` — update theme
- `POST /gui/render` — render a component/template
- `POST /gui/inject` — queue a JS injection
- `GET /gui/component` — list registered components

## License

IP Confidential — Tom Lee (Zero2oneZ).
