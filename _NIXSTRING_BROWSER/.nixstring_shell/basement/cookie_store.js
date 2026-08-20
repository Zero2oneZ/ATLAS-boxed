/**
 * basement/cookie_store.js — cookie jar layer.
 *
 * Lives in the BASEMENT. Stores per-domain cookies for the browser chrome.
 * This is NOT web content storage; content cookies are managed by the webview.
 */
(() => {
  const jar = new Map();

  function domainKey(url) {
    try {
      return new URL(url).hostname;
    } catch {
      return 'local';
    }
  }

  function set(domain, name, value, opts = {}) {
    const k = `${domain}:${name}`;
    jar.set(k, { value, ...opts, updated: Date.now() });
  }

  function get(domain, name) {
    return jar.get(`${domain}:${name}`) || null;
  }

  function all(domain) {
    const out = [];
    for (const [k, v] of jar.entries()) {
      if (k.startsWith(domain + ':')) out.push({ name: k.slice(domain.length + 1), ...v });
    }
    return out;
  }

  function remove(domain, name) {
    jar.delete(`${domain}:${name}`);
  }

  window.basementCookie = {
    set: (url, name, value, opts) => set(domainKey(url), name, value, opts),
    get: (url, name) => get(domainKey(url), name),
    all: (url) => all(domainKey(url)),
    remove: (url, name) => remove(domainKey(url), name),
  };
})();
