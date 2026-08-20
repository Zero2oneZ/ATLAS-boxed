"""nixstring_runtime/client_profile.js — browser primitive for prefab profile detection + swipable onboarding.

Detects client context (hostname, path, stored prefab, device capabilities) and either
auto-picks a prefab profile or presents a stack of swipable prefab cards (zNix-style).

Usage:
  const picker = new PrefabProfilePicker({base:'http://127.0.0.1:7824', el:document.getElementById('onboard')});
  await picker.load();
  picker.render(); // shows swipable cards
  picker.onPick = (prefab) => { compose(prefab.prefab_id); };

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""

const ICONS = {
  home: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>`,
  key: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"/></svg>`,
  tool: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 12l-8.5 8.5c-.83.83-2.17.83-3 0 0 0 0 0 0 0a2.12 2.12 0 0 1 0-3L12 9"/><path d="M17.6 9.6 21 6.2 17.8 3 14.4 6.4"/><path d="m13.5 10.5-3.5-3.5"/></svg>`,
  shield: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>`,
  user: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>`,
  search: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>`,
  sparkles: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3-1.912 5.813a2 2 0 0 1-1.275 1.275L3 12l5.813 1.912a2 2 0 0 1 1.275 1.275L12 21l1.912-5.813a2 2 0 0 1 1.275-1.275L21 12l-5.813-1.912a2 2 0 0 1-1.275-1.275L12 3Z"/></svg>`,
};

function svgFor(icon) { return ICONS[icon] || ICONS.sparkles; }

function readCookie(name) {
  const match = document.cookie.match(new RegExp('(^| )' + name + '=([^;]+)'));
  return match ? decodeURIComponent(match[2]) : null;
}

function readAllCookies() {
  const out = {};
  document.cookie.split(';').forEach(chunk => {
    const [k, ...rest] = chunk.trim().split('=');
    if (k) out[k] = rest.length ? decodeURIComponent(rest.join('=')) : '';
  });
  return out;
}

function detectContext() {
  const cookies = readAllCookies();
  const emailHint = cookies.nixzlab_email_hint || cookies.nixstring_email_hint || null;
  const tenantHint = cookies.nixstring_tenant || null;
  const prefabHint = cookies.nixstring_prefab || null;
  const ctx = {
    hostname: location.hostname || 'nixstring.com',
    path: location.pathname,
    stored_prefab: prefabHint || localStorage.getItem('nixstring_prefab'),
    prior_tenant: tenantHint || localStorage.getItem('nixstring_tenant'),
    email_hint: emailHint,
    cookies: cookies,
    hasCamera: false,
    isMobile: /Mobi|Android|iPhone|iPad/i.test(navigator.userAgent),
    width: window.innerWidth,
    referrer: document.referrer,
  };
  if (navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) {
    navigator.mediaDevices.enumerateDevices().then(devs => {
      ctx.hasCamera = devs.some(d => d.kind === 'videoinput');
    }).catch(() => {});
  }
  return ctx;
}

class PrefabProfilePicker {
  constructor(opts={}) {
    this.base = opts.base || (location.origin.includes('localhost') ? 'http://127.0.0.1:7824' : '/api/runtime');
    this.el = opts.el || document.body;
    this.ctx = detectContext();
    this.prefabs = [];
    this.index = 0;
    this.picked = null;
    this.onPick = opts.onPick || (() => {});
    this.autoPick = opts.autoPick !== false;
    this.autoCompose = opts.autoCompose !== false;
    this.composition = null;
  }

  async load() {
    const url = new URL(this.base + '/api/runtime/profiles', location.origin);
    if (this.ctx.hostname) url.searchParams.set('tenant', this.ctx.hostname);
    const r = await fetch(url).then(r => r.json());
    this.prefabs = r.prefabs || [];

    // Auto-detect best prefab.
    const pickUrl = new URL(this.base + '/api/runtime/pick', location.origin);
    pickUrl.searchParams.set('hostname', this.ctx.hostname);
    pickUrl.searchParams.set('path', this.ctx.path);
    if (this.ctx.stored_prefab) pickUrl.searchParams.set('stored_prefab', this.ctx.stored_prefab);
    const pick = await fetch(pickUrl).then(r => r.json());
    this.picked = pick.prefab;

    if (this.autoPick && this.picked && this.autoCompose) {
      await this.compose(this.picked.prefab_id);
    }
    return this;
  }

  async compose(prefab_id) {
    const owner = this.ctx.email_hint || this.ctx.prior_tenant || this.ctx.hostname || 'anonymous@nixstring.com';
    const r = await fetch(this.base + '/api/runtime/compose', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({prefab_id, owner})
    }).then(r => r.json());
    if (!r.ok) throw new Error(r.error || 'compose failed');
    this.composition = r.manifest;
    localStorage.setItem('nixstring_prefab', prefab_id);
    localStorage.setItem('nixstring_tenant', this.composition.domain);
    // Also sync to cookies so cross-tab / cross-session recovery works.
    const maxAge = 2592000;
    document.cookie = `nixstring_prefab=${encodeURIComponent(prefab_id)}; path=/; max-age=${maxAge}; SameSite=Lax`;
    document.cookie = `nixstring_tenant=${encodeURIComponent(this.composition.domain)}; path=/; max-age=${maxAge}; SameSite=Lax`;
    this.onPick(r.manifest, prefab_id);
    return r.manifest;
  }

  render() {
    if (!this.el) return;
    this.el.innerHTML = '';
    const host = document.createElement('div');
    host.className = 'prefab-picker';
    host.innerHTML = `
      <div class="prefab-stack" id="prefab-stack"></div>
      <div class="prefab-hint" id="prefab-hint">Swipe →</div>
      <div class="prefab-toast" id="prefab-toast"></div>
    `;
    this.el.appendChild(host);
    this.stackEl = host.querySelector('#prefab-stack');
    this.hintEl = host.querySelector('#prefab-hint');
    this.toastEl = host.querySelector('#prefab-toast');
    this.loadCard(0);
    return host;
  }

  loadCard(idx) {
    if (idx >= this.prefabs.length) {
      this.stackEl.innerHTML = `
        <div style="text-align:center;color:var(--fg2);padding:40px;">
          <h3>You're in.</h3>
          <p>Pick a profile above to start chaining.</p>
        </div>`;
      return;
    }
    const prefab = this.prefabs[idx];
    const el = document.createElement('div');
    el.className = 'prefab-card';
    el.dataset.prefabId = prefab.prefab_id;
    el.innerHTML = `
      <div class="prefab-card-inner" style="border-color:${prefab.accent}; box-shadow:0 0 40px ${prefab.accent}22;">
        <div class="prefab-icon" style="color:${prefab.accent}">${svgFor(prefab.icon)}</div>
        <div class="prefab-role">${prefab.role}</div>
        <div class="prefab-tagline">${prefab.tagline}</div>
        <div class="prefab-tenant">${prefab.tenant}</div>
        <div class="prefab-actions">
          <button onclick="this.closest('.prefab-card').dispatchEvent(new CustomEvent('prefab-select',{bubbles:true,detail:'${prefab.prefab_id}'}))" style="background:${prefab.accent};color:#04140d;"">Use this profile</button>
          <button class="ghost" onclick="this.closest('.prefab-card').dispatchEvent(new CustomEvent('prefab-swipe',{bubbles:true,detail:'right'}))"">Next</button>
        </div>
      </div>
    `;
    this.stackEl.appendChild(el);
    requestAnimationFrame(() => el.classList.add('manifested'));
    this._wireSwipe(el);
    this._wireSelect(el);
  }

  _wireSwipe(el) {
    let sx = 0, sy = 0, dragging = false;
    const onStart = e => { dragging = true; sx = e.touches ? e.touches[0].clientX : e.clientX; sy = e.touches ? e.touches[0].clientY : e.clientY; };
    const onMove = e => {
      if (!dragging) return;
      const cx = e.touches ? e.touches[0].clientX : e.clientX;
      const dx = cx - sx;
      el.style.transform = `translateX(${dx}px) rotateZ(${dx * 0.03}deg)`;
      el.style.opacity = String(1 - Math.min(Math.abs(dx) / 400, 0.6));
    };
    const onEnd = e => {
      dragging = false;
      const cx = e.changedTouches ? e.changedTouches[0].clientX : e.clientX;
      const dx = cx - sx;
      if (Math.abs(dx) > 80) this._finishSwipe(dx > 0 ? 'right' : 'left', el);
      else { el.style.transform = ''; el.style.opacity = '1'; }
    };
    el.addEventListener('touchstart', onStart, {passive: true});
    el.addEventListener('touchmove', onMove, {passive: true});
    el.addEventListener('touchend', onEnd);
    el.addEventListener('mousedown', onStart);
    el.addEventListener('mousemove', onMove);
    el.addEventListener('mouseup', onEnd);
    el.addEventListener('mouseleave', () => { if (dragging) { dragging = false; el.style.transform = ''; el.style.opacity = '1'; } });
  }

  _wireSelect(el) {
    el.addEventListener('prefab-select', e => {
      this.compose(e.detail).then(() => this.showToast('Profile activated')).catch(err => this.showToast(err.message));
    });
    el.addEventListener('prefab-swipe', () => this._finishSwipe('right', el));
  }

  _finishSwipe(dir, el) {
    el.classList.add(dir === 'left' ? 'swiped-left' : 'swiped-right');
    setTimeout(() => { el.remove(); this.index++; this.loadCard(this.index); }, 450);
  }

  showToast(msg) {
    if (!this.toastEl) return;
    this.toastEl.textContent = msg;
    this.toastEl.classList.add('show');
    setTimeout(() => this.toastEl.classList.remove('show'), 2000);
  }
}

function injectPrefabStyles() {
  if (document.getElementById('prefab-styles')) return;
  const style = document.createElement('style');
  style.id = 'prefab-styles';
  style.textContent = `
    .prefab-picker { position: relative; width: 100%; height: 420px; perspective: 1200px; }
    .prefab-stack { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; }
    .prefab-card { position: absolute; width: min(360px, 90vw); transition: transform 0.45s cubic-bezier(0.22,1,0.36,1), opacity 0.35s ease; opacity: 0; transform: translateZ(-200px) scale(0.88); user-select: none; }
    .prefab-card.manifested { opacity: 1; transform: translateZ(0) scale(1); }
    .prefab-card.swiped-left { transform: translateX(-120vw) rotateZ(-12deg) translateZ(-100px); opacity: 0; }
    .prefab-card.swiped-right { transform: translateX(120vw) rotateZ(12deg) translateZ(-100px); opacity: 0; }
    .prefab-card-inner { background: var(--bg2, #12131f); border: 1px solid; border-radius: 18px; padding: 28px; text-align: center; box-shadow: 0 20px 60px rgba(0,0,0,0.45); }
    .prefab-icon { width: 56px; height: 56px; margin: 0 auto 18px; }
    .prefab-icon svg { width: 100%; height: 100%; }
    .prefab-role { font-size: 22px; font-weight: 800; margin-bottom: 8px; color: var(--fg, #c8cce0); }
    .prefab-tagline { font-size: 13px; color: var(--fg2, #8b90a8); margin-bottom: 14px; }
    .prefab-tenant { font-size: 11px; text-transform: uppercase; letter-spacing: 1px; color: var(--fg2, #8b90a8); margin-bottom: 22px; }
    .prefab-actions { display: flex; gap: 10px; }
    .prefab-actions button { flex: 1; border: none; border-radius: 8px; padding: 10px 0; font-weight: 700; font-size: 12px; cursor: pointer; }
    .prefab-actions button.ghost { background: transparent; border: 1px solid var(--line, #2a2a33); color: var(--fg2, #8b90a8); }
    .prefab-hint { position: absolute; bottom: 14px; left: 50%; transform: translateX(-50%); font-size: 12px; color: var(--fg2, #8b90a8); opacity: 0.7; pointer-events: none; }
    .prefab-toast { position: fixed; bottom: 24px; left: 50%; transform: translateX(-50%) translateY(80px); background: var(--panel, #15151c); border: 1px solid var(--line, #2a2a33); padding: 10px 18px; border-radius: 24px; font-size: 12px; color: var(--fg, #c8cce0); opacity: 0; transition: transform 0.3s, opacity 0.3s; z-index: 100; pointer-events: none; }
    .prefab-toast.show { transform: translateX(-50%) translateY(0); opacity: 1; }
  `;
  document.head.appendChild(style);
}

if (typeof window !== 'undefined') {
  window.PrefabProfilePicker = PrefabProfilePicker;
  window.svgFor = svgFor;
  window.detectContext = detectContext;
  injectPrefabStyles();
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { PrefabProfilePicker, detectContext, svgFor };
}
