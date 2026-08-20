// atlas-browser · renderer preload
// Exposes a typed atlas API into the renderer chrome (tab strip + dock).
// This is the chrome-side surface only. Page-side __atlas is injected via CDP.

const { contextBridge, ipcRenderer } = require('electron');

const call = (ch, args) => ipcRenderer.invoke(ch, args);

contextBridge.exposeInMainWorld('atlas', {
  tabs: {
    list:     ()               => call('tabs:list'),
    new:      (url, opts = {}) => call('tabs:new', { url, ...opts }),
    close:    (tab_id)         => call('tabs:close', { tab_id }),
    activate: (tab_id)         => call('tabs:activate', { tab_id }),
    lock:     (tab_id, platform, label) => call('tabs:lock', { tab_id, platform, label }),
    unlock:   (tab_id)         => call('tabs:unlock', { tab_id }),
    onChanged: (cb) => {
      const h = (_e, tabs) => cb(tabs);
      ipcRenderer.on('tabs:changed', h);
      return () => ipcRenderer.removeListener('tabs:changed', h);
    },
    // Layout is renderer-owned: web content is drawn by a native view that
    // floats above the page, so main cannot infer where it goes. The GUI
    // reports the pixel rect of its pageview element and hides the view when
    // it shows something else — otherwise the view covers the app.
    setBounds:  (rect)    => call('tabs:bounds', rect || {}),
    setVisible: (visible) => call('tabs:setVisible', { visible: !!visible }),
    debug:      ()        => call('tabs:debug'),
  },
  // Cookie material for a domain, read from the web-content partition. The
  // renderer chooses whether to vault it and under which case — main does not
  // know which case is active. Never exposed to page content: this bridge
  // belongs to the chrome window, and web views are created with no preload.
  session: {
    cookies: (domain) => call('session:cookies', { domain }),
  },
  nav: {
    goto:    (tab_id, url) => call('nav:goto',    { tab_id, url }),
    back:    (tab_id)      => call('nav:back',    { tab_id }),
    forward: (tab_id)      => call('nav:forward', { tab_id }),
    reload:  (tab_id)      => call('nav:reload',  { tab_id }),
  },
  wasm: {
    load:   (filePath)       => call('wasm:load',   { filePath }),
    unload: ()                => call('wasm:unload'),
    status: ()                => call('wasm:status'),
    event:  (payload)         => call('wasm:event', { payload }),
  },
  svgAgent: {
    load:    ()                => call('svg_agent:load'),
    unload:  ()                => call('svg_agent:unload'),
    status:  ()                => call('svg_agent:status'),
    parse:   (svgText)         => call('svg_agent:parse',  { svgText }),
    mutate:  (id, status, progress) => call('svg_agent:mutate', { id, status, progress }),
    getSvg:  ()                => call('svg_agent:getSvg'),
  },
  scene: {
    renderSvg: (svgText)       => call('scene:renderSvg', { svgText }),
  },
  dom: {
    snapshot: (tab_id, mode = 'outer') => call('dom:snapshot', { tab_id, mode }),
  },
  eval: {
    js: (tab_id, expr, await_promise = false) =>
      call('eval:js', { tab_id, expr, await_promise }),
  },
  // DOM authority: grab any tab's DOM, inject custom divs into it, clear
  // them by id. The app tab's per-tab render control channel.
  dom: {
    grab:   (tab_id, opts = {})        => call('dom:grab',   { tab_id, ...opts }),
    inject: (tab_id, html, opts = {})  => call('dom:inject', { tab_id, html, ...opts }),
    clear:  (tab_id, inject_id)        => call('dom:clear',  { tab_id, inject_id }),
  },
  // The chrome layer's self-sizing: strip (26) closed, taller with rails.
  chrome: {
    expand: (height) => call('chrome:expand', { height }),
  },
  // Generic verb caller — anything in shell/src/verbs.js.
  // Example: atlas.verb('inject.button', { tab_id, anchor_selector:'h1', label:'hi' })
  verb: (verb, args) => call('verb:call', { verb, args }),

  search: {
    allTabs: (query, opts = {}) => call('search:all_tabs', { query, ...opts }),
  },
  net: {
    intercept: (tab_id, rules) => call('net:intercept', { tab_id, rules }),
    clear:     (tab_id)        => call('net:clear',     { tab_id }),
  },
  recipe: {
    save: (name, body, kind = 'js') => call('recipe:save', { name, body, kind }),
    list: (grep)                     => call('recipe:list', { grep }),
    get:  (cid_or_name)              => call('recipe:get',  { cid_or_name }),
    run:  (cid_or_name, tab_id)      => call('recipe:run',  { cid_or_name, tab_id }),
  },
  link: {
    neighbors: (url, opts = {}) => call('link:neighbors', { url, ...opts }),
    graph:     (opts = {})       => call('link:graph', opts),
  },
  capture: {
    screenshot: (tab_id, full_page = false) => call('capture:screenshot', { tab_id, full_page }),
    console:    (tab_id, since_ms = 0)       => call('capture:console',    { tab_id, since_ms }),
    network:    (tab_id, since_ms = 0)       => call('capture:network',    { tab_id, since_ms }),
    mutations:  (tab_id, since_ms = 0, limit = 200) => call('capture:mutations', { tab_id, since_ms, limit }),
    query:   (filter = {})                    => call('capture:query',   filter),
    body:    (cid, opts = {})                 => call('capture:body',    { cid, ...opts }),
    hold:    (capture_cid, opts = {})         => call('capture:hold',    { capture_cid, ...opts }),
    release: (capture_cid)                    => call('capture:release', { capture_cid }),
    onEvent: (cb) => ipcRenderer.on('capture:event', (_e, ev) => cb(ev)),
  },
  bookmark: {
    add:    (url, title) => call('bookmark:add',    { url, title }),
    remove: (id_or_url)  => call('bookmark:remove', { id_or_url }),
    list:   (grep)       => call('bookmark:list',   { grep }),
  },
  history: {
    search: (grep, limit) => call('history:search', { grep, limit }),
  },
  case: {
    bind: (case_name, url_pattern, recipes) =>
      call('case:bind', { case_name, url_pattern, recipes }),
    list: () => call('case:list'),
  },
  core: { up: () => call('core:up') },

  // ATLAS engine read-bridge — the r1 spine (projects → node → children).
  // Read-only in P1; served by bin/home (:7900) through the main process.
  engine: {
    projects: ()        => call('engine:projects'),
    node:     (scope)   => call('engine:node', { scope }),
    chats:    ()        => call('engine:chats'),
    build:    ()        => call('engine:build'),
    graph:    ()        => call('engine:graph'),
    post:     (path, body)      => call('engine:post', { path, body }),
    control:  (scope, op, args) => call('engine:control', { scope, op, args }),
  },

  onFocusUrl:  (cb) => ipcRenderer.on('focus:url',  () => cb()),
  onFocusDock: (cb) => ipcRenderer.on('focus:dock', () => cb()),
  onSignal:    (cb) => ipcRenderer.on('page:signal', (_e, ev) => cb(ev)),
  onDownload:  (cb) => ipcRenderer.on('download:done', (_e, d) => cb(d)),
  onNixiAffected: (cb) => {
    const h = (_e, ev) => cb(ev);
    ipcRenderer.on('nixi:affected', h);
    return () => ipcRenderer.removeListener('nixi:affected', h);
  },
  onFireworks: (cb) => {
    const h = (_e, ev) => cb(ev);
    ipcRenderer.on('fireworks:spawn', h);
    return () => ipcRenderer.removeListener('fireworks:spawn', h);
  },
  onWdTick: (cb) => {
    const h = (_e, ev) => cb(ev);
    ipcRenderer.on('wd:tick', h);
    return () => ipcRenderer.removeListener('wd:tick', h);
  },
  // generic listener for bottom-bar + custom channels
  on: (ch, cb) => {
    const h = (_e, ev) => cb(ev);
    ipcRenderer.on(ch, h);
    return () => ipcRenderer.removeListener(ch, h);
  },
  emit: (ch, payload) => ipcRenderer.send(ch, payload),

  // ─── Smart Browser (nixstring_smart_browser) ───────────────────────────
  smart: {
    init:       (session_cid)            => call('smart:init', { session_cid }),
    query:      (text, opts = {})         => call('smart:query', { text, top_k: opts.top_k || 10, filters: opts.filters || {} }),
    mouseContext: (tab_id, x, y)           => call('smart:mouse_context', { tab_id, x, y }),
    health:     ()                        => call('smart:health'),
    capture:    (tab_id)                  => call('smart:capture', { tab_id }),
    purge:      (before_ms)              => call('smart:purge', { before_ms }),
  },

  harness: {
    snapshot: () => call('harness:snapshot'),
    list:     () => call('harness:list'),
    reload:   () => call('harness:reload'),
  },
  inspector: {
    setOpen: (open) => call('insp:set_open', { open }),
    onEvent: (cb) => ipcRenderer.on('insp:event', (_e, ev) => cb(ev)),
  },
  theme: {
    onShell:  (cb) => ipcRenderer.on('theme:shell',  (_e, spec) => cb(spec)),
    onGlobal: (cb) => ipcRenderer.on('theme:global', () => cb()),
  },
  profile: {
    onBound: (cb) => ipcRenderer.on('profile:bound', (_e, p) => cb(p)),
  },

  claude: {
    hasKey: () => call('claude:has_key'),
    reset:  () => call('claude:reset'),
    chat:   (message, tab_ids) => call('claude:chat', { message, tab_ids }),
    confirm: (id, approved, opts) => call('claude:confirm', { id, approved, remember: opts?.remember, tier: opts?.tier }),
    saveLastAs: (name) => call('claude:save_last_as', { name }),
    refreshKey: () => call('claude:refresh_key'),
    onEvent: (cb) => {
      const h = (_e, ev) => cb(ev);
      ipcRenderer.on('claude:event', h);
      return () => ipcRenderer.removeListener('claude:event', h);
    },
  },

  // Setup concierge — walks the user through connecting services via the salted vault.
  // status + plan are GET; chat, set, launch are POST (bin/home routes).
  // All calls go through bin/home (:7900) → atlas_setup → secrets_store (AES-256-GCM).
  setup: {
    status: (scope, caps) => {
      const params = new URLSearchParams();
      if (scope) params.set('scope', scope);
      if (caps) params.set('caps', Array.isArray(caps) ? caps.join(',') : caps);
      return call('engine:read', '/api/setup/status' + (params.toString() ? '?' + params : ''));
    },
    plan: (scope, caps) => {
      const params = new URLSearchParams();
      if (scope) params.set('scope', scope);
      if (caps) params.set('caps', Array.isArray(caps) ? caps.join(',') : caps);
      return call('engine:read', '/api/setup/plan' + (params.toString() ? '?' + params : ''));
    },
    chat:   (profile, caps, say, slot, value, skip_slot) =>
      call('engine:post', { path: '/api/setup/chat', body: { profile, caps, say, slot, value, skip_slot } }),
    set:    (profile, slot, value) =>
      call('engine:post', { path: '/api/setup/set', body: { profile, slot, value } }),
    launch: (profile, capability) =>
      call('engine:post', { path: '/api/setup/launch', body: { profile, capability } }),
  },
});
