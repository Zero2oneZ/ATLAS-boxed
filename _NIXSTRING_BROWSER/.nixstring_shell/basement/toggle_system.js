// toggle_system.js
// Boolean toggle control for DOM elements based on LOCKED.md configuration

class DOMToggleSystem {
  constructor() {
    this.lockedElements = new Map(); // selector -> { priority, reason, locked }
    this.elements = new Map(); // selector -> NodeList of matched elements
    this.observables = [];
    this.config = null;
    this.enabled = false;
  }

  // Initialize on DOM ready
  async init() {
    if (!this.config) this.config = {};
    await this.loadConfig();
    this.applyToggles();
    this.setupObservables();
    this.enabled = true;
  }

  // Load LOCKED.md configuration from the backend (the renderer has no Node
  // fs/path — a dynamic import('fs') rejects in the browser). Falls back to an
  // empty config so the rest of the system stays functional.
  async loadConfig() {
    const api = (window.__ATLAS_BROWSER && window.__ATLAS_BROWSER.api) || '';
    try {
      const res = await fetch(api + '/browser/static/basement/LOCKED.md');
      if (!res.ok) return;
      const content = await res.text();
      const lines = content.trim().split('\n').filter((line) => line.trim());
      for (const line of lines) {
        const match = line.match(/^(\S+)\|priority:(\d+)\|reason:(.+)$/);
        if (match) {
          const [_, selector, priorityStr, reason] = match;
          const priority = parseInt(priorityStr, 10);
          this.lockedElements.set(selector, {
            priority,
            reason: reason.trim(),
            locked: true
          });
        }
      }
    } catch (err) {
      console.warn('toggle_system: LOCKED.md not loaded:', err && err.message);
    }
  }

  // Apply toggle states to DOM
  applyToggles() {
    for (const [selector, config] of this.lockedElements.entries()) {
      const elements = document.querySelectorAll(selector);
      if (elements.length === 0) continue;

      this.elements.set(selector, elements);

      for (const el of elements) {
        const previouslyVisible = el.offsetParent !== null;

        if (config.locked) {
          // Lock the element (hide it)
          el.style.display = 'none';
          el.dataset.toggleLocked = 'true';
          el.dataset.togglePriority = config.priority;
          el.dataset.toggleReason = config.reason;
        } else if (previouslyVisible) {
          // Unlock the element (show it)
          el.style.display = ''; // Reset to default
          el.dataset.toggleLocked = 'false';
        }
      }
    }
  }

  // Setup reactive observables
  setupObservables() {
    const observer = new MutationObserver((mutations) => {
      for (const mutation of mutations) {
        for (const node of mutation.addedNodes) {
          // addedNodes may be text/comment nodes with no querySelectorAll.
          if (!node || node.nodeType !== 1 || !node.querySelectorAll) continue;
          for (const [selector, config] of this.lockedElements.entries()) {
            const newElements = node.querySelectorAll(selector);
            for (const el of newElements) {
              if (config.locked) {
                el.style.display = 'none';
                el.dataset.toggleLocked = 'true';
              }
            }
          }
        }
      }
    });

    observer.observe(document.body, { childList: true, subtree: true });
  }

  // Toggle a specific selector. `locked` is the desired state (true=lock,
  // false=unlock); omit it to flip to the opposite of the current state.
  toggleSelector(selector, locked = null) {
    if (locked === null) {
      locked = !this.lockedElements.get(selector)?.locked;
    }

    if (locked) {
      // Lock it
      this.lockedElements.set(selector, {
        priority: 1,
        reason: 'Toggled via API',
        locked: true
      });
    } else {
      // Unlock it
      this.lockedElements.delete(selector);
    }

    this.applyToggles();
    return this.getToggleState(selector);
  }

  // Get toggle state for selector
  getToggleState(selector) {
    return this.lockedElements.has(selector);
  }

  // Get all locked selectors
  getLockedSelectors() {
    return Array.from(this.lockedElements.keys());
  }

  // List all toggle states with details
  listToggles() {
    const result = [];
    for (const [selector, config] of this.lockedElements.entries()) {
      const count = this.elements.get(selector)?.length || 0;
      result.push({
        selector,
        locked: config.locked,
        priority: config.priority,
        reason: config.reason,
        count
      });
    }
    return result;
  }

  // Enable/disable the entire system
  enable() {
    this.applyToggles();
  }

  disable() {
    // Reset all elements to their natural state
    for (const [selector, config] of this.lockedElements.entries()) {
      const elements = this.elements.get(selector);
      for (const el of elements || []) {
        el.style.display = '';
        el.dataset.toggleLocked = 'false';
      }
    }
    this.lockedElements.clear();
  }

  // Export configuration for debugging
  exportConfig() {
    const config = {
      timestamp: new Date().toISOString(),
      toggles: Array.from(this.lockedElements.entries()).map(([selector, config]) => ({
        selector,
        ...config
      })),
      count: this.lockedElements.size
    };
    return JSON.stringify(config, null, 2);
  }
}

// Browser API (loaded as a classic <script>, so no ESM `export default` —
// that would throw a SyntaxError at parse time and kill the whole file).
if (typeof window !== 'undefined') {
  window.DOMToggleSystem = DOMToggleSystem;
  window.DOMToggle = {
    init: () => {
      const system = new DOMToggleSystem();
      system.init();
      return system;
    }
  };
}
