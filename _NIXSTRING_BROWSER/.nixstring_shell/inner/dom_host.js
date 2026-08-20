/**
 * inner/dom_host.js — DOM hosting / sandbox for rendered content.
 *
 * Lives in the INNER layer. Provides an isolated mount point for rendered HTML.
 * It does not manage the browser chrome.
 */
(() => {
  function createHost(id) {
    let host = document.getElementById(id);
    if (!host) {
      host = document.createElement('div');
      host.id = id;
      host.className = 'inner-host';
      const mount = document.getElementById('route-mount') || document.getElementById('viewport');
      if (mount) mount.appendChild(host);
    }
    return host;
  }

  function sandboxHtml(html) {
    const host = createHost('inner-sandbox');
    // Route through the LAW-0 content gate before insertion.
    host.innerHTML = window.innerSandbox ? window.innerSandbox.sanitize(html) : html;
    return host;
  }

  function emptyHost(id) {
    const host = document.getElementById(id);
    if (host) host.innerHTML = '';
  }

  function queryWithin(selector, hostId = 'inner-sandbox') {
    const host = document.getElementById(hostId);
    return host ? host.querySelectorAll(selector) : [];
  }

  window.innerDomHost = {
    createHost,
    sandboxHtml,
    emptyHost,
    queryWithin,
  };
})();
