# _NIXSTRING_BROWSER · Function Map + Bug Audit Report
*Owner: Tom Lee (Zero2oneZ) · IP Confidential · generated 2026-07-26*

> Debug database: `BACKEND/db/debug/nixstring_browser_debug.db` (sqlite).
> Method: 9 parallel walkers mapped every function; 7 adversarial verifiers
> confirmed/refuted/hunted; coverage gap-checked against the live file tree.

## Headline numbers
- **Source files walked:** 62 (0 missing — coverage complete)
- **Functions mapped:** 1032
- **Bugs flagged:** 40 high · 137 med · 251 low
- **Adversarial verdicts:** 24 confirmed · 2 refuted (false positives) · 2 partial
- **New bugs found by verifiers:** 70

## TOP HIGH-severity bugs (confirmed active)
| file:line | function | bug |
|---|---|---|
| .nixstring_shell/basement/inspector.js:34 | IIFE top-level wiring | no null checks on $(&#x27;#insp-filter&#x27;) etc; data-cid/data-url unescaped (attribute injection) |
| .nixstring_shell/basement/toggle_system.js:14 | init | Calls this.loadConfig() without await — loadConfig is async and reads fs/path, so applyToggles runs before config is loaded; lockedElements is empty and the sys |
| .nixstring_shell/basement/toggle_system.js:25 | loadConfig | Dynamic import(&#x27;fs&#x27;) and import(&#x27;path&#x27;) and process.cwd() do not exist in the browser renderer — this method throws immediately in chrome. The catch at line 46  |
| .nixstring_shell/basement/toggle_system.js:100 | toggleSelector | Inverted logic: when locked is null it derives `locked = !current?.locked`. If currently locked(true) → locked=false → `if(!locked)` enters the LOCK branch → re |
| .nixstring_shell/basement/toggle_system.js:179 | module export | File mixes ES module and classic-script patterns: `export default DOMToggleSystem;` (line 179) requires &lt;script type=&quot;module&quot;&gt;. If loaded as a classic &lt;script&gt;, |
| .nixstring_shell/basement/toggle_system.js:185 | window.DOMToggle.init | init() throws if config is null (line 16) — DOMToggle.init() never sets config first, so every call throws &#x27;toggle_system: config not loaded&#x27;. |
| .nixstring_shell/chrome.html:215 | setInterval(tick, 16) | No backoff/retry when :7810 is offline; hammering a dead port at 60Hz. No clearing on page unload — interval leaks if document is torn down. |
| .nixstring_shell/inner/client_render.js:69 | mount | XSS risk: wrap.innerHTML = r.html with no sanitize() call — backend output is trusted blindly. sandbox.js exists but is never invoked here. |
| .nixstring_shell/inner/client_render.js:92 | applyTheme | CSS injection via unsanitized vars keys and values. `for (const [k, v] of Object.entries(vars)) { root.push(`  --${k}: ${v};`); }` interpolates both k and v int |
| .nixstring_shell/inner/client_render.js:96 | applyTheme | CSS injection via raw customCss concatenation. `if (customCss) root.push(customCss);` appends an unescaped server-supplied string directly into the stylesheet t |
| .nixstring_shell/inner/content_router.js:13 | handlers.raw | XSS risk: passes html straight to renderHtml which uses innerHTML with no sanitize() call |
| .nixstring_shell/inner/dom_host.js:20 | sandboxHtml | Misleading name — does NOT sandbox. Uses host.innerHTML = html directly with no sanitize() call. High XSS risk; sandbox.js exists but is not invoked here. |
| .nixstring_shell/inner/render_engine.js:28 | renderHtml | High XSS risk — html is injected via innerHTML with no sanitize() call. Bypasses the sandbox.js gate entirely. sandbox.js is loaded but never called. |
| .nixstring_shell/inner/render_engine.js:54 | applyTheme | CSS injection via unsanitized vars. `for (const [k, v] of Object.entries(vars)) lines.push(`  --${k}: ${v};`);` then `style.textContent = lines.join(&#x27;\n&#x27;);`. Ne |
| .nixstring_shell/inner/sandbox.js:11 | sanitize | Incomplete XSS blocklist — only strips onerror/onload/onclick/onmouseover/eval; misses oninput, onfocus, ontoggle, onanimationstart, onpointerover, onauxclick,  |
| backend/server.py:888 | route POST /gui/inject | Queues arbitrary JS for the chrome to execute — combined with CORS * and no auth this is a remote code injection sink into the Electron renderer. |
| backend/server.py:1066 | serve_forever | Uses single-threaded http.server.HTTPServer, not ThreadingHTTPServer. The backend serves chrome HTML, inject polls (GET /gui/inject?since=N), theme CSS, and com |
| mcp/registry.json:4 | registry.command | Every registered tool&#x27;s command points to WORKFLOWS/mcp_tools/browser_core_mcp/server.py instead of canonical _NIXSTRING_BROWSER/mcp/server.py; all 6 tools laun |
| mcp/registry.json:6 | gui_render_page | Registry command path points to WORKFLOWS/mcp_tools/browser_core_mcp/server.py, not to _NIXSTRING_BROWSER/mcp/server.py; the canonical file lives elsewhere, so  |
| mcp/registry.json:7 | gui_update_theme | Same stale command path as gui_render_page entry. |
| mcp/registry.json:8 | gui_inject_script | Same stale command path as gui_render_page entry. |
| mcp/registry.json:9 | gui_list_components | Same stale command path as gui_render_page entry. |
| mcp/registry.json:10 | gui_serve_chrome | Same stale command path as gui_render_page entry. |
| mcp/registry.json:11 | gui_capture_dom | Same stale command path as gui_render_page entry. Tool is a stub but advertised as available. |
| rust/nixstring_transformer/src/bool_rotator.rs:77 | tests::rotator_cycles | Test is deterministically broken — panics on every run. first = (0xACE1 &amp; 1 == 1) = true. After rotate: reg = 0xACE1 &gt;&gt; 1 = 0x5670, then reg ^= 0b1011 = 0x567B, |
| rust/nixstring_transformer/src/lib.rs:86 | impl Transformer::run_cycle | Hardcoded output path points at EXPERIMENTAL_WEBBROSWSER/shell/renderer/tornado.svg — the EXPERIMENTAL_WEBBROSWSER root is deprecated per ATLAS/CLAUDE.md. No ta |
| rust/nixstring_transformer/src/lib.rs:89 | Transformer::run_cycle | Writes SVG to hardcoded deprecated path /data/Projects/ATLAS/EXPERIMENTAL_WEBBROSWSER/shell/renderer/tornado.svg (EXPERIMENTAL_WEBBROSWSER marked for removal);  |
| rust/nixstring_transformer/src/trainer.rs:25 | Trainer | buffer is private and never mutated after construction; ingest takes &amp;self so it cannot push. Entire training pipeline is non-functional. |
| rust/nixstring_transformer/src/trainer.rs:35 | impl Trainer::ingest | Takes &amp;self (not &amp;mut self) so cannot push to buffer. The &#x27;keeps last 10K&#x27; contract is unimplemented. No disk/DB write despite the comment. Silent no-op for the |
| rust/nixstring_transformer/src/trainer.rs:35 | Trainer::ingest | Takes &amp;self (not &amp;mut self) so cannot mutate buffer; &#x27;keeps last 10K in memory&#x27; contract unimplemented; entire training pipeline is a silent no-op |
| rust/nixstring_transformer/src/trainer.rs:48 | impl Trainer::flush_dataset | Always returns an empty Dataset because buffer is never populated. phase_distribution computed on empty buffer returns (0,0). |
| rust/nixstring_transformer/src/trainer.rs:48 | Trainer::flush_dataset | Always returns empty Dataset because buffer never populated |
| shell/src/main.js:246 | handlePageEvent | app.relaunch + app.exit(0) inside &#x27;app.relaunch&#x27; branch can be triggered by any page via __atlas.fire(&#x27;app.relaunch&#x27;) — no origin check; full shell restart DoS |
| shell/src/main.js:1304 | ipc.scene:renderSvg | svgText is embedded raw into an HTML data URL with no escaping — script tags or &lt;/script&gt; in SVG could inject; XSS in the active tab context |
| shell/src/main.js:1304 | ipcMain.handle(&#x27;scene:renderSvg&#x27;) | svgText embedded raw into HTML data URL with no escaping; &lt;script&gt;/&lt;\/script&gt; in SVG → XSS in active tab |
| shell/src/main.js:1581 | installMenu.Dev.Load WASM click | calls ipcMain.invoke(&#x27;wasm:load&#x27;, ...) from main process — ipcMain.invoke is for renderer→main; calling from main will throw because no handler is registered fo |
| shell/src/main.js:1785 | startVerbBridge HTTP server (127.0.0.1:7799) | Verb bridge auth is conditional on CLAW_TOKEN being set. Line 1656: `const TOKEN = process.env.CLAW_TOKEN || &#x27;&#x27;;` Line 1787: `if (TOKEN &amp;&amp; req.headers[&#x27;x-claw-t |
| shell/src/main.js:1809 | startVerbBridge /chrome-eval handler | The /chrome-eval endpoint (line 1809-1821) reads `expr` from the query string and executes it via `w.win.webContents.executeJavaScript(...)` in the focused wind |
| shell/src/wasm_host.js:30 | loadFromFile | Calls this._buildEnv() which references undefined identifier `env` in its return statement — ReferenceError thrown before instantiation completes. |
| shell/src/wasm_host.js:48 | _buildEnv | Final return `{ ...env, ...hostApi, memory: mem }` references `env` which is NOT defined anywhere in _buildEnv&#x27;s scope — throws ReferenceError. This is a load-b |

## Security findings (the exploit chains)

### Unauthenticated RCE via verb bridge
**Where:** `shell/src/main.js:1785-1809`
The verb-bridge HTTP server on 127.0.0.1:7799 is default-off auth (CLAW_TOKEN unset → guard short-circuits). Any local process can POST {verb:'eval.js'} to /verb → arbitrary JS in any tab, or /chrome-eval → JS in the CHROME renderer which has the preload IPC bridge (file write, engine control, wasm:load, recipe run). Two unauthenticated RCE paths to full shell compromise.

### XSS chain — sanitize gate bypassed
**Where:** `.nixstring_shell/inner/`
render_engine.renderHtml, dom_host.sandboxHtml (misnamed), client_render.mount, content_router.handlers.raw all inject HTML via innerHTML with NO sanitize() call. sandbox.js sanitize() exists but is incomplete AND bypassed by every consumer. Any attacker-influenced backend/MCP output → XSS in the browser surface.

### CSS injection into chrome
**Where:** `inner/client_render.js:96 + render_engine.js:54`
applyTheme appends raw customCss and interpolates --${k}: ${v} with no escaping → breaks out of :root{} block. Theme is auto-fetched from /gui/theme on DOMContentLoaded. Enables @import/url() data exfiltration and hiding chrome security indicators.

### Remote code-injection sink
**Where:** `backend/server.py:888`
POST /gui/inject queues arbitrary JS for the chrome to execute; CORS * + no auth → any origin can inject. _handle_inject also has ms-collision seq + unbounded queue (duplicated independently in mcp/tools.py:89).

### Stored XSS via component registration
**Where:** `backend/server.py:961`
POST /gui/component validates name but stores arbitrary html/css/js unvalidated; rendered via /gui/render and /gui/component/<name>. CORS * + no auth.

### SVG XSS in active tab
**Where:** `shell/src/main.js:1304`
scene:renderSvg interpolates ${svgText} raw into an HTML data URL loaded into the active tab — <script> in SVG executes.

### DoS: any page can restart the shell
**Where:** `shell/src/main.js:321`
handlePageEvent 'app.relaunch' branch calls app.relaunch()+app.exit(0) with no origin check; __atlasEmit is injected into every tab so any untrusted page can force a full restart.

### MCP registry points at non-existent path
**Where:** `mcp/registry.json:4`
Every registered tool's command points to WORKFLOWS/mcp_tools/browser_core_mcp/server.py which does NOT EXIST — every MCP tool launch fails outright.

### WASM host bridge broken
**Where:** `shell/src/wasm_host.js:48`
_buildEnv returns {...env,...hostApi,memory} but `env` is undeclared in scope → ReferenceError on every loadFromFile. Entire WASM host bridge is dead.

### DOM-toggle feature entirely dead
**Where:** `basement/toggle_system.js`
Uses `export default` (ESM) but loads as classic <script> → SyntaxError at parse. Even as a module, init() always throws and loadConfig uses Node fs/path in the renderer. Non-functional in every configuration.

### LAW 0 unenforceable
**Where:** `._gateway/`
CLAUDE.md/SKILLS.md declare 9 ._ gates but only ._gateway/ exists on disk. backend/server.py and mcp/server.py receive data directly, not through a ._ gate. gateway.py:route is a logging-only stub with zero callers.

## Dead / non-functional code

- `._gateway/gateway.py:31` route — Computes a downstream path but never actually dispatches the payload to it; pure logging stub masquerading as a router. payload arg is accep
- `._gateway/gateway.py:33` route — The source check short-circuits the kind check. `if source == &#x27;droplet&#x27;: downstream = ROOT / &#x27;._droplet&#x27;` runs BEFORE any `kind` check, so r
- `._gateway/portal.js:21` resolve — Default parameter `slug = this.defaultSlug` relies on `this` being the portalGateway object. The method is called as `g.resolve(g.defaultSlu
- `.nixstring_shell/basement/bottombar.js:19` update — state.orchestratorTick is read at line 37 but never initialized in the state object (lines 8-17); relies on || 0 fallback. Dual-source-of-tr
- `.nixstring_shell/basement/chrome.js:107` atlas.on surface:update — _surfaceReady is set to true but never read anywhere — dead state.
- `.nixstring_shell/basement/chrome.js:201` fireBtn click — Calls window.__webglRouter.setEnabled(bb.webglOn &amp;&amp; bb.fireworksOn) but webgl_router.js is a disabled stub with _disabled:true so the guard 
- `.nixstring_shell/basement/chrome.js:213` webglBtn click — Toggles bb.webglOn but does not notify atlas or webglRouter — diverges from fireBtn&#x27;s path; webglRouter stub also has no setEnabled effect.
- `.nixstring_shell/basement/concierge.js:319` connectedCallback — Fire-and-forget async; if the element is removed before status resolves, _statusLine is written on a detached shadow root (no-op but wastefu
- `.nixstring_shell/basement/concierge.js:413` _submit — Lines 433-440: after `if (r.error) { ...; return; }` the next `if (!r.ok &amp;&amp; r.error)` can only run when r.error is falsy, so `r.error || &#x27;st
- `.nixstring_shell/basement/cookie_store.js:18` set — Stores updated: Date.now() but never enforces expiration — cookies persist forever in the Map.
- `.nixstring_shell/basement/inspector.js:159` atlas.capture.onEvent — Silently no-ops if atlas.capture.onEvent is undefined (optional chaining) — captures stream never starts.
- `.nixstring_shell/basement/inspector.js:181` atlas.inspector.onEvent — Silently no-ops if atlas.inspector.onEvent is undefined.
- `.nixstring_shell/basement/inspector.js:200` insp-body click — No null check on $(&#x27;#insp-body&#x27;). Row tint at line 204 is set but never reset — visual stuck state.
- `.nixstring_shell/basement/inspector.js:216` smartSearchInput keydown — Input is appended to the smart view DOM at load time but never removed on inspector close — persists across sessions.
- `.nixstring_shell/basement/inspector.js:187` setInterval focus/links poll — setInterval callback (line 187) calls `atlas.capture.query({ held: true, limit: 100 }).then(...).catch(() =&gt; {})` (line 189) and `atlas.link
- `.nixstring_shell/basement/menu_bar.js:26` render — Returns early if #chrome is missing — silent no-op on standalone load.
- `.nixstring_shell/basement/router.js:40` routes.explorer — Shadows the outer `mount` variable (line 15) with a local `const mount` (line 47). If the outer mount was the document.body fallback, this i
- `.nixstring_shell/basement/router.js:94` setRoute — Line 98 `if (push &amp;&amp; history)` — `history` is the global History object, always truthy; the guard is misleading. Also writes window.__ATLAS_
- `.nixstring_shell/basement/router.js:116` DOMContentLoaded go click — No null check on `go` — if #go is missing, addEventListener throws and aborts the rest of DOMContentLoaded (urlInput listener never wires).
- `.nixstring_shell/basement/router.js:59` resolve — atlas:// routes are hijacked by host_navigate. Line 59 regex `/^(https?|file|atlas):\/\//` matches `atlas://...`, then line 60 `if (window._
- `.nixstring_shell/basement/tabs.js:19` el — Defined but never called in this file — dead code.
- `.nixstring_shell/basement/tabs.js:68` setShelf — Line 70 accesses state.caches[state.shelf] directly without ensureCache — if the old shelf cache was somehow never initialized this throws. 
- `.nixstring_shell/basement/tabs.js:90` renderTabs — No-op tab rendering — tab state is held in memory only, users cannot see or click tabs. Comment says &#x27;disabled in this chrome mode&#x27; but no f
- `.nixstring_shell/basement/tabs.js:108` loadIntoViewport — Builds `&lt;iframe src=&quot;${url}&quot;&gt;` with unescaped url — XSS / attribute injection. Also no-op when atlas exists (Electron owns content) but the 
- `.nixstring_shell/basement/tabs.js:157` normalizeUrl — Defined but never called in this file — dead code (omnibar is owned by router.js/chrome.js).
- `.nixstring_shell/basement/tabs.js:165` activeTab — Defined but never called in this file — dead code.
- `.nixstring_shell/basement/tabs.js:192` atlas.tabs.onChanged handler — The onChanged merge (lines 192-200) only mutates `c2 = currentCache()` (the current shelf&#x27;s cache). Incoming tabs whose `inc.shelf` is not t
- `.nixstring_shell/basement/toggle_system.js:152` disable — Clears lockedElements but does not tear down the MutationObserver from setupObservables — observer keeps firing on body mutations but with a
- `.nixstring_shell/basement/toggle_system.js:185` window.DOMToggle.init — init() throws if config is null (line 16) — DOMToggle.init() never sets config first, so every call throws &#x27;toggle_system: config not loaded
- `.nixstring_shell/basement/toggle_system.js:179` module export — File mixes ES module and classic-script patterns: `export default DOMToggleSystem;` (line 179) requires &lt;script type=&quot;module&quot;&gt;. If loaded as
- `.nixstring_shell/basement/toggle_system.js:60` applyToggles — Visibility check `const previouslyVisible = el.offsetParent !== null;` (line 60) is wrong for position:fixed elements — offsetParent is null
- `.nixstring_shell/basement/tool_shelf.js:15` route — Silent no-op if nixstringRouter is not loaded yet — clicking a shelf icon does nothing.
- `.nixstring_shell/basement/webgl_router.js:15` window.__webglRouter — chrome.js webglBtn handler still toggles #webgl-overlay canvas display directly (line 217) but webglRouter stub never creates one — canvas m
- `.nixstring_shell/chrome.css:51` #tabstrip force-hidden — tabs.js is still loaded and presumably renders into #tabstrip which is always display:none — dead UI path
- `.nixstring_shell/chrome.css:148` smart view extras — #insp-smart-search is styled here but the element is not present in chrome.html — dead selector
- `.nixstring_shell/chrome.html:181` tick — On renderer offline the catch sets &#x27;renderer offline&#x27; status but the 16ms interval keeps firing 60 times/sec against a dead endpoint with no
- `.nixstring_shell/chrome.html:215` setInterval(tick, 16) — No backoff/retry when :7810 is offline; hammering a dead port at 60Hz. No clearing on page unload — interval leaks if document is torn down.
- `.nixstring_shell/index.html:84` inner script includes — Uses relative &#x27;inner/...&#x27; paths; client_render.js reads window.__ATLAS_BROWSER which is never set in index.html — fetches will hit API=&#x27;&#x27; (r
- `.nixstring_shell/inner/client_render.js:30` _tpl — Dead code — defined but never called anywhere in the module
- `.nixstring_shell/inner/client_render.js:69` mount — XSS risk: wrap.innerHTML = r.html with no sanitize() call — backend output is trusted blindly. sandbox.js exists but is never invoked here.

## Refuted false positives (verify loop caught these)

- `rust/nixstring_renderer/src/lib.rs:62` HexValue::from_distance_t — REFUTED (claim was a false positive). Original note: round() can produce 256 for t exactly 1.0 due to float rounding, which overflows u8 cast (UB / panic in debug)
- `shell/src/net.js:102` setRules — REFUTED (claim was a false positive). Original note: Comment says the dbg &#x27;message&#x27; listener is attached in main.js and routes requestPaused → handlePaused. setRules itself does NOT bind the listener, so if main.js isn&#x27;t wired up the rule set is silentl

## Buggiest files
| file | bugs | functions |
|---|---|---|
| shell/src/main.js | 43 | 195 |
| backend/server.py | 36 | 47 |
| shell/src/verbs.js | 27 | 34 |
| .nixstring_shell/basement/inspector.js | 15 | 27 |
| .nixstring_shell/basement/tabs.js | 14 | 20 |
| rust/nixstring_renderer/src/lib.rs | 13 | 47 |
| shell/src/claude.js | 11 | 19 |
| .nixstring_shell/basement/chrome.js | 10 | 22 |
| .nixstring_shell/basement/toggle_system.js | 10 | 14 |
| .nixstring_shell/basement/router.js | 9 | 15 |
| .nixstring_shell/inner/client_render.js | 9 | 15 |
| shell/preload/preload.js | 9 | 92 |
| mcp/tools.py | 8 | 10 |
| rust/nixstring_renderer/src/main.rs | 7 | 16 |
| .nixstring_shell/basement/concierge.js | 6 | 21 |
| .nixstring_shell/chrome.html | 6 | 12 |
| mcp/registry.json | 6 | 6 |
| rust/nixstring_transformer/src/lib.rs | 6 | 11 |
| backend/theme_engine.py | 5 | 5 |
| mcp/server.py | 5 | 8 |

## Structural observations

- **[high] law-violation: ._downstream gates missing** — CLAUDE.md LAW 0 declares 9 ._ gates (._droplet ._mcp ._backend ._device ._chrome ._rust ._nixi ._embeddings) but only ._gateway/ exists on disk. LAW 0 cannot be enforced — backend/server.py and mcp/server.py receive data directly, not through a ._ gate.
- **[low] stray: it** — 0-byte junk file at repo root (likely typo redirect artifact)
- **[low] stray: the** — 0-byte junk file at repo root (likely typo redirect artifact)
- **[low] dead-file: .bak / .pre-tom-backup files** — .nixstring_shell/chrome.js.bak, chrome.html.pre-tom-backup, index.html.bak, index.html.pre-tom-backup are stale backups that pollute the chrome dir

## Coverage passes
| pass | files | functions | bugs | notes |
|---|---|---|---|---|
| 1 | 58 | 894 | 315 | loaded 8 parts files |
| 2 | 62 | 951 | 359 | loaded 9 parts files |
| 3 | 62 | 1032 | 438 | pass3: 9 parts + 7 adversarial verifiers; 70 new bugs; 2 refuted; coverage complete (0 src files missing) |

---
*Query the DB: `sqlite3 BACKEND/db/debug/nixstring_browser_debug.db`*
*Tables: functions, files, new_bugs, observations, coverage*