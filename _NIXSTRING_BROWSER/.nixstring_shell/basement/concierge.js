// nixstring-concierge · persistent hover toast for setup concierge
// Shows current setup step, quick text input, auto-collapses on inactivity.
// Uses atlas.setup.* IPC — COMPOSE-NOT-REWRITE.
(() => {
  const TAG = 'nixstring-concierge';
  if (customElements.get(TAG)) return; // idempotent

  // ── palette (matches chrome.css :root tokens) ──
  const BG   = '#0d0f14';
  const BG2  = '#181c24';
  const FG   = '#e6edf3';
  const FG2  = '#8b949e';
  const ACC  = '#7c5cff';
  const EDGE = 'rgba(124,92,255,0.22)';
  const RADIUS = '12px';

  const COLLAPSED_SIZE = 48;   // px — the ✦ icon button
  const EXPANDED_W     = 320;  // px
  const EXPANDED_H     = 400;  // px
  const AUTO_COLLAPSE  = 30000; // 30s inactivity

  // ── template ──
  const template = document.createElement('template');
  template.innerHTML = `
    <style>
      :host {
        position: fixed;
        bottom: 20px;
        right: 20px;
        z-index: 9999;
        font-family: -apple-system, "SF Pro Text", "Inter", system-ui, sans-serif;
        font-size: 13px;
        color: ${FG};
        --transition: 0.25s cubic-bezier(0.4, 0, 0.2, 1);
      }
      :host([data-expanded]) {
        bottom: 24px;
        right: 24px;
      }

      /* ── collapsed ✦ pill ── */
      #pill {
        width: ${COLLAPSED_SIZE}px;
        height: ${COLLAPSED_SIZE}px;
        border-radius: 50%;
        background: ${BG2};
        border: 1px solid ${EDGE};
        color: ${ACC};
        font-size: 22px;
        line-height: 1;
        display: flex;
        align-items: center;
        justify-content: center;
        cursor: pointer;
        box-shadow: 0 0 20px rgba(124,92,255,0.15), inset 0 1px 0 rgba(255,255,255,0.04);
        transition: transform var(--transition), box-shadow var(--transition), opacity var(--transition);
        user-select: none;
      }
      #pill:hover {
        transform: scale(1.08);
        box-shadow: 0 0 28px rgba(124,92,255,0.3), inset 0 1px 0 rgba(255,255,255,0.06);
      }
      #pill .badge {
        position: absolute;
        top: -3px;
        right: -3px;
        width: 16px;
        height: 16px;
        border-radius: 50%;
        background: #e5534b;
        color: #fff;
        font-size: 10px;
        font-weight: 700;
        display: flex;
        align-items: center;
        justify-content: center;
        border: 2px solid ${BG};
        display: none;
      }
      #pill .badge.visible { display: flex; }

      /* ── expanded panel ── */
      #panel {
        position: absolute;
        bottom: 0;
        right: 0;
        width: ${EXPANDED_W}px;
        height: ${EXPANDED_H}px;
        background: ${BG};
        border: 1px solid ${EDGE};
        border-radius: ${RADIUS};
        box-shadow: 0 8px 40px rgba(0,0,0,0.5), 0 0 30px rgba(124,92,255,0.08);
        display: flex;
        flex-direction: column;
        overflow: hidden;
        opacity: 0;
        transform: translateY(12px) scale(0.96);
        pointer-events: none;
        transition: opacity var(--transition), transform var(--transition);
      }
      :host([data-expanded]) #pill {
        opacity: 0;
        transform: scale(0.7);
        pointer-events: none;
      }
      :host([data-expanded]) #panel {
        opacity: 1;
        transform: translateY(0) scale(1);
        pointer-events: auto;
      }

      /* ── panel header ── */
      .conc-header {
        display: flex;
        align-items: center;
        gap: 8px;
        padding: 12px 14px 10px;
        border-bottom: 1px solid rgba(124,92,255,0.12);
        flex-shrink: 0;
      }
      .conc-header .conc-icon {
        width: 28px;
        height: 28px;
        border-radius: 8px;
        background: linear-gradient(135deg, ${ACC}, #42a5ff);
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: 14px;
        color: #fff;
        flex-shrink: 0;
      }
      .conc-header .conc-title {
        flex: 1;
        font-weight: 600;
        font-size: 13px;
        color: ${FG};
      }
      .conc-header .conc-close {
        width: 24px;
        height: 24px;
        border-radius: 6px;
        background: transparent;
        border: none;
        color: ${FG2};
        font-size: 16px;
        cursor: pointer;
        display: flex;
        align-items: center;
        justify-content: center;
        transition: background 0.15s, color 0.15s;
      }
      .conc-header .conc-close:hover {
        background: rgba(255,255,255,0.06);
        color: ${FG};
      }

      /* ── status line ── */
      .conc-status {
        padding: 10px 14px 6px;
        font-size: 12px;
        color: ${FG2};
        flex-shrink: 0;
      }
      .conc-status .conc-step {
        color: ${ACC};
        font-weight: 600;
      }

      /* ── chat log ── */
      .conc-log {
        flex: 1;
        overflow-y: auto;
        padding: 8px 14px;
        display: flex;
        flex-direction: column;
        gap: 6px;
        scrollbar-width: thin;
        scrollbar-color: rgba(124,92,255,0.2) transparent;
      }
      .conc-msg {
        padding: 7px 10px;
        border-radius: 10px;
        max-width: 88%;
        font-size: 12.5px;
        line-height: 1.45;
        word-break: break-word;
      }
      .conc-msg.bot {
        background: rgba(124,92,255,0.1);
        border: 1px solid rgba(124,92,255,0.15);
        color: ${FG};
        align-self: flex-start;
      }
      .conc-msg.user {
        background: ${BG2};
        border: 1px solid rgba(255,255,255,0.06);
        color: ${FG};
        align-self: flex-end;
      }
      .conc-msg.sys {
        background: transparent;
        border: none;
        color: ${FG2};
        font-size: 11px;
        text-align: center;
        align-self: center;
      }
      .conc-msg .slot-hint {
        display: block;
        margin-top: 4px;
        font-size: 11px;
        color: ${ACC};
        opacity: 0.85;
      }

      /* ── input row ── */
      .conc-input-row {
        display: flex;
        gap: 6px;
        padding: 10px 14px 12px;
        border-top: 1px solid rgba(124,92,255,0.1);
        flex-shrink: 0;
      }
      .conc-input-row input {
        flex: 1;
        background: ${BG2};
        border: 1px solid rgba(124,92,255,0.18);
        border-radius: 999px;
        color: ${FG};
        padding: 8px 13px;
        font-size: 13px;
        outline: none;
        transition: border-color 0.15s;
      }
      .conc-input-row input::placeholder { color: ${FG2}; }
      .conc-input-row input:focus { border-color: ${ACC}; }
      .conc-input-row button {
        width: 36px;
        height: 36px;
        border-radius: 50%;
        background: linear-gradient(135deg, ${ACC}, #42a5ff);
        border: none;
        color: #fff;
        font-size: 16px;
        cursor: pointer;
        display: flex;
        align-items: center;
        justify-content: center;
        flex-shrink: 0;
        transition: transform 0.15s, box-shadow 0.15s;
      }
      .conc-input-row button:hover {
        transform: scale(1.06);
        box-shadow: 0 0 14px rgba(124,92,255,0.35);
      }
    </style>

    <!-- collapsed pill -->
    <div id="pill" part="pill">
      ✦
      <span class="badge" id="badge"></span>
    </div>

    <!-- expanded panel -->
    <div id="panel" part="panel">
      <div class="conc-header">
        <div class="conc-icon">✦</div>
        <span class="conc-title">concierge</span>
        <button class="conc-close" id="close-btn" title="close">✕</button>
      </div>
      <div class="conc-status" id="status-line">checking setup status…</div>
      <div class="conc-log" id="log"></div>
      <div class="conc-input-row">
        <input id="conc-input" type="text" placeholder="type a response…" autocomplete="off" spellcheck="false">
        <button id="conc-skip" title="skip this optional step" hidden>⊘</button>
        <button id="conc-send" title="send">▶</button>
      </div>
    </div>
  `;

  class ConciergeElement extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: 'open' });
      this.shadowRoot.appendChild(template.content.cloneNode(true));

      // state
      this._expanded = false;
      this._setupState = null;   // mirrors chrome.js setupState
      this._autoTimer = null;
      this._statusCache = null;  // last status result

      // shadow refs
      this._pill      = this.shadowRoot.getElementById('pill');
      this._badge     = this.shadowRoot.getElementById('badge');
      this._panel     = this.shadowRoot.getElementById('panel');
      this._closeBtn  = this.shadowRoot.getElementById('close-btn');
      this._statusLine= this.shadowRoot.getElementById('status-line');
      this._log       = this.shadowRoot.getElementById('log');
      this._input     = this.shadowRoot.getElementById('conc-input');
      this._sendBtn   = this.shadowRoot.getElementById('conc-send');
      this._skipBtn   = this.shadowRoot.getElementById('conc-skip');

      // ── events ──
      this._pill.addEventListener('click', () => this.expand());
      this._closeBtn.addEventListener('click', () => this.collapse());
      this._sendBtn.addEventListener('click', () => this._submit());
      this._skipBtn.addEventListener('click', () => this._skip());
      this._input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); this._submit(); }
        if (e.key === 'Escape') this.collapse();
      });
      // any interaction resets the auto-collapse timer
      this.shadowRoot.addEventListener('pointerdown', () => this._resetAutoCollapse());
      this.shadowRoot.addEventListener('keydown', () => this._resetAutoCollapse());
    }

    connectedCallback() {
      // initial status check (non-blocking)
      this._refreshStatus();
    }

    // ── expand / collapse ──
    expand() {
      this._expanded = true;
      this.setAttribute('data-expanded', '');
      this._resetAutoCollapse();
      this._input.focus();
      // refresh on open
      this._refreshStatus();
      // if no chat yet, start one
      if (this._log.children.length === 0) this._chatNext();
    }

    collapse() {
      this._expanded = false;
      this.removeAttribute('data-expanded');
      clearTimeout(this._autoTimer);
    }

    _resetAutoCollapse() {
      clearTimeout(this._autoTimer);
      if (!this._expanded) return;
      this._autoTimer = setTimeout(() => this.collapse(), AUTO_COLLAPSE);
    }

    // ── status ──
    async _refreshStatus() {
      try {
        const st = await window.atlas.setup.status(null, null);
        this._statusCache = st;
        if (st.error) {
          this._statusLine.innerHTML = `<span class="conc-step">setup err</span>: ${this._esc(st.error)}`;
          return;
        }
        const ready = st.ready_to_operate;
        const conns = st.connections || [];
        const missing = conns.filter(c => !c.connected && !c.optional);
        const icon = ready ? '✅' : '❌';
        let html = `${icon} <span class="conc-step">${this._esc(st.profile || 'default')}</span>`;
        if (missing.length) {
          html += ` — ${missing.length} required item${missing.length > 1 ? 's' : ''} missing`;
        } else {
          html += ' — all connected';
        }
        this._statusLine.innerHTML = html;

        // badge: show missing count when collapsed
        if (missing.length > 0) {
          this._badge.textContent = String(missing.length);
          this._badge.classList.add('visible');
        } else {
          this._badge.classList.remove('visible');
        }
      } catch (e) {
        this._statusLine.innerHTML = `<span class="conc-step">offline</span> — engine not reachable`;
      }
    }

    // ── chat (walks the setup plan) ──
    async _chatNext(say, slot, value) {
      try {
        const ch = await window.atlas.setup.chat(null, null, say, slot, value);
        if (ch.error) {
          this._addMsg('sys', `setup err: ${ch.error}`);
          return;
        }
        if (ch.done) {
          this._addMsg('bot', `✅ ${ch.assistant}`);
          this._setupState = null;
          this._refreshStatus();
          return;
        }
        this._addMsg('bot', ch.assistant);
        if (ch.expect_slot) {
          this._addMsg('sys', `enter value for ${ch.expect_slot}`, ch.expect_slot);
          this._input.placeholder = `/setup set ${ch.expect_slot} <value>`;
        }
        this._setupState = {
          step: ch.step,
          expectSlot: ch.expect_slot,
          remaining: ch.remaining,
          optional: !!(ch.step && ch.step.optional),
        };
        this._skipBtn.hidden = !this._setupState.optional;
      } catch (e) {
        this._addMsg('sys', `error: ${e.message || e}`);
      }
    }

    // ── submit from input ──
    async _submit() {
      const text = this._input.value.trim();
      if (!text) return;
      this._input.value = '';
      this._resetAutoCollapse();

      // dispatch the CustomEvent for external consumers (chrome.js can listen)
      this.dispatchEvent(new CustomEvent('nixstring:concierge:inject', {
        bubbles: true,
        composed: true,
        detail: { text, setupState: this._setupState },
      }));

      if (this._setupState && this._setupState.expectSlot) {
        // we're in a setup walk — store the value and auto-advance
        const slot = this._setupState.expectSlot;
        this._addMsg('user', text);
        this._addMsg('sys', `storing ${slot} via salted vault…`);
        try {
          const r = await window.atlas.setup.set(null, slot, text);
          if (r.error) {
            this._addMsg('sys', `❌ ${r.error}`);
            return;
          }
          if (!r.ok && r.error) {
            this._addMsg('sys', `❌ ${r.error || 'store failed'}`);
            return;
          }
          this._addMsg('sys', `✅ ${r.slot} stored encrypted (tenant: ${r.tenant || 'default'})`);
          // refresh key if it was an API key
          if (slot === 'ANTHROPIC_API_KEY' || slot === 'INFERENCE_API_KEY') {
            const ref = await window.atlas.claude.refreshKey().catch(() => null);
            if (ref && ref.hasKey) this._addMsg('sys', '🔑 Key resolved — Claude ready without restart.');
          }
          // auto-advance to next step
          await this._chatNext(null, null, null);
        } catch (e) {
          this._addMsg('sys', `error: ${e.message || e}`);
        }
      } else {
        // free text — send as chat message to advance the concierge
        this._addMsg('user', text);
        await this._chatNext(text, null, null);
      }
    }

    // ── skip an optional step ──
    async _skip() {
      if (!this._setupState || !this._setupState.expectSlot) return;
      this._addMsg('user', '(skip)');
      this._resetAutoCollapse();
      try {
        const ch = await window.atlas.setup.chat(null, null, null, null, null, this._setupState.expectSlot);
        if (ch.error) { this._addMsg('sys', `skip err: ${ch.error}`); return; }
        this._setupState = null;
        await this._chatNext(null, null, null);   // re-fetch next message from server
      } catch (e) {
        this._addMsg('sys', `error: ${e.message || e}`);
      }
    }

    // ── log helpers ──
    _addMsg(kind, text, slotHint) {
      const div = document.createElement('div');
      div.className = `conc-msg ${kind}`;
      div.textContent = text;
      if (slotHint) {
        const hint = document.createElement('span');
        hint.className = 'slot-hint';
        hint.textContent = `slot: ${slotHint}`;
        div.appendChild(hint);
      }
      this._log.appendChild(div);
      this._log.scrollTop = this._log.scrollHeight;
    }

    _esc(s) {
      const d = document.createElement('span');
      d.textContent = String(s);
      return d.innerHTML;
    }

    // ── quick action: launch ──
    async launch(capability) {
      try {
        const r = await window.atlas.setup.launch(null, capability);
        if (r.error) { this._addMsg('sys', `setup err: ${r.error}`); return; }
        if (r.blocked) { this._addMsg('sys', '❌ Blocked — connect required items first'); return; }
        this._addMsg('bot', `🚀 ${r.note}`);
        this._refreshStatus();
      } catch (e) {
        this._addMsg('sys', `error: ${e.message || e}`);
      }
    }

    // ── public surface ──
    get expanded() { return this._expanded; }
    get setupState() { return this._setupState; }
  }

  customElements.define(TAG, ConciergeElement);
})();