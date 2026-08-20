/**
 * basement/tool_shelf.js — tool shelf / command palette layer.
 *
 * Lives in the BASEMENT. Holds icons and shortcuts for browser-level tools.
 * Does NOT render web content.
 */
(() => {
  const SHELF = [
    { id: 'smart', icon: '🧠', label: 'smart browser', action: () => route('/smart') },
    { id: 'archviz', icon: '🏠', label: 'archviz studio', action: () => { if (window.nixstringRouter) window.nixstringRouter.setRoute('/archviz'); else window.open('http://127.0.0.1:7000/yabs#archviz', '_blank'); } },
    { id: 'socials', icon: '📱', label: 'socials hub', action: () => { if (window.nixstringRouter) window.nixstringRouter.setRoute('/socials'); else window.open('http://127.0.0.1:7805/socials_dashboard.html', '_blank'); } },
    { id: 'portal', icon: '🌀', label: 'nixportal feed', action: () => { if (window.nixstringRouter) window.nixstringRouter.setRoute('/portal'); else window.open('http://127.0.0.1:7805/nixportal.html', '_blank'); } },
    { id: 'store', icon: '🛒', label: 'store', action: () => { if (window.nixstringRouter) window.nixstringRouter.setRoute('/store'); else window.open('http://127.0.0.1:7000/yabs#store', '_blank'); } },
    { id: 'mail', icon: '✉️', label: 'mail', action: () => { if (window.nixstringRouter) window.nixstringRouter.setRoute('/mail'); else window.open('http://127.0.0.1:7805/mail_hub.html', '_blank'); } },
    { id: 'gpu', icon: '🖥️', label: 'gpu pool', action: () => { if (window.nixstringRouter) window.nixstringRouter.setRoute('/gpu'); else window.open('http://127.0.0.1:7805/gpu_pool.html', '_blank'); } },
    { id: 'ops', icon: '⚡', label: 'operations center', action: () => { if (window.nixstringRouter) window.nixstringRouter.setRoute('/ops'); else window.open('http://127.0.0.1:7000/yabs#automation', '_blank'); } },
    { id: 'creator_hub', icon: '🎥', label: 'creator hub', action: () => { if (window.nixstringRouter) window.nixstringRouter.setRoute('/creator_hub'); else window.open('http://127.0.0.1:7805/creator_hub.html', '_blank'); } },
    { id: 'bitwisex', icon: '⚡', label: 'bitwisex wallet', action: () => { if (window.nixstringRouter) window.nixstringRouter.setRoute('/bitwisex'); else window.open('http://127.0.0.1:7805/bitwisex_hub.html', '_blank'); } },
    { id: 'settings', icon: '⚙️', label: 'settings hub', action: () => { if (window.nixstringRouter) window.nixstringRouter.setRoute('/settings'); else window.open('http://127.0.0.1:7000/yabs#profile', '_blank'); } },
    { id: 'profile', icon: '👤', label: 'profile / onboarding', action: () => { if (window.nixstringRouter) window.nixstringRouter.setRoute('/profile'); else window.open('http://127.0.0.1:7000/yabs#profile', '_blank'); } },
    { id: 'onboarding', icon: '🚀', label: 'create profile', action: () => { if (window.nixstringRouter) window.nixstringRouter.setRoute('/onboarding'); else window.open('http://127.0.0.1:7000/yabs#onboarding', '_blank'); } },
    { id: 'theme', icon: '🎨', label: 'theme studio', action: () => route('/theme') },
    { id: 'code', icon: '🖥️', label: 'code workspace', action: () => route('/code') },
    { id: 'nixi', icon: '🌀', label: 'nixi sandbox', action: () => window.dispatchEvent(new CustomEvent('basement:nixi:open')) },
  ];

  function route(path) {
    if (window.nixstringRouter) window.nixstringRouter.setRoute(path);
  }

  const BADGES = new Map();

  function render() {
    let shelf = document.getElementById('tool-shelf');
    if (!shelf) {
      shelf = document.createElement('div');
      shelf.id = 'tool-shelf';
      shelf.style.cssText = `
        position:fixed;top:68px;right:12px;z-index:101;display:flex;gap:6px;
        background:var(--bg2);border:1px solid var(--bg3);border-radius:8px;padding:4px;
      `;
      document.body.appendChild(shelf);
    }
    shelf.innerHTML = '';
    SHELF.forEach((tool) => {
      const wrap = document.createElement('div');
      wrap.style.cssText = 'position:relative;display:inline-block;';
      const btn = document.createElement('button');
      btn.title = tool.label;
      btn.textContent = tool.icon;
      btn.style.cssText = 'background:transparent;border:none;color:var(--fg);cursor:pointer;font-size:16px;padding:4px 6px;border-radius:4px;';
      btn.addEventListener('click', tool.action);
      wrap.appendChild(btn);
      const badgeVal = BADGES.get(tool.id);
      if (badgeVal) {
        const badge = document.createElement('span');
        badge.textContent = badgeVal > 99 ? '99+' : String(badgeVal);
        badge.style.cssText = 'position:absolute;top:-2px;right:-2px;background:#ff4d6d;color:#fff;font-size:9px;font-weight:700;padding:1px 4px;border-radius:8px;min-width:14px;text-align:center;pointer-events:none;';
        wrap.appendChild(badge);
      }
      shelf.appendChild(wrap);
    });
  }

  async function pollOpsBadge() {
    try {
      const r = await fetch('http://127.0.0.1:7831/api/tasks?status=open', {cache:'no-store'});
      if (!r.ok) return;
      const tasks = await r.json();
      const count = Array.isArray(tasks) ? tasks.length : 0;
      const prev = BADGES.get('ops') || 0;
      if (count !== prev) {
        BADGES.set('ops', count || null);
        render();
      }
    } catch (e) { /* backend may not be running */ }
  }

  document.addEventListener('DOMContentLoaded', () => {
    render();
    pollOpsBadge();
    setInterval(pollOpsBadge, 30000);
  });

  window.basementShelf = {
    tools: () => [...SHELF],
    add: (tool) => { SHELF.push(tool); render(); },
    setBadge: (id, val) => { BADGES.set(id, val || null); render(); },
  };
})();
