/**
 * ._gateway/portal.js — the LAW-0 entry gate for bin/home (:7900) portal data
 * entering the browser shell.
 *
 * This is the ONLY place in the browser shell that knows the :7900 base URL or the
 * realtor portal slug. basement/tabs.js (SHELF_URLS.realtor) and
 * basement/router.js (explorer route) both resolve through window.portalGateway,
 * so the :7900 origin is single-sourced here. Restored from the legacy
 * browser_legacy/._gateway/gateway.py convention (2026-07-26).
 *
 * Future phases add fetchProfile(slug) → structured JSON from a new :7900 API,
 * label every inbound request, and forward to downstream ._ gates.
 */
(() => {
  const portalBase = (window.__ATLAS_BROWSER && window.__ATLAS_BROWSER.portalBase) ||
                    'http://127.0.0.1:7900';

  window.portalGateway = {
    portalBase,
    defaultSlug: 'realtor-portal',
    resolve(slug = this.defaultSlug) {
      return { slug, url: `${portalBase}/${slug}`, kind: 'realtor' };
    }
    // future: async fetchProfile(slug) { ... }
  };
})();