/* vault_client.js — the app's read/write path to the client-side secrets
 * vault (2026-08-19). LAW_8: frontends never own auth state in localStorage.
 *
 * The vault lives behind :7805 (/api/secrets/*) on the client machine.
 * Values move over loopback only; /get is loopback-peer-only server-side.
 *
 * Shape: async truth + sync cache.
 *   vaultClient.get(svc, acct)  → Promise<value|null>  (fetches + caches)
 *   vaultClient.cached(svc, acct) → value|null         (sync; null until hydrated)
 *   vaultClient.set(svc, acct, value) → Promise        (writes journal + cache)
 *   vaultClient.revoke(svc, acct)     → Promise
 *
 * If :7805 is down (plain-browser context), everything resolves null and the
 * caller falls back to the nixzlab_session cookie — the vault is authoritative
 * where it exists, never a hard dependency that black-screens the app.
 */
(function () {
  "use strict";
  if (window.vaultClient) return;

  const API = "http://127.0.0.1:7805/api/secrets";
  const cache = new Map();
  const key = (s, a) => s + ":" + a;

  async function get(service, account) {
    try {
      const r = await fetch(API + "/get", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ service, account }),
      });
      const j = await r.json();
      const v = j && j.ok ? j.value : null;
      if (v != null) cache.set(key(service, account), v);
      return v;
    } catch { return null; }
  }

  async function set(service, account, value, kind) {
    try {
      const r = await fetch(API + "/set", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ service, account, value, kind: kind || "session" }),
      });
      const j = await r.json();
      if (j && j.ok) cache.set(key(service, account), value);
      return !!(j && j.ok);
    } catch { return false; }
  }

  async function revoke(service, account) {
    try {
      await fetch(API + "/revoke", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ service, account, reason: "logout" }),
      });
    } catch {}
    cache.delete(key(service, account));
  }

  function cached(service, account) {
    return cache.has(key(service, account)) ? cache.get(key(service, account)) : null;
  }

  window.vaultClient = { get, set, revoke, cached };
})();
