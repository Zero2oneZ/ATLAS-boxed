# WASM modules for ATLAS browser shell

## svg_agent — SVG DOM parser (Rust → WASM)

Parses `atlas:agent` shapes from SVG text, returns JSON agent metadata,
and can mutate agent status/progress before re-serializing the SVG.

### Build
```bash
cd svg_agent
cargo build --target wasm32-unknown-unknown --release
cp target/wasm32-unknown-unknown/release/svg_agent.wasm ../svg_agent.wasm
```

Requires: `wasm32-unknown-unknown` target (`rustup target add wasm32-unknown-unknown`)

### JS API (via preload)
```js
await atlas.svgAgent.load();
const { agents } = await atlas.svgAgent.parse(svgText);
await atlas.svgAgent.mutate('agent-id', 'running', 0.5);
const { svg } = await atlas.svgAgent.getSvg();
```

### Architecture
- Rust uses its own allocator (`dlmalloc`) via `std::alloc`.
- JS calls exported `alloc_bytes` / `dealloc_bytes` to pass strings in/out.
- No external `malloc` import — avoids allocator collisions.

## driver_api.h / example_driver.c
C header + example for generic browser-control WASM drivers.
These use the `WasmHost` class in `src/wasm_host.js` (CDP-bound imports).
