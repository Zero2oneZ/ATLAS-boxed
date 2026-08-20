/**
 * basement/history_store.js — browsing history layer.
 *
 * Lives in the BASEMENT. Records navigation history per tab.
 * Does NOT render web content.
 */
(() => {
  const history = new Map();

  function key(tabId) {
    return tabId || 'global';
  }

  function push(tabId, entry) {
    const k = key(tabId);
    if (!history.has(k)) history.set(k, []);
    history.get(k).push({ ...entry, ts: Date.now() });
  }

  function back(tabId) {
    const stack = history.get(key(tabId)) || [];
    if (stack.length > 1) stack.pop();
    return stack[stack.length - 1] || null;
  }

  function list(tabId) {
    return [...(history.get(key(tabId)) || [])];
  }

  function clear(tabId) {
    history.delete(key(tabId));
  }

  window.addEventListener('nixstring:route', (e) => {
    const tabId = window.basementTabs?.active();
    push(tabId, { route: e.detail?.route, url: e.detail?.url });
  });

  window.basementHistory = { push, back, list, clear };
})();
