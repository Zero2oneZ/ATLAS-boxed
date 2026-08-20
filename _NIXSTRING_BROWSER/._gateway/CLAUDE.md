---
name: gateway-gate
---

# ._gateway — highest-order local gateway

This is the first `._` folder inside `_NIXSTRING_BROWSER`. All local inbound data — from the droplet relay, from MCP, from the Electron shell, from the network — must pass through this gate before any other code in `_NIXSTRING_BROWSER` handles it.

## Responsibilities

1. Accept all inbound requests.
2. Label each request with source, priority, and route.
3. Forward to the correct downstream `._` gate:
   - droplet traffic → `._droplet/`
   - MCP tool calls → `._mcp/`
   - HTTP/WS renderer calls → `._backend/`
   - client-side device events → `._device/`
4. Reject or quarantine anything that does not declare a source.

## Rule

No file outside this folder receives raw inbound data first.

## Portal resolver (restored 2026-07-26)

`portal.js` is the single place in the browser shell that knows the `bin/home`
:7900 base URL and the realtor portal slug. `basement/tabs.js` (`SHELF_URLS.realtor`)
and `basement/router.js` (`explorer` route) both resolve through
`window.portalGateway` so no other file hardcodes the :7900 origin. This restores the
gateway gate that was lost during the 2026-07-26 browser-core consolidation (the
legacy `ARCHIVE/tmp/browser_legacy_20260726_135939/._gateway/gateway.py` is the
convention origin).