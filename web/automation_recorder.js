/* automation_recorder.js — client half of the automation recorder (2026-08-19).
 *
 * One global: window.__atlasRecorder. The browser chrome (NixBrowserTab) calls
 *   __atlasRecorder.start(prompt)   → POST /api/recordings, begins capture
 *   __atlasRecorder.stop()          → POST /stop, returns the session
 *   __atlasRecorder.nav(tabId, url) → chrome-level hook: call on every navigation
 *   __atlasRecorder.status()        → {recording, session_id, events}
 *
 * While recording it captures, from whatever document it lives in:
 *   click / input / change(select) / submit / keydown(Enter) / scroll (throttled)
 * …plus whatever the chrome feeds it via .nav() (the only reliable way to see
 * navigations of native WebContentsViews).
 *
 * Value discipline: password fields are classified and NEVER sent raw — the
 * backend double-checks (value_kind=password → stored redacted).
 *
 * Idle toast: polls /api/recordings/<id>/idle every 10s; past the server
 * threshold it pops a small toast with a text box — comments land as notes on
 * the session and steer the LLM separation pass.
 *
 * Cross-origin honesty: in-page events are only visible where this script is
 * actually loaded (same-origin iframes get a copy injected by the chrome;
 * native cross-origin views contribute nav/click-through events only, until
 * the Electron preload feeds us CDP input events).
 */
(function () {
  "use strict";
  if (window.__atlasRecorder) return;

  const API = (window.AUTOMATION_API || "http://127.0.0.1:7831") + "/api/recordings";
  const IDLE_POLL_MS = 10000;

  const R = {
    session: null,          // {session_id, prompt}
    tabId: null,
    _idleTimer: null,
    _toastShown: false,
    _lastScroll: 0,
  };

  const post = (path, body) => fetch(API + path, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  }).then(r => r.json()).catch(() => null);

  const cssPath = (el) => {
    if (!el || !el.tagName) return null;
    const parts = [];
    while (el && el.nodeType === 1 && parts.length < 6) {
      let p = el.tagName.toLowerCase();
      if (el.id) { parts.unshift("#" + el.id); break; }
      const sib = el.parentNode ? [...el.parentNode.children].filter(c => c.tagName === el.tagName) : [];
      if (sib.length > 1) p += `:nth-of-type(${sib.indexOf(el) + 1})`;
      parts.unshift(p);
      el = el.parentElement;
    }
    return parts.join(" > ");
  };

  const classifyInput = (el) => {
    const t = (el.type || "").toLowerCase();
    if (t === "password") return "password";
    if (t === "email") return "email";
    if (t === "file") return "file";
    if (t === "search") return "search";
    return "text";
  };

  const labelOf = (el) =>
    // SECURITY (2026-08-19): NEVER fall back to el.value here — for an
    // <input type=password> the value IS the secret, and it would land in
    // the store as a raw click/input label, defeating server-side redaction.
    (el.getAttribute && (el.getAttribute("aria-label") || el.placeholder || el.name)
      || el.innerText || el.id || el.tagName || "").toString().slice(0, 80);

  // Strip credential-shaped query params from URLs before they leave the page.
  const scrubUrl = (u) => {
    try {
      const x = new URL(u);
      const SENSITIVE = /^(token|session|sess|auth|key|api_?key|access_token|code|sig|signature|jwt|bearer)$/i;
      for (const k of [...x.searchParams.keys()])
        if (SENSITIVE.test(k)) x.searchParams.set(k, "<redacted>");
      return x.toString();
    } catch { return u; }
  };

  // Pattern-scrub free text (labels, input values) for CC/SSN shapes.
  const scrubText = (s) => typeof s === "string"
    ? s.replace(/\b(?:\d[ -]?){13,19}\b/g, "<cc?>").replace(/\b\d{3}-\d{2}-\d{4}\b/g, "<ssn?>")
    : s;

  const ev = (kind, extra) => {
    if (!R.session) return;
    post(`/${R.session.session_id}/events`, Object.assign({
      kind, url: scrubUrl(location.href), tab_id: R.tabId,
    }, extra || {}));
  };

  // ── DOM capture ──────────────────────────────────────────────────────────
  const onClick = (e) => {
    const t = e.target.closest("a,button,[role=button],input[type=submit]") || e.target;
    ev("click", { selector: cssPath(t), label: scrubText(labelOf(t)) });
  };
  const onInput = (e) => {
    const el = e.target;
    if (!el || !el.tagName) return;
    const vk = classifyInput(el);
    ev("input", {
      selector: cssPath(el), label: scrubText(labelOf(el)), value_kind: vk,
      value: vk === "password" ? undefined : scrubText((el.value || "").slice(0, 200)),
    });
  };
  const onChange = (e) => {
    const el = e.target;
    if (el && el.tagName === "SELECT")
      ev("select", { selector: cssPath(el), label: labelOf(el), value: el.value });
  };
  const onSubmit = (e) => ev("submit", { selector: cssPath(e.target), label: labelOf(e.target) });
  const onKey = (e) => { if (e.key === "Enter") ev("key", { meta: { key: "Enter" } }); };
  const onScroll = () => {
    const now = Date.now();
    if (now - R._lastScroll < 1500) return;   // throttle
    R._lastScroll = now;
    ev("scroll", { meta: { y: Math.round(window.scrollY) } });
  };

  const attach = () => {
    document.addEventListener("click", onClick, true);
    document.addEventListener("input", onInput, true);
    document.addEventListener("change", onChange, true);
    document.addEventListener("submit", onSubmit, true);
    document.addEventListener("keydown", onKey, true);
    window.addEventListener("scroll", onScroll, { passive: true });
  };
  const detach = () => {
    document.removeEventListener("click", onClick, true);
    document.removeEventListener("input", onInput, true);
    document.removeEventListener("change", onChange, true);
    document.removeEventListener("submit", onSubmit, true);
    document.removeEventListener("keydown", onKey, true);
    window.removeEventListener("scroll", onScroll);
  };

  // ── idle toast ───────────────────────────────────────────────────────────
  const showToast = () => {
    if (R._toastShown || !R.session) return;
    R._toastShown = true;
    const d = document.createElement("div");
    d.id = "__atlas-idle-toast";
    d.style.cssText = "position:fixed;bottom:24px;right:24px;z-index:999999;background:#141418;"
      + "border:1px solid #2e2e38;border-radius:12px;padding:14px;width:300px;color:#ddd;"
      + "font:13px system-ui;box-shadow:0 8px 30px rgba(0,0,0,.5)";
    d.innerHTML =
      '<div style="font-weight:600;margin-bottom:6px">⏺ still recording — anything to add?</div>'
      + '<div style="color:#888;font-size:11px;margin-bottom:8px">thoughts here steer how the automation gets built</div>'
      + '<textarea placeholder="e.g. the PDF step only shows after login…" style="width:100%;height:56px;'
      + 'background:#0a0a0e;border:1px solid #2e2e38;border-radius:8px;color:#ddd;padding:6px;resize:none"></textarea>'
      + '<div style="display:flex;gap:8px;margin-top:8px;justify-content:flex-end">'
      + '<button data-x="skip" style="background:none;border:1px solid #2e2e38;color:#888;border-radius:8px;padding:4px 10px;cursor:pointer">skip</button>'
      + '<button data-x="save" style="background:#00d2d3;border:none;color:#000;border-radius:8px;padding:4px 12px;font-weight:600;cursor:pointer">add note</button>'
      + "</div>";
    document.body.appendChild(d);
    const close = () => { d.remove(); R._toastShown = false; };
    d.querySelector('[data-x="skip"]').onclick = close;
    d.querySelector('[data-x="save"]').onclick = () => {
      const v = d.querySelector("textarea").value.trim();
      if (v) post(`/${R.session.session_id}/notes`, { body: v, source: "idle_toast" });
      close();
    };
  };

  const pollIdle = () => {
    if (!R.session) return;
    fetch(`${API}/${R.session.session_id}/idle`).then(r => r.json()).then(j => {
      if (j && j.should_toast) showToast();
    }).catch(() => {});
  };

  // ── public API ───────────────────────────────────────────────────────────
  window.__atlasRecorder = {
    async start(prompt, opts) {
      if (R.session) return { ok: false, error: "already recording" };
      const r = await post("", { prompt, origin: "client", owner_id: (opts || {}).owner_id });
      if (!r || !r.session_id) return { ok: false, error: "server refused" };
      R.session = r;
      R.tabId = (opts || {}).tab_id || null;
      attach();
      R._idleTimer = setInterval(pollIdle, IDLE_POLL_MS);
      ev("marker", { label: "recording started: " + prompt });
      return { ok: true, session_id: r.session_id };
    },
    async stop() {
      if (!R.session) return { ok: false, error: "not recording" };
      ev("marker", { label: "recording stopped" });
      detach();
      clearInterval(R._idleTimer);
      const sid = R.session.session_id;
      const r = await post(`/${sid}/stop`);
      R.session = null;
      return Object.assign({ ok: true, session_id: sid }, r || {});
    },
    nav(tabId, url, title) {   // chrome-level navigation hook
      if (!R.session) return;
      post(`/${R.session.session_id}/events`,
        { kind: "nav", url: scrubUrl(url), tab_id: tabId, label: scrubText(title || url) });
    },
    note(text) {
      if (!R.session || !text) return;
      post(`/${R.session.session_id}/notes`, { body: text, source: "manual" });
    },
    status() {
      return { recording: !!R.session, session_id: R.session && R.session.session_id };
    },
    _R: R,
  };
})();
