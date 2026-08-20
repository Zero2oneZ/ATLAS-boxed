// <gently-os> · the Godot-node-in-DOM primitive.
//
// Per Tom 2026-06-22:
//   "make the chat render a <gentlyOS> html tag identical to node in godot
//    so we can hold 2 click states and an iframe canvas threejs · we just
//    send lil signals and show nano the piece of js we need and they
//    compute it and we get back a hash · and we got the next decision"
//
// Mechanics:
//   - 2-state machine (state="initial"|"alt", attribute-driven)
//   - Slots: state-a-view, state-b-view, canvas (for iframe Three.js etc)
//   - On click: dispatches a CustomEvent("gently:click") that bubbles
//   - If compute-script is set: sends it to Nano via /api/gen with
//     intent="execute_safe_js"; the returned recipe_cid becomes the new
//     state token and is reflected back as data-result-cid
//   - Recursive: can contain other <gently-os> elements
//   - cid attribute: ties this node to a substrate compose_cid
//
// Usage:
//   <gently-os cid="abc..." state="initial" compute-script="state === 'initial' ? 'alt' : 'initial'">
//     <span slot="state-a-view">first body</span>
//     <span slot="state-b-view">second body</span>
//     <iframe slot="canvas" src="/bundles/<scene_cid>/play.html" sandbox="allow-scripts"></iframe>
//   </gently-os>

(function () {
  if (customElements.get('gently-os')) return;

  const TEMPLATE = document.createElement('template');
  TEMPLATE.innerHTML = `
    <style>
      :host {
        display: block;
        border: 1px solid var(--border, #2a2a2a);
        border-radius: 8px;
        padding: 10px;
        background: var(--bg2, #111);
        color: var(--fg, #ddd);
        font-family: ui-sans-serif, system-ui, sans-serif;
        font-size: 12px;
        cursor: pointer;
        user-select: none;
        transition: border-color 0.15s ease;
        position: relative;
      }
      :host(:hover)      { border-color: var(--accent, #16a085); }
      :host([state="alt"]) { border-left: 3px solid var(--accent-alt, #f39c12); }
      :host([computing]) { opacity: 0.7; pointer-events: none; }
      .badge {
        position: absolute; top: 6px; right: 8px;
        font-family: monospace; font-size: 9px; color: var(--fg2, #888);
      }
      .body { padding: 6px 0; }
      .canvas-wrap { margin-top: 8px; }
      .canvas-wrap ::slotted(iframe) {
        width: 100%; min-height: 200px; border: 0; border-radius: 4px;
        background: #000;
      }
      .signal-log {
        margin-top: 6px; font-family: monospace; font-size: 9px;
        color: var(--fg2, #888); max-height: 60px; overflow-y: auto;
      }
      .nested ::slotted(gently-os) {
        margin-top: 6px; margin-left: 12px;
      }
    </style>
    <span class="badge" id="badge"></span>
    <div class="body" id="body">
      <slot name="state-a-view"></slot>
      <slot name="state-b-view"></slot>
    </div>
    <div class="canvas-wrap"><slot name="canvas"></slot></div>
    <div class="nested"><slot></slot></div>
    <div class="signal-log" id="signal-log"></div>
  `;

  class GentlyOS extends HTMLElement {
    static get observedAttributes() {
      return ['state', 'cid', 'signal-target', 'compute-script', 'computing'];
    }

    constructor() {
      super();
      const root = this.attachShadow({ mode: 'open' });
      root.appendChild(TEMPLATE.content.cloneNode(true));
      this._signalLog = [];
      this._handleClick = this._handleClick.bind(this);
    }

    connectedCallback() {
      if (!this.hasAttribute('state')) this.setAttribute('state', 'initial');
      this.addEventListener('click', this._handleClick);
      this._refreshBadge();
      this._refreshSlotVisibility();
    }

    disconnectedCallback() {
      this.removeEventListener('click', this._handleClick);
    }

    attributeChangedCallback(name, oldVal, newVal) {
      if (name === 'state' || name === 'cid') {
        this._refreshBadge();
        this._refreshSlotVisibility();
      }
    }

    _refreshBadge() {
      const badge = this.shadowRoot.getElementById('badge');
      const cid = (this.getAttribute('cid') || '').slice(0, 8);
      const state = this.getAttribute('state') || 'initial';
      badge.textContent = `${state}${cid ? ' · ' + cid : ''}`;
    }

    _refreshSlotVisibility() {
      const state = this.getAttribute('state') || 'initial';
      const showA = (state === 'initial');
      this.shadowRoot.querySelector('slot[name="state-a-view"]').style.display = showA ? '' : 'none';
      this.shadowRoot.querySelector('slot[name="state-b-view"]').style.display = showA ? 'none' : '';
    }

    _logSignal(line) {
      const log = this.shadowRoot.getElementById('signal-log');
      this._signalLog.unshift(line);
      if (this._signalLog.length > 6) this._signalLog.pop();
      log.textContent = this._signalLog.join('\n');
    }

    async _handleClick(ev) {
      // Don't double-fire if click came from a nested gently-os
      if (ev.target !== this) return;
      ev.stopPropagation();

      const detail = {
        cid: this.getAttribute('cid'),
        state: this.getAttribute('state'),
        signal_target: this.getAttribute('signal-target'),
        click_count: (this._click_count = (this._click_count || 0) + 1),
        at: Date.now(),
      };
      this.dispatchEvent(new CustomEvent('gently:click', {
        detail, bubbles: true, composed: true,
      }));
      this._logSignal(`@click → ${detail.signal_target || '(no target)'}`);

      const script = this.getAttribute('compute-script');
      if (!script) {
        // No Nano hop · just flip the 2-state machine locally
        const cur = this.getAttribute('state') || 'initial';
        this.setAttribute('state', cur === 'initial' ? 'alt' : 'initial');
        return;
      }

      // Hand the snippet to Nano · get back a hash · use as next state token
      this.setAttribute('computing', '');
      try {
        const body = JSON.stringify({
          intent: 'execute_safe_js',
          context: script,
          intent_detail: JSON.stringify({
            state: this.getAttribute('state'),
            click_count: detail.click_count,
            cid: this.getAttribute('cid'),
          }),
        });
        const resp = await fetch('/api/gen', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body,
        });
        const data = await resp.json();
        if (data.ok) {
          const recipeCid = data.data.recipe_cid;
          const result = data.data.output;
          this.setAttribute('data-result-cid', recipeCid);
          // Pick next state from result if it's a string, else flip
          let nextState;
          if (typeof result === 'string') {
            nextState = result;
          } else if (result && typeof result === 'object' && result.next_state) {
            nextState = result.next_state;
          } else {
            const cur = this.getAttribute('state') || 'initial';
            nextState = cur === 'initial' ? 'alt' : 'initial';
          }
          this.setAttribute('state', nextState);
          this._logSignal(`nano → ${recipeCid.slice(0,8)} · state=${nextState}` +
                          (data.data.cache_hit ? ' (cache)' : ''));
          this.dispatchEvent(new CustomEvent('gently:state-change', {
            detail: { recipe_cid: recipeCid, next_state: nextState, result },
            bubbles: true, composed: true,
          }));
        } else {
          this._logSignal(`! gen error: ${data.error || 'unknown'}`);
        }
      } catch (e) {
        this._logSignal(`! fetch error: ${e.message || e}`);
      } finally {
        this.removeAttribute('computing');
      }
    }

    // Emit any custom signal programmatically
    emit(name, detail = {}) {
      this.dispatchEvent(new CustomEvent(`gently:${name}`, {
        detail, bubbles: true, composed: true,
      }));
      this._logSignal(`emit @${name}`);
    }
  }

  customElements.define('gently-os', GentlyOS);
})();
